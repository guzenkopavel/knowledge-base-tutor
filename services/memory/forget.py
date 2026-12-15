"""Owner-initiated source revocation and its durable invalidation barrier."""
import json

from services.memory.events import _digest
from services.memory.policies import VersionConflict, lock_authorized_session
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import IdempotencyConflict, new_id


class SourceNotFound(Exception):
    pass


def _revoke_sources(connection, scope, service_ids):
    """Caller owns the pair and subject locks and has authorized the complete set."""
    revoked = connection.execute('''WITH RECURSIVE descendants(id) AS (
        SELECT unnest(%s::text[])
        UNION SELECT d.derived_id FROM memory_source_dependencies d JOIN descendants x ON d.basis_id=x.id
      ) UPDATE memory_event_sources SET revoked_at=clock_timestamp()
        WHERE service_id IN (SELECT id FROM descendants) AND revoked_at IS NULL RETURNING service_id''',
      (service_ids,)).fetchall()
    connection.execute('''DELETE FROM memory_source_embeddings e USING memory_engine_jobs j
      WHERE e.job_id=j.job_id AND j.source_id=ANY(%s)''', ([row[0] for row in revoked],))
    version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
      WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''', scope[:3]).fetchone()[0]
    for (service_id,) in revoked:
        connection.execute('''INSERT INTO memory_outbox
          (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
          VALUES (%s,%s,%s,%s,%s,%s,'source.revoked',%s::jsonb)''',
          (new_id('out'),) + scope + (version, json.dumps({'source_id': service_id})))
    return version


def forget_source(connection, identity, session_id, body, key):
    ref, requested_area = body['target']['source'], body['area']
    digest = _digest(body)
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, _, scene, branch = session[:7]
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        intention = (identity.app_id, tenant, identity.principal, 'forget', session_id, key)
        connection.execute('''DELETE FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < now()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            return prior[1]
        if body['if_version'] != version:
            raise VersionConflict(version)
        source = connection.execute('''SELECT s.scene_key,s.branch,s.revoked_at FROM memory_event_sources s
          JOIN memory_sessions original ON original.session_id=s.session_id
          JOIN memory_scope_grants g ON
            (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
             = (original.app_id,original.tenant_id,original.user_id,original.persona_id,original.channel,
                original.audience,original.scene_key,original.branch,%s)
          WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id)=(%s,%s,%s,%s) AND s.service_id=%s
            AND EXISTS (SELECT 1 FROM memory_event_revisions r
              WHERE (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)
                  = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
                AND r.source_rev=%s)
          FOR UPDATE OF s FOR SHARE OF g''', (identity.principal,) + scope + (ref['id'], ref['rev'])).fetchone()
        if (not source or source[2] is not None or
                (requested_area in ('relation','profile') and source[0] != '') or
                (requested_area == 'scene' and (not scene or (source[0], source[1]) != (scene, branch)))):
            raise SourceNotFound()
        version = _revoke_sources(connection, scope, [ref['id']])
        receipt = {'receipt_id': new_id('ack'), 'stamp': {'version': version, 'policy_epoch': policy[0],
                   'branch_rev': branch_rev}, 'applied': 'accepted', 'area': requested_area}
        connection.execute('''INSERT INTO memory_intentions
          (app_id,tenant_id,principal,operation,target,key,body_hash,session_id,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', intention + (digest, session_id, json.dumps(receipt)))
        return receipt


def forget_record(connection, identity, session_id, body, key):
    """Revoke one record and quarantine its supporting source fragments."""
    record_id, area = body['target']['record_id'], body['area']
    digest = _digest(body)
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, _, scene, branch = session[:7]
        scope = (identity.app_id, tenant, user, persona)
        policy_epoch = connection.execute('''SELECT policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()[0]
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        intention = (identity.app_id, tenant, identity.principal, 'forget', session_id, key)
        connection.execute('''DELETE FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < now()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            return prior[1]
        if body['if_version'] != version:
            raise VersionConflict(version)
        record = connection.execute('''SELECT scene_key,branch,revoked_at FROM memory_records
          WHERE (app_id,tenant_id,user_id,persona_id,record_id,area)=(%s,%s,%s,%s,%s,%s)
            AND (area='relation' OR (scene_key=%s AND branch=%s)) FOR UPDATE''',
          scope + (record_id, area, scene, branch)).fetchone()
        if not record or record[2] is not None:
            raise SourceNotFound()
        # Revisions may refer to distinct original sources. Quarantine their
        # transitive derivatives, retaining the area boundary of the record.
        sources = connection.execute('''WITH RECURSIVE descendants(id) AS (
            SELECT source_id FROM memory_record_basis WHERE record_id=%s
            UNION SELECT d.derived_id FROM memory_source_dependencies d JOIN descendants x ON d.basis_id=x.id
          ) SELECT id FROM descendants''', (record_id,)).fetchall()
        connection.execute('UPDATE memory_records SET revoked_at=clock_timestamp() WHERE record_id=%s', (record_id,))
        for (source_id,) in sources:
            connection.execute('''INSERT INTO memory_source_redactions(record_id,source_id,area,scene_key,branch)
              VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
              (record_id, source_id, area, record[0], record[1]))
        connection.execute('''DELETE FROM memory_source_embeddings e USING memory_engine_jobs j
          WHERE e.job_id=j.job_id AND j.source_id=ANY(%s)''', ([row[0] for row in sources],))
        version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''', scope[:3]).fetchone()[0]
        connection.execute('''INSERT INTO memory_outbox
          (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
          VALUES (%s,%s,%s,%s,%s,%s,'record.revoked',%s::jsonb)''',
          (new_id('out'),) + scope + (version, json.dumps({'record_id': record_id,
           'source_ids': [row[0] for row in sources], 'area': area, 'scene': record[0], 'branch': record[1]})))
        receipt = {'receipt_id': new_id('ack'), 'stamp': {'version': version, 'policy_epoch': policy_epoch,
                   'branch_rev': branch_rev}, 'applied': 'accepted', 'area': area}
        connection.execute('''INSERT INTO memory_intentions
          (app_id,tenant_id,principal,operation,target,key,body_hash,session_id,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', intention + (digest, session_id, json.dumps(receipt)))
        return receipt


def revoke_events(connection, identity, session_id, source_ids, key):
    """Fence even unseen IDs. The session lock orders us against append_event."""
    if 'owner.manage' not in identity.permissions:
        raise ContactNotAuthorized()
    ids = sorted(source_ids)
    digest = _digest(ids)
    with connection.transaction():
        lock_current_identity(connection, identity)
        tenant, user, persona, branch_rev = lock_authorized_session(connection, identity, session_id)[:4]
        scope = (identity.app_id, tenant, user, persona)
        epoch = connection.execute("""SELECT policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE""", scope).fetchone()[0]
        version = connection.execute("""SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE""", scope[:3]).fetchone()[0]
        intention = (identity.app_id, tenant, identity.principal, 'revokeEvents', session_id, key)
        prior = connection.execute("""SELECT body_hash,response FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)""", intention).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            return prior[1]

        args = (session_id, identity.principal, ids)
        inserted = connection.execute("""INSERT INTO memory_event_revocations(session_id,principal,source_id)
          SELECT %s,%s,unnest(%s::text[]) ON CONFLICT DO NOTHING""", args).rowcount
        sources = connection.execute("""SELECT service_id FROM memory_event_sources
          WHERE session_id=%s AND principal=%s AND source_id=ANY(%s) AND source_kind='event'
            AND revoked_at IS NULL FOR UPDATE""", args).fetchall()
        if inserted or sources:
            version = _revoke_sources(connection, scope, [row[0] for row in sources])
        receipt = {'receipt_id': new_id('ack'), 'session_id': session_id, 'source_ids': ids,
                   'stamp': {'version': version, 'policy_epoch': epoch, 'branch_rev': branch_rev},
                   'applied': 'revoked'}
        connection.execute("""INSERT INTO memory_intentions
          (app_id,tenant_id,principal,operation,target,key,body_hash,session_id,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""", intention + (digest, session_id, json.dumps(receipt)))
        return receipt
