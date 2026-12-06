"""Internal candidate selection. The public dispatcher must also check Profile.

Callers must keep the surrounding transaction open until reservation. No
candidate or content may be handed off solely on this module's authority.
"""
from datetime import datetime, time

from psycopg.pq import TransactionStatus

from services.memory.occurrence_identity import occurrence_id
from services.memory.occurrence_time import AmbiguousReminderTime, in_quiet_hours, is_due, reminder_time
from services.memory.policy_definitions import resolve_policy
from services.memory.policies import lock_authorized_session
from services.memory.records import BasisNotAllowed, _authorize_reminder
from services.memory.scope import ContactNotAuthorized, lock_current_identity


def _condition_allows(connection, identity, session_id, session, record_id, rev, fact, now):
    """Resolve a reminder's end condition using currently authorized evidence."""
    if not fact.get('until_event'):
        return True
    from services.memory.event_conditions import UnresolvedCondition, condition_applies, condition_bounds
    try:
        start, end, pending, uncertain = condition_bounds(
            connection, identity, session_id, session, record_id, rev, 'relation', fact, now, now, 'initiative')
        return condition_applies(start, end, pending, uncertain, {'mode': 'live'}, now)
    except UnresolvedCondition:
        return False


def due_candidates(connection, identity, session_id, now, limit=32, *, target=None, for_claim=False):
    if connection.info.transaction_status == TransactionStatus.IDLE:
        raise ValueError('candidate selection requires an outer transaction')
    if 'product.dispatch' not in identity.permissions:
        raise ContactNotAuthorized()
    if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset() is None or type(limit) is not int or not 1<=limit<=32:
        raise ValueError('invalid clock or limit')
    lock_current_identity(connection,identity)
    session=lock_authorized_session(connection,identity,session_id)
    scope=(identity.app_id,)+tuple(session[:3])
    if session[5] or session[8]!='private':
        return []
    policy=connection.execute('''SELECT policy_ref,read_enabled,write_enabled,policy_epoch FROM memory_pair_policies
      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',scope).fetchone()
    if not policy or not policy[1] or not policy[2]:
        return []
    try:
        setting=resolve_policy(identity.config,policy[0])['reminders']
    except ValueError:
        return []
    if not setting or not setting['dispatch'] or session[7] not in setting['channels']:
        return []
    quiet=setting['quiet_hours']
    if in_quiet_hours(now,quiet['zone'],time.fromisoformat(quiet['start']),time.fromisoformat(quiet['end'])):
        return []
    # This shares the subject barrier with mutations and source revocation.
    connection.execute('''SELECT version FROM memory_subject_versions
      WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''',scope[:3]).fetchone()
    rows=connection.execute('''SELECT m.record_id,m.current_rev,r.fact FROM memory_records m
      JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
      WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
        AND m.area='relation' AND m.revoked_at IS NULL AND m.initiative='allow'
        AND r.source_status='explicit' AND r.fact->>'kind'='reminder_request'
      ORDER BY m.record_id ''' + ('FOR UPDATE OF m' if for_claim else 'FOR SHARE OF m'),scope).fetchall()
    results=[]
    for record_id,rev,fact in rows:
        if (fact.get('outcome') not in ('planned','moved')
                or fact.get('effective_at') and datetime.fromisoformat(fact['effective_at'].replace('Z','+00:00'))>now
                or fact.get('effective_until') and datetime.fromisoformat(fact['effective_until'].replace('Z','+00:00'))<=now):
            continue
        try:
            window=reminder_time(fact)
        except AmbiguousReminderTime:
            continue
        if not is_due(window,now):
            continue
        if not _condition_allows(connection,identity,session_id,session,record_id,rev,fact,now):
            continue
        if connection.execute('''SELECT 1 FROM memory_policy_intervals
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)
            AND %s>=paused_from AND (paused_until IS NULL OR %s<paused_until) LIMIT 1''',
          scope+(window.due_at,window.due_at)).fetchone():
            continue
        refs=[{'id':r[0],'rev':r[1]} for r in connection.execute('''SELECT source_id,source_rev FROM memory_record_basis
          WHERE record_id=%s AND record_rev=%s ORDER BY source_id''',(record_id,rev)).fetchall()]
        try:
            _authorize_reminder(connection,identity,session,scope,'relation',fact,refs,action='dispatch')
        except BasisNotAllowed:
            continue
        occurrence=occurrence_id(scope,record_id,window.due_at)
        if target is not None and occurrence != target:
            continue
        if not for_claim and connection.execute('''SELECT 1 FROM memory_occurrence_attempts
          WHERE (app_id,tenant_id,occurrence_id)=(%s,%s,%s) AND state<>'not_sent' LIMIT 1''',
          scope[:2]+(occurrence,)).fetchone():
            continue
        results.append({'occurrence_id':occurrence,'record_id':record_id,'record_rev':rev,
                        'due_at':window.due_at,'deliver_before':window.deliver_before,
                        'content':fact['value'],'policy_epoch':policy[3]})
    return sorted(results,key=lambda item:(item['deliver_before'],item['occurrence_id']))[:limit]
