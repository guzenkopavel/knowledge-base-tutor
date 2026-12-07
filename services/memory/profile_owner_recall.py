"""Owner-authorized live profile recall, revalidated against its authority."""
import hashlib
import json
from pydantic import ValidationError

from services.memory.events import StaleContext
from services.memory.fact_models import Fact
from services.memory.profile_changes import _locked
from services.memory.profile_mutation_client import MutationConflict, MutationUnavailable, owner_pages
from services.memory.profile_projection_client import ProfileUnavailable, _time
from services.memory.profile_recall import event_time_matches
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.recall import recall_sources
from services.memory.scope import ContactNotAuthorized
from services.user_profile.claim_models import Qualifier
from services.user_profile.projection import _between, _in_interval
from services.memory.temporal import temporal_match


def _owner_snapshot(scope, known_at=None):
    items = []
    version = None
    try:
        for version, page in owner_pages(*scope[:3],known_at=known_at):
            items.extend(page)
            if len(items) > 10000:
                raise MutationUnavailable()
    except MutationConflict:
        raise StaleContext() from None
    except MutationUnavailable:
        raise ProfileUnavailable() from None
    if version is None:
        raise ProfileUnavailable()
    try:
        for item in items:
            if (set(item) != {'claim_id','revision','state','fact','qualifier','basis_type',
                              'initiative','recorded_at','revised_at','created_at','changed_version'}
                    or item['state'] not in ('active','candidate','disputed')
                    or item['basis_type'] not in ('setting','import','memory')
                    or item['initiative'] not in ('allow','deny')
                    or type(item['changed_version']) is not int
                    or not 0 < item['changed_version'] <= version):
                raise ValueError('invalid owner claim')
            Fact.model_validate(item['fact'])
            Qualifier.model_validate(item['qualifier'])
            _time(item['recorded_at'])
            _time(item['revised_at'])
            _time(item['created_at'])
        digest=hashlib.sha256(json.dumps(items,sort_keys=True,ensure_ascii=False,
            separators=(',',':'),allow_nan=False).encode()).digest()
    except (ValidationError,ValueError,TypeError,KeyError,OverflowError):
        raise ProfileUnavailable() from None
    return version, items, digest


def recall_owner(connection, identity, session_id, body, *, include_local=False):
    if 'owner.manage' not in identity.permissions:
        raise ContactNotAuthorized()
    filters=body.get('filters') or {}
    view=body.get('view') or ({'mode':'known','known_at':filters['known_at']}
                              if filters.get('known_at') else {'mode':'live'})
    # Context packets are currently issued only for direct_answer/initiative.
    # An owner_view cannot match their purpose and therefore cannot be anchored.
    if body.get('anchor_packet_id'):
        raise StaleContext()
    if view['mode'] not in ('live','known','at','between'):
        raise ProfileUnavailable()
    with connection.transaction():
        session,scope,stamp,now,fingerprint=_locked(connection,identity,session_id)
        if body.get('min_version',0)>stamp[0]:
            raise MinimumVersionUnavailable()
        if view.get('known_at',now)>now:
            from services.memory.recall import InvalidRecallTime
            raise InvalidRecallTime()
    local=recall_sources(connection,identity,session_id,body | {'limit':32} if include_local else body)
    if tuple(local['stamp'][key] for key in ('version','policy_epoch','branch_rev')) != stamp:
        raise StaleContext()
    known_at=view['known_at'].isoformat() if view.get('known_at') else None
    version,items,digest=_owner_snapshot(scope,known_at)
    refs={(x['id'],x['rev']) for x in body['lookup'].get('by_refs',[])}
    query=body['lookup'].get('query')
    texts=[json.dumps({'field':i['fact']['field'],'value':i['fact']['value'],'qualifier':i['qualifier'],
                       'claim_kind':i['fact']['kind'],'state':i['state']},
                      ensure_ascii=False,separators=(',',':')) for i in items]
    from services.memory.profile_text_search import matching_indices
    matching=matching_indices(connection,query,texts)
    from services.memory.lexical_query import has_websearch_constraints
    if query is not None and not has_websearch_constraints(query):
        # Owner-only claims can include fields hidden from agent projections;
        # they need an explicit, separate grant before reaching a provider.
        eligible=[]
        for index,item in enumerate(items):
            if _time(item['revised_at']) > now:
                raise StaleContext()
            if (filters.get('kinds') and item['fact']['kind'] not in filters['kinds']
                    or not event_time_matches({'revised_at':item['revised_at']},filters)):
                continue
            if view['mode']=='at':
                if not _in_interval(item['fact'],_time(item['created_at']),view['valid_at']):
                    continue
                if item['fact'].get('when') and not temporal_match(item['fact'],view):
                    continue
            elif view['mode']=='between' and not _between(item['fact'],_time(item['created_at']),
                                                          view['from'],view['before']):
                continue
            eligible.append(index)
        from services.memory.profile_vector_search import owner_matching_indices
        selected=owner_matching_indices(identity.config,query,[texts[i] for i in eligible])
        matching.update(eligible[i] for i in selected)
    hits=list(local['hits']) if include_local else []
    seen={(x['evidence']['ref']['id'],x['evidence']['ref']['rev']) for x in hits}
    for index,item in enumerate(items):
        fact=item['fact']; ref=(item['claim_id'],item['revision'])
        revised=item['revised_at']
        if _time(revised)>view.get('known_at',now):
            raise StaleContext()
        if view['mode']=='at':
            if not _in_interval(fact,_time(item['created_at']),view['valid_at']):
                continue
            if fact.get('when') and not temporal_match(fact,view):
                continue
        elif view['mode']=='between' and not _between(fact,_time(item['created_at']),view['from'],view['before']):
            continue
        if ref in seen or filters.get('kinds') and fact['kind'] not in filters['kinds']:
            continue
        if not event_time_matches({'revised_at':revised},filters):
            continue
        rendered=texts[index]
        if len(rendered)>16000:
            raise ProfileUnavailable()
        if query is None and ref not in refs or query is not None and index not in matching:
            continue
        evidence={'ref':{'authority':'service','id':ref[0],'rev':ref[1]},'speaker':scope[2],
                  'origin':'profile_view','at':revised,'recorded_at':revised,'modality':'structured',
                  'citation':'value_only'}
        hits.append({'evidence':evidence,'kind':'fact','text':rendered,'area':'profile',
                     'record_id':ref[0],'record_rev':ref[1],'revised_at':revised})
        seen.add(ref)
    if _owner_snapshot(scope,known_at)[::2] != (version,digest):
        raise StaleContext()
    with connection.transaction():
        session2,scope2,stamp2,now2,fingerprint2=_locked(connection,identity,session_id,
                                                        exclusive_version=view['mode']=='live')
        if scope2!=scope or stamp2!=stamp or fingerprint2!=fingerprint:
            raise StaleContext()
        # Lock the subject version for the observation update. A profile
        # notification may be delayed, so publishing changed owner data at
        # an unchanged Memory barrier would hide that change from clients.
        current=stamp2[0]
        if current != stamp[0]:
            raise StaleContext()
        row=connection.execute('''SELECT profile_version FROM memory_profile_observations
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) ORDER BY memory_version DESC LIMIT 1''',scope[:3]).fetchone()
        latest=row[0] if row else 0
        if version < latest:
            raise StaleContext()
        if view['mode']=='live' and version > latest:
            current=connection.execute('''UPDATE memory_subject_versions SET version=version+1
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''',scope[:3]).fetchone()[0]
        if view['mode']=='live':
            connection.execute('''INSERT INTO memory_profile_observations
              (app_id,tenant_id,user_id,memory_version,profile_version) VALUES (%s,%s,%s,%s,%s)
              ON CONFLICT (app_id,tenant_id,user_id,memory_version) DO NOTHING''',scope[:3]+(current,version))
        local['stamp']['version']=current
    if query is None:
        positions={(ref['id'],ref['rev']):i for i,ref in enumerate(body['lookup']['by_refs'])}
        hits.sort(key=lambda hit:positions[(hit['evidence']['ref']['id'],hit['evidence']['ref']['rev'])])
    local['hits']=hits[:body.get('limit',25)]
    return local
