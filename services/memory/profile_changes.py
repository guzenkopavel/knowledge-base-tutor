"""Version-ordered change pages with Profile; cursors contain no values."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from services.memory.changes import _digest
from services.memory.events import StaleContext
from services.memory.packets import grant_fingerprint
from services.memory.policies import lock_authorized_session
from services.memory.profile_projection_client import ProfileUnavailable, capture, fetch
from services.memory.profile_recall import event_time_matches
from services.memory.recall import recall_sources
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import new_id


def _semantic_cursor_ids(stored, features):
    """Validate a cursor's opaque matches against its revalidated snapshot."""
    ids = [] if stored is None else stored
    available = {feature['view_id'] for feature in features}
    if (not isinstance(ids, list) or len(ids) > len(available)
            or any(not isinstance(item, str) or item not in available for item in ids)
            or len(set(ids)) != len(ids)):
        raise StaleContext()
    return ids


def _locked(connection, identity, session_id, *, exclusive_version=False):
    lock_current_identity(connection,identity)
    session=lock_authorized_session(connection,identity,session_id)
    scope=(identity.app_id,)+tuple(session[:3])
    row=connection.execute('''SELECT p.read_enabled,p.policy_epoch,v.version,clock_timestamp()
      FROM memory_pair_policies p JOIN memory_subject_versions v USING(app_id,tenant_id,user_id)
      WHERE (p.app_id,p.tenant_id,p.user_id,p.persona_id)=(%s,%s,%s,%s) FOR SHARE OF p ''' +
      ('FOR UPDATE OF v' if exclusive_version else 'FOR SHARE OF v'),scope).fetchone()
    if not row or not row[0]:
        raise ContactNotAuthorized()
    return session,scope,(row[2],row[1],session[3]),row[3],grant_fingerprint(connection,identity,scope)


def changes(connection, identity, session_id, body, *, include_local=False):
    filters=body.get('filters') or {}
    if body['purpose'] not in ('direct_answer','initiative') or body.get('anchor_packet_id'):
        raise ProfileUnavailable()
    digest=_digest(body)
    cursor=body['view'].get('cursor')
    saved=None
    if cursor:
        with connection.transaction():
            session,scope,stamp,now,fingerprint=_locked(connection,identity,session_id)
            if body.get('min_version') is not None and stamp[0]<body['min_version']:
                raise MinimumVersionUnavailable()
            saved=connection.execute('''SELECT app_id,tenant_id,user_id,persona_id,principal,credential_digest,
              session_id,config_revision,version,policy_epoch,branch_rev,grant_fingerprint,request_digest,
              owner_request,owner_snapshot,owner_version,dictionary_version,value_hash,clock,expires_at,
              after_version,after_id,semantic_matches FROM memory_profile_changes_cursors WHERE cursor_id=%s FOR SHARE''',(cursor,)).fetchone()
            expected=scope+(identity.principal,identity.credential_digest,session_id,identity.config_revision)+stamp+(fingerprint,digest)
            if not saved or tuple(saved[:13])!=expected or now>=saved[19]:
                raise StaleContext()
        profile=fetch(scope,stamp,saved[13],saved[14])
        if (profile.version,profile.dictionary,profile.value_hash)!=(saved[15],saved[16],bytes(saved[17])):
            raise StaleContext()
        clock=saved[18]
        after=(saved[20],saved[21])
        expires=min(saved[19],profile.expires)
    else:
        profile=capture(connection,identity,session_id,{'purpose':body['purpose'],'view':body['view']})
        if profile is None:
            raise ContactNotAuthorized()
        # The profile snapshot's time is the common knowledge cutoff. Reuse
        # Memory's clock and contact computation at this exact instant.
        at=datetime.fromisoformat(profile.request['as_of'].replace('Z','+00:00'))
        clock_body=body | {'view':{'mode':'known','known_at':at}, 'lookup':{'by_refs':[{'id':'no-such-source','rev':1}]}}
        clock_result=recall_sources(connection,identity,session_id,clock_body)
        if tuple(clock_result['stamp'][k] for k in ('version','policy_epoch','branch_rev'))!=profile.stamp:
            raise StaleContext()
        clock=clock_result['clock']
        clock.update(as_of=at.isoformat(),known_at=at.isoformat(),view={'mode':'changes',
                     'since_version':body['view']['since_version']})
        if clock['zone']:
            clock['local_date']=at.astimezone(ZoneInfo(clock['zone'])).date().isoformat()
        after=(body['view']['since_version'],'') if include_local else (0,'')
        from services.memory.context import _boundaries
        with connection.transaction():
            session,scope,stamp,now,fingerprint=_locked(connection,identity,session_id)
            if scope!=profile.scope or stamp!=profile.stamp:
                raise StaleContext()
            upcoming=[]
            if include_local:
                upcoming=[row[0] for row in connection.execute('''SELECT r.fact FROM memory_records m
                  JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
                  WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s) AND m.revoked_at IS NULL
                    AND (m.area='relation' OR (m.scene_key=%s AND m.branch=%s))''',
                  scope+(session[5],session[6])).fetchall()]
            expires=min(profile.expires,_boundaries(at,identity.config.get('timezone'),[],upcoming))
    refs={(ref['id'],ref['rev']) for ref in body['lookup'].get('by_refs',[])}
    query=body['lookup'].get('query')
    texts=[json.dumps({'field':f['field'],'value':f['value'],'qualifier':f['qualifier']},
                      ensure_ascii=False,separators=(',',':')) for f in profile.features]
    from services.memory.profile_text_search import matching_indices
    matching=matching_indices(connection,query,texts)
    from services.memory.lexical_query import has_websearch_constraints
    if has_websearch_constraints(query):
        # Do not reuse semantic candidates saved by older cursors either.
        semantic_ids=[]
    elif saved:
        semantic_ids=_semantic_cursor_ids(saved[22],profile.features)
    else:
        semantic_ids=[]
        if query is not None:
            eligible=[i for i,f in enumerate(profile.features)
                      if event_time_matches(f,filters)
                      and (not filters.get('kinds') or f.get('kind') in filters['kinds'])]
            from services.memory.profile_vector_search import matching_indices as semantic_matches
            selected=semantic_matches(identity.config,query,[texts[i] for i in eligible])
            semantic_ids=[profile.features[eligible[i]]['view_id'] for i in sorted(selected)]
    matched_ids=set(semantic_ids)
    matching.update(i for i,feature in enumerate(profile.features) if feature['view_id'] in matched_ids)
    hits=[]
    for index,feature in enumerate(profile.features):
        if not event_time_matches(feature,filters):
            continue
        if 'changed_version' not in feature or filters.get('kinds') and 'kind' not in feature:
            raise ProfileUnavailable()
        position=(feature['changed_version'],feature['view_id'])
        if (not include_local and position<=after) or filters.get('kinds') and feature['kind'] not in filters['kinds']:
            continue
        if query is None and (feature['view_id'],feature['revision']) not in refs:
            continue
        rendered=texts[index]
        if len(rendered)>16000:
            raise ProfileUnavailable()
        if query is not None and index not in matching:
            continue
        revised=feature['revised_at']
        evidence={'ref':{'authority':'service','id':feature['view_id'],'rev':feature['revision']},
                  'speaker':profile.scope[2],'origin':'profile_view','at':revised,'recorded_at':revised,
                  'modality':'structured','citation':'value_only'}
        hits.append((position,{'evidence':evidence,'kind':'fact','text':rendered,'area':'profile',
                     'record_id':feature['view_id'],'record_rev':feature['revision'],'revised_at':revised}))
    hits.sort(key=lambda item:item[0])
    fresh=fetch(profile.scope,profile.stamp,profile.request,profile.snapshot)
    if (fresh.version,fresh.dictionary,fresh.value_hash)!=(profile.version,profile.dictionary,profile.value_hash):
        raise StaleContext()
    expires=min(expires,fresh.expires)
    with connection.transaction():
        session,scope,stamp,now,fingerprint=_locked(connection,identity,session_id)
        if body.get('min_version') is not None and stamp[0]<body['min_version']:
            raise MinimumVersionUnavailable()
        if scope!=profile.scope or stamp!=profile.stamp or now>=expires:
            raise StaleContext()
        if saved and (fingerprint!=saved[11] or now>=saved[19]):
            raise StaleContext()
        if include_local:
            # Profile versions are a separate clock. The first Memory barrier
            # that observed a version assigns it a position in this snapshot.
            mapped=[]
            for (owner_version,view_id),hit in hits:
                observed=connection.execute('''SELECT min(memory_version) FROM memory_profile_observations
                  WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND profile_version >= %s
                    AND memory_version<=%s''',scope[:3]+(owner_version,stamp[0])).fetchone()[0]
                if observed is None:
                    raise StaleContext()
                position=(observed,'p:'+view_id)
                if position>after and observed>body['view']['since_version']:
                    mapped.append((position,hit))
            from services.memory.changes import changes_page
            as_of=datetime.fromisoformat(clock['as_of'].replace('Z','+00:00'))
            local=changes_page(connection,identity,session_id,session,body | {'limit':32},scope,
                {'version':stamp[0],'policy_epoch':stamp[1],'branch_rev':stamp[2]},now,
                pinned=(as_of,expires,after),return_positions=True)
            hits=sorted(local+mapped,key=lambda item:item[0])
        next_cursor=None
        limit=body.get('limit',25)
        if len(hits)>limit:
            next_cursor=new_id('cur')
            position=hits[limit-1][0]
            connection.execute('''INSERT INTO memory_profile_changes_cursors
              (cursor_id,app_id,tenant_id,user_id,persona_id,principal,credential_digest,session_id,config_revision,
               version,policy_epoch,branch_rev,grant_fingerprint,request_digest,owner_request,owner_snapshot,owner_version,
               dictionary_version,value_hash,clock,expires_at,after_version,after_id,semantic_matches)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
              (next_cursor,)+scope+(identity.principal,identity.credential_digest,session_id,identity.config_revision)+
              stamp+(fingerprint,digest,Jsonb(profile.request),profile.snapshot,profile.version,profile.dictionary,
                     profile.value_hash,Jsonb(clock),expires,*position,Jsonb(semantic_ids)))
        return {'stamp':{'version':stamp[0],'policy_epoch':stamp[1],'branch_rev':stamp[2]},
                'hits':[hit for _,hit in hits[:limit]],'next_cursor':next_cursor,
                'coverage':{'observation':'unknown_gaps','facts':'partial','pending':True},'clock':clock}
