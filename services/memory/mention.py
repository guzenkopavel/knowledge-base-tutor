"""Versioned owner control over proactive use of a record and its sources."""
import json

from services.memory.events import MemoryDisabled, _digest
from services.memory.policies import VersionConflict, lock_authorized_session
from services.memory.records import RecordNotFound, _source_by_ref
from services.memory.scope import lock_current_identity
from services.memory.sessions import IdempotencyConflict, new_id


def set_mention(connection, identity, session_id, body, key):
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, _, scene, branch = session[:7]
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT write_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        intention = (identity.app_id, tenant, identity.principal, 'set_mention', session_id, key)
        digest = _digest(body)
        connection.execute('''DELETE FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < now()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if prior and bytes(prior[0]) != digest:
            raise IdempotencyConflict()
        record = connection.execute('''SELECT current_rev,initiative,revoked_at FROM memory_records
          WHERE (app_id,tenant_id,user_id,persona_id,record_id,area)=(%s,%s,%s,%s,%s,%s)
            AND (area='relation' OR (scene_key=%s AND branch=%s)) FOR UPDATE''',
          scope + (body['record_id'], body['area'], scene, branch)).fetchone()
        if not record or record[2] is not None:
            raise RecordNotFound()
        refs = connection.execute('''SELECT source_id,source_rev FROM memory_record_basis
          WHERE record_id=%s AND record_rev=%s UNION SELECT source_id,source_rev FROM memory_record_conditions
          WHERE record_id=%s AND record_rev=%s''', (body['record_id'], record[0], body['record_id'], record[0])).fetchall()
        for source_id, source_rev in refs:
            _source_by_ref(connection, identity, session, {'id': source_id, 'rev': source_rev}, body['area'])
        if prior:
            return prior[1]
        if body['if_version'] != version:
            raise VersionConflict(version)
        if not policy[0] and body['initiative'] == 'allow' and record[1] != 'allow':
            raise MemoryDisabled()
        next_rev = record[0] + 1
        version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''', scope[:3]).fetchone()[0]
        revised_at = connection.execute('''INSERT INTO memory_record_revisions
          (record_id,rev,version,fact,actor,source_status)
          SELECT record_id,%s,%s,fact,actor,source_status FROM memory_record_revisions
          WHERE record_id=%s AND rev=%s RETURNING revised_at''',
          (next_rev, version, body['record_id'], record[0])).fetchone()[0]
        for table in ('memory_record_basis', 'memory_record_conditions'):
            # Table names come from this fixed internal list, not the request.
            connection.execute(f'''INSERT INTO {table}(record_id,record_rev,source_id,source_rev)
              SELECT record_id,%s,source_id,source_rev FROM {table} WHERE record_id=%s AND record_rev=%s''',
              (next_rev, body['record_id'], record[0]))
        connection.execute('''INSERT INTO memory_event_condition_targets
          (record_id,record_rev,condition_kind,target_record_id)
          SELECT record_id,%s,condition_kind,target_record_id FROM memory_event_condition_targets
          WHERE record_id=%s AND record_rev=%s''', (next_rev, body['record_id'], record[0]))
        connection.execute('UPDATE memory_records SET current_rev=%s,initiative=%s WHERE record_id=%s',
                           (next_rev, body['initiative'], body['record_id']))
        connection.execute('''INSERT INTO memory_outbox (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
          VALUES (%s,%s,%s,%s,%s,%s,'record.revised',%s::jsonb)''', (new_id('out'),) + scope +
          (version, json.dumps({'record_id': body['record_id'], 'rev': next_rev, 'initiative': body['initiative']})))
        receipt = {'receipt_id': new_id('ack'), 'stamp': {'version': version, 'policy_epoch': policy[1],
                   'branch_rev': branch_rev}, 'applied': 'accepted', 'area': body['area'],
                   'record_id': body['record_id'], 'record_rev': next_rev, 'revised_at': revised_at.isoformat()}
        connection.execute('''INSERT INTO memory_intentions
          (app_id,tenant_id,principal,operation,target,key,body_hash,session_id,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', intention + (digest, session_id, json.dumps(receipt)))
        return receipt
