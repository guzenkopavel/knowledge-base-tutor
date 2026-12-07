"""Transactional opening and re-opening of an authorized Memory session."""
from hashlib import sha256
import json
from uuid import uuid4

from services.memory.scope import ContactNotAuthorized, lock_current_identity, resolve_contact


class SessionConflict(Exception):
    pass


class IdempotencyConflict(Exception):
    pass


class ConfigurationUnavailable(Exception):
    pass


def new_id(prefix):
    return prefix + uuid4().hex


def open_session(connection, identity, request, key):
    select = request['select']
    scene = select.get('scene') or ''
    branch = select.get('branch', 'main')
    client_session = request['client_session']
    normalized = {'client_session': client_session, 'select': {
        'user': select['user'], 'persona': select['persona'], 'channel': select['channel'],
        'audience': select['audience'], 'scene': scene, 'branch': branch}}
    body_hash = sha256(json.dumps(normalized, sort_keys=True, separators=(',', ':')).encode()).digest()
    with connection.transaction():
        lock_current_identity(connection, identity)
        contact = resolve_contact(connection, identity, user=select['user'], persona=select['persona'],
                                  channel=select['channel'], audience=select['audience'])
        # Serialize across principals of this tenant, without conflating a
        # different tenant's identical client-owned identifier.
        connection.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))',
                           (json.dumps([identity.app_id, contact.tenant_id, client_session], separators=(',', ':')),))
        grant = connection.execute('''
          SELECT 1 FROM memory_scope_grants WHERE app_id=%s AND tenant_id=%s AND principal=%s
            AND user_id=%s AND persona_id=%s AND channel=%s AND audience=%s AND scene_key=%s AND branch=%s
        ''', (identity.app_id, contact.tenant_id, identity.principal, contact.user_id, contact.persona_id,
              contact.channel, contact.audience, scene, branch)).fetchone()
        if not grant:
            raise ContactNotAuthorized()
        row = connection.execute('''
          SELECT session_id,tenant_id,user_id,persona_id,channel,audience,scene_key,branch,branch_rev,last_seq
          FROM memory_sessions WHERE app_id=%s AND tenant_id=%s AND client_session=%s FOR UPDATE
        ''', (identity.app_id, contact.tenant_id, client_session)).fetchone()
        expected_scope = (contact.tenant_id, contact.user_id, contact.persona_id,
                          contact.channel, contact.audience, scene, branch)
        args = (identity.app_id, contact.tenant_id, identity.principal, 'openSession', client_session, key)
        connection.execute('''DELETE FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < now() - interval '24 hours'
        ''', args)
        intention = connection.execute('''SELECT body_hash,session_id FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
        ''', args).fetchone()
        if intention and bytes(intention[0]) != body_hash:
            raise IdempotencyConflict()
        if row is not None and tuple(row[1:8]) != expected_scope:
            raise SessionConflict()
        if row is None:
            sid = new_id('s')
            row = connection.execute('''
              INSERT INTO memory_sessions (session_id,app_id,tenant_id,client_session,user_id,persona_id,
                                           channel,audience,scene_key,branch)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
              RETURNING session_id,tenant_id,user_id,persona_id,channel,audience,scene_key,branch,branch_rev,last_seq
            ''', (sid, identity.app_id, contact.tenant_id, client_session, contact.user_id, contact.persona_id,
                  contact.channel, contact.audience, scene, branch)).fetchone()
        if intention and intention[1] != row[0]:
            raise IdempotencyConflict()
        connection.execute('''INSERT INTO memory_subject_versions (app_id,tenant_id,user_id)
          VALUES (%s,%s,%s) ON CONFLICT DO NOTHING''', (identity.app_id, contact.tenant_id, contact.user_id))
        mode = identity.config.get('memory_mode', 'off')
        from services.memory.policy_definitions import resolve_policy
        try:
            definition = resolve_policy(identity.config, mode)
        except ValueError:
            raise ConfigurationUnavailable()
        read_enabled, write_enabled = definition['read'], definition['write']
        inserted_policy = connection.execute('''INSERT INTO memory_pair_policies
          (app_id,tenant_id,user_id,persona_id,policy_ref,read_enabled,write_enabled,write_ref)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING policy_epoch''',
          (identity.app_id, contact.tenant_id, contact.user_id, contact.persona_id, mode,
           read_enabled, write_enabled, new_id('w'))).fetchone()
        if inserted_policy and not write_enabled:
            connection.execute('''INSERT INTO memory_policy_intervals
              (app_id,tenant_id,user_id,persona_id,policy_epoch,paused_from)
              VALUES (%s,%s,%s,%s,%s,'-infinity')''',
              (identity.app_id, contact.tenant_id, contact.user_id, contact.persona_id, inserted_policy[0]))
        policy = connection.execute('''SELECT read_enabled,write_enabled,policy_epoch,write_ref
          FROM memory_pair_policies WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)
        ''', (identity.app_id, contact.tenant_id, contact.user_id, contact.persona_id)).fetchone()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''',
          (identity.app_id, contact.tenant_id, contact.user_id)).fetchone()[0]
        if not intention:
            connection.execute('''INSERT INTO memory_intentions
              (app_id,tenant_id,principal,operation,target,key,body_hash,session_id)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', args + (body_hash, row[0]))
        read = policy[0] and bool(identity.permissions & {'session.read', 'memory.search', 'memory.context', 'owner.read'})
        write = policy[1] and bool(identity.permissions & {'event.write', 'memory.write_explicit'})
        return {'session_id': row[0], 'scope': {
            'tenant': contact.tenant_id, 'user': contact.user_id, 'persona': contact.persona_id,
            'relation': contact.relation_id, 'channel': contact.channel, 'audience': contact.audience,
            'scene': scene or None, 'branch': branch},
            'stamp': {'version': version, 'policy_epoch': policy[2], 'branch_rev': row[8]},
            'last_seq': row[9], 'write_ref': policy[3] if write else None, 'access': {'read': read, 'write': write}}
