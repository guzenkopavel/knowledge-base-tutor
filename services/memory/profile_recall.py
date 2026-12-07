"""Read authorized profile views through their authoritative owner."""
import json
from datetime import datetime

from services.memory.events import StaleContext
from services.memory.profile_projection_client import ProfileUnavailable, capture, fetch
from services.memory.recall import recall_sources
from services.memory.policies import lock_authorized_session
from services.memory.scope import lock_current_identity


def event_time_matches(feature, filters):
    """Apply the same inclusive/exclusive evidence-time bounds as Memory."""
    at = datetime.fromisoformat(feature['revised_at'].replace('Z', '+00:00'))
    return ((not filters.get('event_from') or at >= filters['event_from']) and
            (not filters.get('event_before') or at < filters['event_before']))


def recall_profile(connection, identity, session_id, body, *, include_local=False,
                   semantic_documents=(), vector_refs=()):
    filters = body.get('filters') or {}
    view = body.get('view') or ({'mode':'known','known_at':filters['known_at']}
                                if filters.get('known_at') else {'mode':'live'})
    if (body['purpose'] not in ('direct_answer','initiative')
            or view['mode'] == 'changes'):
        raise ProfileUnavailable()
    command = {'purpose':body['purpose'], 'view':view}
    if body.get('anchor_packet_id'):
        command.update(anchor_packet_id=body['anchor_packet_id'],turn_id=body['turn_id'])
    profile = capture(connection, identity, session_id, command)
    if profile is None:
        from services.memory.scope import ContactNotAuthorized
        raise ContactNotAuthorized()
    result = recall_sources(connection, identity, session_id, body | {'limit':32} if include_local else body,
                            semantic_documents, vector_refs)
    if tuple(result['stamp'][key] for key in ('version','policy_epoch','branch_rev')) != profile.stamp:
        raise StaleContext()
    refs = {(ref['id'],ref['rev']) for ref in body['lookup'].get('by_refs',[])}
    query = body['lookup'].get('query')
    texts=[json.dumps({'field':f['field'],'value':f['value'],'qualifier':f['qualifier']},
                      ensure_ascii=False,separators=(',',':')) for f in profile.features]
    from services.memory.profile_text_search import matching_indices
    matching=matching_indices(connection,query,texts)
    # Capture has already opened the owner-authorized projection for the
    # requested time and purpose. Revalidate that exact snapshot after the
    # optional provider call, including for historical and anchored reads.
    from services.memory.lexical_query import has_websearch_constraints
    if query is not None and not has_websearch_constraints(query):
        eligible=[i for i,f in enumerate(profile.features) if event_time_matches(f,filters)
                  and (not filters.get('kinds') or f.get('kind') in filters['kinds'])]
        from services.memory.profile_vector_search import matching_indices as semantic_matches
        selected=semantic_matches(identity.config,query,[texts[i] for i in eligible])
        matching.update(eligible[i] for i in selected)
    hits = list(result['hits']) if include_local else []
    seen = {(hit['evidence']['ref']['id'],hit['evidence']['ref']['rev']) for hit in hits}
    for index,feature in enumerate(profile.features):
        if not event_time_matches(feature, filters):
            continue
        if filters.get('kinds'):
            if 'kind' not in feature:
                raise ProfileUnavailable()
            if feature['kind'] not in filters['kinds']:
                continue
        rendered = texts[index]
        if len(rendered) > 16000:
            raise ProfileUnavailable()
        if query is None and (feature['view_id'],feature['revision']) not in refs:
            continue
        if (feature['view_id'],feature['revision']) in seen:
            continue
        if query is not None and index not in matching:
            continue
        revised = feature['revised_at']
        evidence = {'ref':{'authority':'service','id':feature['view_id'],'rev':feature['revision']},
                    'speaker':profile.scope[2],'origin':'profile_view','at':revised,'recorded_at':revised,
                    'modality':'structured','citation':'value_only'}
        hits.append({'evidence':evidence,'kind':'fact','text':rendered,'area':'profile',
                     'record_id':feature['view_id'],'record_rev':feature['revision'],'revised_at':revised})
        seen.add((feature['view_id'],feature['revision']))
        if not include_local and query is not None and len(hits) >= body.get('limit',25):
            break
    # Reopen the exact snapshot after the local query. The owner rechecks its
    # current permissions, evidence and version even for historical views.
    if body.get('anchor_packet_id'):
        from services.memory.profile_projection_client import revalidate_packet
        fresh, _ = revalidate_packet(connection, identity, session_id, body['anchor_packet_id'])
        if fresh is None:
            raise StaleContext()
    else:
        fresh = fetch(profile.scope, profile.stamp, profile.request, profile.snapshot)
    if (fresh.version,fresh.dictionary,fresh.value_hash) != (profile.version,profile.dictionary,profile.value_hash):
        raise StaleContext()
    with connection.transaction():
        lock_current_identity(connection,identity)
        session=lock_authorized_session(connection,identity,session_id)
        scope=(identity.app_id,)+tuple(session[:3])
        row=connection.execute('''SELECT p.read_enabled,p.policy_epoch,v.version,clock_timestamp()
          FROM memory_pair_policies p JOIN memory_subject_versions v USING(app_id,tenant_id,user_id)
          WHERE (p.app_id,p.tenant_id,p.user_id,p.persona_id)=(%s,%s,%s,%s) FOR SHARE OF p,v''',scope).fetchone()
        if (scope != profile.scope or not row or not row[0] or
                (row[2],row[1],session[3]) != profile.stamp or row[3] >= fresh.expires):
            raise StaleContext()
    if query is None:
        positions={(ref['id'],ref['rev']):i for i,ref in enumerate(body['lookup']['by_refs'])}
        hits.sort(key=lambda hit:positions[(hit['evidence']['ref']['id'],hit['evidence']['ref']['rev'])])
    result['hits']=hits[:body.get('limit',25)]
    return result
