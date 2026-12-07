"""Rewind a session without reassigning event sequence numbers."""
import json

from services.memory.events import InvalidEvent, OpenTurn, StaleContext, _digest, _turn_action
from services.memory.policies import VersionConflict, lock_authorized_session
from services.memory.scope import lock_current_identity
from services.memory.sessions import IdempotencyConflict, new_id


def rewind(connection, identity, session_id, body, key):
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, last_seq = session[:5]
        scope = (identity.app_id, tenant, user, persona)
        epoch = connection.execute('''SELECT policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()[0]
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        intention = (identity.app_id, tenant, identity.principal, 'rewind', session_id, key)
        digest = _digest(body)
        connection.execute('''DELETE FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < now()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM memory_intentions
          WHERE (app_id,tenant_id,principal,operation,target,key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            if (prior[1]['stamp']['branch_rev'], prior[1]['stamp']['policy_epoch']) != (branch_rev, epoch):
                raise StaleContext()
            return prior[1]
        if body['if_version'] != version:
            raise VersionConflict(version)
        keep = body['keep_through_seq']
        if keep > last_seq:
            raise InvalidEvent()
        history = connection.execute('''SELECT r.event FROM memory_event_sources s JOIN memory_event_revisions r ON
          (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
           = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
          WHERE s.session_id=%s AND s.seq<=%s AND s.revoked_at IS NULL ORDER BY s.seq''',
          (session_id, keep)).fetchall()
        pending = set()
        for (event,) in history:
            data, turn = event['data'], event['meta']['turn_id']
            if data['kind'] == 'tool_call':
                pending.add((turn, data['call_id']))
            elif data['kind'] == 'tool_result':
                item = (turn, data['call_id'])
                if item not in pending:
                    raise OpenTurn()
                pending.remove(item)
            elif data['kind'] == 'turn_end' and any(item[0] == turn for item in pending):
                raise OpenTurn()
        if pending:
            raise OpenTurn()
        revoked = connection.execute('''WITH RECURSIVE descendants(id) AS (
            SELECT service_id FROM memory_event_sources WHERE session_id=%s AND seq>%s AND revoked_at IS NULL
            UNION SELECT d.derived_id FROM memory_source_dependencies d JOIN descendants x ON d.basis_id=x.id
          ) UPDATE memory_event_sources SET revoked_at=clock_timestamp()
            WHERE service_id IN (SELECT id FROM descendants) AND revoked_at IS NULL RETURNING service_id''',
          (session_id, keep)).fetchall()
        connection.execute('''DELETE FROM memory_source_embeddings e USING memory_engine_jobs j
          WHERE e.job_id=j.job_id AND j.source_id=ANY(%s)''', ([row[0] for row in revoked],))
        connection.execute('DELETE FROM memory_tool_calls WHERE session_id=%s', (session_id,))
        connection.execute('DELETE FROM memory_turns WHERE session_id=%s', (session_id,))
        for (event,) in history:
            if event['data']['kind'] != 'delivery':
                try:
                    _turn_action(connection, session_id, event)
                except InvalidEvent:
                    raise OpenTurn() from None
        next_branch = branch_rev + 1
        connection.execute('UPDATE memory_sessions SET branch_rev=%s WHERE session_id=%s', (next_branch, session_id))
        # Explicit writes do not carry branch_rev. Rotating the pair grant makes
        # an in-flight write from the abandoned branch fail closed.
        connection.execute('''UPDATE memory_pair_policies SET write_ref=%s
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)''', (new_id('w'),) + scope)
        version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''', scope[:3]).fetchone()[0]
        for (source_id,) in revoked:
            connection.execute('''INSERT INTO memory_outbox
              (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
              VALUES (%s,%s,%s,%s,%s,%s,'source.revoked',%s::jsonb)''',
              (new_id('out'),) + scope + (version, json.dumps({'source_id': source_id})))
        connection.execute('''INSERT INTO memory_outbox
          (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
          VALUES (%s,%s,%s,%s,%s,%s,'session.rewound',%s::jsonb)''', (new_id('out'),) + scope +
          (version, json.dumps({'session_id': session_id, 'branch_rev': next_branch, 'keep_through_seq': keep})))
        receipt = {'receipt_id': new_id('ack'), 'stamp': {'version': version, 'policy_epoch': epoch,
                   'branch_rev': next_branch}, 'applied': 'accepted'}
        connection.execute('''INSERT INTO memory_intentions
          (app_id,tenant_id,principal,operation,target,key,body_hash,session_id,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)''', intention + (digest, session_id, json.dumps(receipt)))
        return receipt
