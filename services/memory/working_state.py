"""Current working history; sources are re-authorized on every read."""
import json

import tiktoken

from services.memory.events import StaleContext
from services.memory.policies import lock_authorized_session
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.scope import lock_current_identity


class BudgetTooSmall(Exception):
    def __init__(self, minimum):
        self.minimum = minimum


class WorkingStateUnavailable(Exception):
    pass


def token_count(summary, tail, open_calls):
    payload = json.dumps({'summary': summary, 'tail': tail, 'open_calls': open_calls},
                         sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    try:
        return len(tiktoken.get_encoding('o200k_base').encode(payload, disallowed_special=()))
    except Exception as exc:
        raise WorkingStateUnavailable() from exc


def snapshot(connection, identity, session_id):
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, last_seq, scene, branch = session[:7]
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT read_enabled,policy_epoch,write_enabled FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()[0]
        rows = []
        if policy[0]:
            rows = connection.execute('''SELECT s.seq,r.event,s.service_id,s.current_rev
              FROM memory_event_sources s JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
                =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
              WHERE s.session_id=%s AND s.revoked_at IS NULL AND s.source_kind='event'
                AND NOT EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
                  AND (d.area='relation' OR (d.area='scene' AND d.scene_key=%s AND d.branch=%s)))
                AND NOT EXISTS (SELECT 1 FROM memory_record_basis old
                  JOIN memory_records m ON m.record_id=old.record_id
                  WHERE old.source_id=s.service_id AND old.source_rev=s.current_rev AND m.revoked_at IS NULL
                    AND (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(s.app_id,s.tenant_id,s.user_id,s.persona_id)
                    AND (m.area='relation' OR (m.scene_key=%s AND m.branch=%s))
                    AND old.record_rev<m.current_rev AND NOT EXISTS
                      (SELECT 1 FROM memory_record_basis current WHERE current.record_id=m.record_id
                       AND current.record_rev=m.current_rev AND current.source_id=old.source_id
                       AND current.source_rev=old.source_rev))
              ORDER BY s.seq FOR SHARE OF s''', (session_id, scene, branch, scene, branch)).fetchall()
            # A result can be revoked independently of its call.  The durable
            # runtime marker survives that erasure: exposing the remaining call
            # as open would incorrectly invite a second execution.  Hide the
            # orphaned call as well; never reconstruct the erased result.
            completed = {row[0] for row in connection.execute('''SELECT call_id FROM memory_tool_calls
              WHERE session_id=%s AND completed FOR SHARE''', (session_id,)).fetchall()}
            visible_results = {event['data']['call_id'] for _, event, _, _ in rows
                               if event['data']['kind'] == 'tool_result'}
            rows = [row for row in rows if not (row[1]['data']['kind'] == 'tool_call'
                    and row[1]['data']['call_id'] in completed
                    and row[1]['data']['call_id'] not in visible_results)]
        return session, policy, version, rows


def render(session, policy, version, rows, budget, summary=None, checkpoint_id=None, expires_at=None,
           mode='stored'):
        branch_rev, last_seq = session[3:5]
        tail, calls = [], {}
        for seq, event, service_id, rev in rows:
            if summary is None or seq > summary['through_seq']:
                tail.append({'seq': seq, 'event': event})
            data, meta = event['data'], event['meta']
            if data['kind'] == 'tool_call':
                calls[data['call_id']] = {'turn_id': meta['turn_id'], 'call_id': data['call_id'],
                    'name': data['name'], 'source': {'authority': 'client' if mode == 'transient' else 'service',
                                                     'id': service_id, 'rev': rev}}
            elif data['kind'] == 'tool_result':
                calls.pop(data['call_id'], None)
        open_calls = list(calls.values())
        used = token_count(summary, tail, open_calls)
        if used > budget or len(tail) > 2048 or len(open_calls) > 128:
            raise BudgetTooSmall(used)
        return {'mode': mode, 'stamp': {'version': version, 'policy_epoch': policy[1],
                 'branch_rev': branch_rev}, 'snapshot_seq': last_seq if mode == 'transient' or policy[0] else 0,
                'checkpoint_id': checkpoint_id, 'summary': summary, 'tail': tail, 'open_calls': open_calls,
                'used_tokens': used, 'coverage': {'observation': 'unknown_gaps',
                 'facts': 'partial' if policy[0] and mode == 'stored' else 'not_requested',
                 'pending': bool(policy[0] and mode == 'stored')},
                'checkpoint_expires_at': expires_at.isoformat() if expires_at is not None else None}


def dependencies(rows, through_seq):
    # A delivery can arrive after the compacted boundary and still change
    # which part of an earlier generated message was actually shown.
    prefix = {(source_id, rev) for seq, _, source_id, rev in rows if seq <= through_seq}
    return [[seq, source_id, rev] for seq, event, source_id, rev in rows
            if seq <= through_seq or (event['data']['kind'] == 'delivery' and
                (event['data']['target']['id'], event['data']['target']['rev']) in prefix)]


def checked_checkpoint(connection, session_id, session, policy, rows, checkpoint_id):
    cp = connection.execute('''SELECT branch_rev,policy_epoch,through_seq,summary,dependencies,expires_at
      FROM memory_checkpoints WHERE checkpoint_id=%s AND session_id=%s AND expires_at>clock_timestamp() FOR SHARE''',
      (checkpoint_id, session_id)).fetchone()
    if (not cp or not policy[0] or cp[0] != session[3] or cp[1] != policy[1]
            or cp[4] != dependencies(rows, cp[2])):
        raise StaleContext()
    return cp[3], cp[5]


def get_working_state(connection, identity, session_id, min_version, checkpoint_id, budget):
    with connection.transaction():
        session, policy, version, rows = snapshot(connection, identity, session_id)
        if min_version is not None and version < min_version:
            raise MinimumVersionUnavailable()
        summary = expiry = None
        if checkpoint_id is not None:
            summary, expiry = checked_checkpoint(connection, session_id, session, policy, rows, checkpoint_id)
        return render(session, policy, version, rows, budget, summary, checkpoint_id, expiry)
