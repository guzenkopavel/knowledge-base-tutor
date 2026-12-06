"""Resolve event-bound rules against authorized event revisions."""
from services.memory.records import BasisNotAllowed, _source_by_ref
from services.memory.temporal import _interval
from zoneinfo import ZoneInfoNotFoundError


class UnresolvedCondition(Exception):
    pass


def condition_bounds(connection, identity, session_id, session, record_id, revision, area, fact, known_at, now, purpose):
    """Return definite bounds and uncertain event intervals.

    Start/end are confirmed event times. Historical knowledge is selected
    separately from event time; current target evidence must remain readable.
    """
    wanted = []
    if fact.get('until_event'):
        wanted.append(('until',fact['until_event']))
    when = fact.get('when') or {}
    if when.get('precision') == 'after_event':
        if not when.get('trigger'):
            raise UnresolvedCondition()
        wanted.append(('after',when['trigger']))
    if not wanted:
        return None,None,False,[]
    from services.memory.recall import recall_sources
    start,end,pending,uncertain = None,None,False,[]
    for kind,ref in wanted:
        try:
            _source_by_ref(connection,identity,session,ref,area)
        except BasisNotAllowed:
            raise UnresolvedCondition() from None
        target = connection.execute('''SELECT m.record_id,m.current_rev,r.fact,r.source_status
          FROM memory_event_condition_targets c JOIN memory_records m ON m.record_id=c.target_record_id
          JOIN LATERAL (SELECT fact,source_status FROM memory_record_revisions v
            WHERE v.record_id=m.record_id AND memory_knowledge_time(v.commit_transaction)<=%s ORDER BY v.rev DESC LIMIT 1) r ON true
          WHERE c.record_id=%s AND c.record_rev=%s AND c.condition_kind=%s AND m.revoked_at IS NULL
          FOR SHARE OF m''',(known_at,record_id,revision,kind)).fetchone()
        if not target:
            raise UnresolvedCondition()
        target_id,current_rev,event,status = target
        if (status != 'explicit' or event.get('kind') not in ('reported_plan','reported_event')
                or event.get('until_event') or (event.get('when') or {}).get('precision') == 'after_event'):
            raise UnresolvedCondition()
        current = connection.execute('''SELECT fact,source_status FROM memory_record_revisions
          WHERE record_id=%s AND rev=%s''',(target_id,current_rev)).fetchone()
        if not current:
            raise UnresolvedCondition()
        current_event,current_status = current
        if (current_status != 'explicit' or current_event.get('kind') not in ('reported_plan','reported_event')
                or current_event.get('until_event') or (current_event.get('when') or {}).get('precision') == 'after_event'):
            raise UnresolvedCondition()
        known_rev = connection.execute('''SELECT rev FROM memory_record_revisions WHERE record_id=%s
          AND memory_knowledge_time(commit_transaction)<=%s ORDER BY rev DESC LIMIT 1''',(target_id,known_at)).fetchone()[0]
        for event_rev,cutoff in ((known_rev,known_at),(current_rev,now)):
            basis = connection.execute('''SELECT source_id,source_rev FROM memory_record_basis
              WHERE record_id=%s AND record_rev=%s ORDER BY source_id,source_rev''',
              (target_id,event_rev)).fetchall()
            if not basis or len(basis)>16:
                raise UnresolvedCondition()
            refs = [{'id':source,'rev':rev} for source,rev in basis]
            opened = recall_sources(connection,identity,session_id,{'lookup':{'by_refs':refs},'purpose':purpose,
                'view':{'mode':'known','known_at':cutoff},'limit':16})['hits']
            allowed = {(hit['evidence']['ref']['id'],hit['evidence']['ref']['rev']) for hit in opened}
            if any((ref['id'],ref['rev']) not in allowed for ref in refs):
                raise UnresolvedCondition()
        outcome = event.get('outcome')
        if outcome in ('planned','moved','cancelled') or outcome is None and event['kind']=='reported_plan':
            if kind == 'after':
                pending = True
            continue
        event_when = event.get('when') or {}
        if outcome != 'occurred':
            raise UnresolvedCondition()
        try:
            interval = _interval(event_when)
        except (ValueError,KeyError,OverflowError,ZoneInfoNotFoundError):
            raise UnresolvedCondition() from None
        if not interval:
            raise UnresolvedCondition()
        earliest,latest = interval
        if latest is not None:
            uncertain.append((earliest,latest))
        if kind == 'after':
            beginning = latest or earliest
            start = beginning if start is None else max(start,beginning)
        else:
            end = earliest if end is None else min(end,earliest)
    return start,end,pending,uncertain


def condition_applies(start,end,pending,uncertain,view,now):
    if pending:
        return False
    mode = view['mode']
    if mode == 'between':
        lower,upper = view['from'],view['before']
        # A range may cross the uncertain interval but still contain a
        # definitely applicable portion. Return it only when that definite
        # intersection is nonempty; never infer an instant within the gap.
        return ((start is None or start < upper) and (end is None or end > lower)
                and (start is None or end is None or start < end))
    at = view['valid_at'] if mode == 'at' else now
    if any(begin <= at < finish for begin,finish in uncertain):
        raise UnresolvedCondition()
    return (start is None or start <= at) and (end is None or at < end)
