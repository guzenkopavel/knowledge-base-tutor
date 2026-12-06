"""Transactional, operator-configured pair policy and pause boundaries."""
from hashlib import sha256
import json

from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.policy_definitions import resolve_policy
from services.memory.sessions import IdempotencyConflict, new_id


class VersionConflict(Exception):
    def __init__(self, current):
        self.current = current


class PolicyNotAllowed(Exception):
    pass


MODES = {'standard': (True, True), 'read-previous': (True, False), 'off': (False, False)}
READ_PERMISSIONS = {'session.read', 'memory.search', 'memory.context', 'owner.read'}
WRITE_PERMISSIONS = {'event.write', 'memory.write_explicit'}


def lock_authorized_session(connection, identity, session_id):
    row = connection.execute('''
      SELECT s.tenant_id,s.user_id,s.persona_id,s.branch_rev,s.last_seq,s.scene_key,s.branch,s.channel,s.audience
      FROM memory_sessions s
      JOIN memory_scope_grants g ON (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch)
        = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.channel,s.audience,s.scene_key,s.branch)
      WHERE s.session_id=%s AND s.app_id=%s AND s.tenant_id=ANY(%s) AND g.principal=%s
      FOR UPDATE OF s FOR SHARE OF g
    ''', (session_id, identity.app_id, sorted(identity.tenants), identity.principal)).fetchone()
    if row is None:
        raise ContactNotAuthorized()
    return row


def access(identity, policy):
    return {'read': bool(policy[0] and identity.permissions & READ_PERMISSIONS),
            'write': bool(policy[1] and identity.permissions & WRITE_PERMISSIONS)}


def set_policy(connection, identity, session_id, request, key):
    mode = request['policy_ref']
    try:
        definition = resolve_policy(identity.config, mode)
    except ValueError:
        raise PolicyNotAllowed() from None
    digest = sha256(json.dumps(request, sort_keys=True, separators=(',', ':')).encode()).digest()
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev = session[:4]
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT read_enabled,write_enabled,policy_epoch,write_ref
          FROM memory_pair_policies WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        args = (identity.app_id, tenant, identity.principal, 'setPolicy', session_id, key)
        connection.execute('''DELETE FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < now()-interval '24 hours' ''', args)
        existing = connection.execute('''SELECT body_hash,response FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)''', args).fetchone()
        if existing:
            if bytes(existing[0]) != digest:
                raise IdempotencyConflict()
            receipt = existing[1]
            if receipt['stamp']['policy_epoch'] != policy[2] or not access(identity, policy)['write']:
                receipt.pop('write_ref', None)
                receipt['access'] = access(identity, policy)
            return receipt
        if request['if_version'] != version:
            raise VersionConflict(version)
        read_enabled, write_enabled = definition['read'], definition['write']
        epoch = policy[2] + 1
        write_ref = new_id('w')
        if policy[1] and not write_enabled:
            connection.execute('''INSERT INTO memory_policy_intervals
              (app_id,tenant_id,user_id,persona_id,policy_epoch,paused_from)
              VALUES (%s,%s,%s,%s,%s,clock_timestamp())''', scope + (epoch,))
        elif not policy[1] and write_enabled:
            connection.execute('''UPDATE memory_policy_intervals SET paused_until=clock_timestamp()
              WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) AND paused_until IS NULL''', scope)
        connection.execute('''UPDATE memory_pair_policies
          SET policy_ref=%s,read_enabled=%s,write_enabled=%s,policy_epoch=%s,write_ref=%s
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)''',
          (mode, read_enabled, write_enabled, epoch, write_ref) + scope)
        version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''', scope[:3]).fetchone()[0]
        effective = access(identity, (read_enabled, write_enabled, epoch, write_ref))
        receipt = {'receipt_id': new_id('ack'), 'stamp': {'version': version, 'policy_epoch': epoch,
                   'branch_rev': branch_rev}, 'applied': 'accepted', 'access': effective}
        if effective['write']:
            receipt['write_ref'] = write_ref
        connection.execute('''INSERT INTO memory_intentions
          (app_id,tenant_id,principal,operation,target,key,body_hash,session_id,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', args + (digest, session_id, json.dumps(receipt)))
        connection.execute('''INSERT INTO memory_outbox (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
          VALUES (%s,%s,%s,%s,%s,%s,'policy.changed',%s::jsonb)''',
          (new_id('out'),) + scope + (version, json.dumps({'policy_epoch': epoch})))
        return receipt
