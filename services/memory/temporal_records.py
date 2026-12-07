"""Reconstruct authorized explicit revisions at a knowledge-time boundary."""
from datetime import datetime
import json

from services.memory.temporal import temporal_match, time_reading


def temporal_hits(connection, identity, session_id, session, body, scope, known_at, now,
                  candidate_rows=None, with_position=False, with_evidence=False, fact_only=False):
    # The caller holds the current policy and subject version locks. Every
    # historical basis is additionally reopened with today's authorization.
    from services.memory.recall import recall_sources

    scene, branch = session[5:7]
    rows = candidate_rows if candidate_rows is not None else connection.execute('''SELECT m.record_id,r.rev,m.area,r.fact,r.revised_at,m.initiative,r.version
      FROM memory_records m JOIN LATERAL (
        SELECT rev,fact,memory_knowledge_time(v.commit_transaction) AS revised_at,version FROM memory_record_revisions v
        WHERE v.record_id=m.record_id AND memory_knowledge_time(v.commit_transaction)<=%s ORDER BY v.rev DESC LIMIT 1
      ) r ON true
      WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
        AND m.revoked_at IS NULL AND (m.area='relation' OR (m.scene_key=%s AND m.branch=%s))
      ORDER BY m.record_id''', (known_at,) + scope + (scene,branch))
    # No raw value is returned until every historical basis is reopened.
    results = []
    filters = body.get('filters') or {}
    requested_refs = {(ref['id'],ref['rev']) for ref in body['lookup'].get('by_refs', [])}
    for record_id, rev, area, fact, revised_at, initiative, version in rows:
        if filters.get('area') and filters['area'] != area:
            continue
        if filters.get('kinds') and fact['kind'] not in filters['kinds']:
            continue
        if body['purpose'] == 'initiative' and initiative != 'allow':
            continue
        if (body['view']['mode']=='at' and body['view']['valid_at']>now
                and fact['kind'] not in ('reported_plan','reminder_request','stated_preference')):
            continue
        if body['view']['mode'] == 'live' and fact['kind'] == 'stated_preference':
            start = fact.get('effective_at')
            end = fact.get('effective_until')
            if (start and datetime.fromisoformat(start.replace('Z','+00:00')) > now or
                    end and datetime.fromisoformat(end.replace('Z','+00:00')) <= now):
                continue
            when = fact.get('when') or {}
            precision = when.get('precision')
            if (precision and precision not in ('unknown','after_event')
                    and not (precision in ('day','weekly') and not when.get('zone'))
                    and not temporal_match(fact,{'mode':'at','valid_at':now})):
                continue
        match_fact = fact
        has_condition = fact.get('until_event') or (fact.get('when') or {}).get('precision') == 'after_event'
        # An unbound relative time has no condition source to authorize. It is
        # searchable as a historical assertion with unresolved time, but must
        # never match a requested event-time slice or become an active rule.
        when = fact.get('when') or {}
        unbound = (when.get('precision') == 'after_event' and not when.get('trigger')
                   and not fact.get('until_event'))
        if unbound and body['view']['mode'] in ('at', 'between'):
            continue
        if has_condition and not unbound:
            from services.memory.event_conditions import UnresolvedCondition, condition_applies, condition_bounds
            try:
                start,end,pending,uncertain = condition_bounds(connection,identity,session_id,session,record_id,rev,
                    area,fact,known_at,now,body['purpose'])
            except UnresolvedCondition:
                continue
            try:
                applicable = condition_applies(start,end,pending,uncertain,body['view'],
                                               known_at if body['view']['mode']=='known' else now)
            except UnresolvedCondition:
                if body['view']['mode'] not in ('changes','known'):
                    continue
                applicable = False
            if not applicable and body['view']['mode'] not in ('changes','known'):
                continue
            match_fact = dict(fact)
            match_fact.pop('until_event',None)
            if (match_fact.get('when') or {}).get('precision') == 'after_event':
                match_fact.pop('when')
            if start and (not match_fact.get('effective_at') or start > datetime.fromisoformat(match_fact['effective_at'].replace('Z','+00:00'))):
                match_fact['effective_at'] = start.isoformat()
            if end and (not match_fact.get('effective_until') or end < datetime.fromisoformat(match_fact['effective_until'].replace('Z','+00:00'))):
                match_fact['effective_until'] = end.isoformat()
        if not temporal_match(match_fact,body['view']):
            continue
        basis = connection.execute('''SELECT source_id,source_rev FROM memory_record_basis
          WHERE record_id=%s AND record_rev=%s ORDER BY source_id,source_rev''', (record_id,rev)).fetchall()
        if not basis or len(basis)>32 or requested_refs and not requested_refs.intersection(basis):
            continue
        # Conditions are not exposed as evidence until their causal state has
        # been resolved; otherwise a historical fact could outlive its trigger.
        if not has_condition and connection.execute('''SELECT 1 FROM memory_record_conditions WHERE record_id=%s AND record_rev=%s LIMIT 1''',
                                                    (record_id,rev)).fetchone():
            continue
        refs = [{'id':source_id,'rev':source_rev} for source_id,source_rev in basis]
        opened = recall_sources(connection, identity, session_id,
            {'lookup':{'by_refs':refs},'purpose':body['purpose'],
             'view':{'mode':'known','known_at':known_at},'limit':32})['hits']
        evidence_by_ref = {(item['evidence']['ref']['id'],item['evidence']['ref']['rev']):item['evidence']
                           for item in opened}
        if any(ref not in evidence_by_ref for ref in basis):
            continue
        eligible = [evidence_by_ref[ref] for ref in basis]
        if filters.get('event_from'):
            eligible = [e for e in eligible if e['at'] and datetime.fromisoformat(
                e['at'].replace('Z','+00:00')) >= filters['event_from']]
        if filters.get('event_before'):
            eligible = [e for e in eligible if e['at'] and datetime.fromisoformat(
                e['at'].replace('Z','+00:00')) < filters['event_before']]
        if requested_refs:
            eligible = [e for e in eligible if (e['ref']['id'],e['ref']['rev']) in requested_refs]
        if not eligible:
            continue
        if (body['view']['mode']=='at' and not fact.get('effective_at') and not fact.get('when')
                and body['view']['valid_at'] < min(datetime.fromisoformat(e['at'].replace('Z','+00:00'))
                                                   for e in evidence_by_ref.values())):
            # A timeless assertion cannot be projected back before its earliest
            # known supporting utterance without an explicit validity date.
            continue
        if body['view']['mode']=='between' and not fact.get('effective_at') and not fact.get('when'):
            # An open-ended assertion with an event-derived or explicit end
            # is not evidence that it already held before its first source.
            # Both the requested interval and the effective end must have a
            # nonempty intersection with the supported period.
            first = min(datetime.fromisoformat(e['at'].replace('Z','+00:00'))
                        for e in evidence_by_ref.values())
            effective_end = match_fact.get('effective_until')
            if (body['view']['before'] <= first or
                    effective_end and datetime.fromisoformat(effective_end.replace('Z','+00:00')) <= first):
                continue
        value = fact['value'] if isinstance(fact['value'],str) else json.dumps(fact['value'],ensure_ascii=False)
        searchable = ' '.join([fact['field'],value] + ([] if fact_only else [e.get('excerpt','') for e in eligible]))
        from services.memory.lexical_query import lexical_query
        if body['lookup'].get('query') and not connection.execute('''SELECT
          to_tsvector('russian'::regconfig,%s) @@ websearch_to_tsquery('russian'::regconfig,%s)''',
          (searchable,lexical_query(body['lookup']['query']))).fetchone()[0]:
            continue
        evidence = eligible[0]
        text = value or evidence.get('excerpt')
        if not text:
            continue
        reference_time = (body['view']['valid_at'] if body['view']['mode'] == 'at'
                          else known_at if body['view']['mode'] == 'known' else now)
        hit = {'evidence':evidence,'record_id':record_id,'record_rev':rev,'revised_at':revised_at.isoformat(),
               'kind':'advice' if fact['kind']=='agent_advice' else 'fact', 'text':text,
               'area':area,'time':time_reading(fact,reference_time)}
        if has_condition and not unbound:
            review = fact.get('review_after')
            try:
                effective_now = condition_applies(start,end,pending,uncertain,{'mode':'live'},reference_time)
            except UnresolvedCondition:
                hit['time']['status'] = 'unresolved'
            else:
                if not effective_now:
                    hit['time']['status'] = 'expired' if end and reference_time >= end else 'planned'
                elif review and datetime.fromisoformat(review.replace('Z','+00:00')) <= reference_time:
                    hit['time']['status'] = 'needs_check'
                else:
                    hit['time']['status'] = 'active'
        result = (hit, [evidence_by_ref[ref] for ref in basis], fact) if with_evidence else hit
        results.append(((version,record_id),result) if with_position else result)
        if len(results)>=body.get('limit',25):
            break
    return results
