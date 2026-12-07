"""Authorized owner change pages, pinned to a value-free Memory cursor."""
import json
from datetime import datetime, timedelta

from psycopg.types.json import Jsonb

from services.memory.changes import _digest, changes_page
from services.memory.context import _boundaries
from services.memory.events import StaleContext
from services.memory.profile_changes import _locked
from services.memory.profile_owner_recall import _owner_snapshot
from services.memory.profile_projection_client import ProfileUnavailable, _time
from services.memory.profile_recall import event_time_matches
from services.memory.read_records import MinimumVersionUnavailable
from services.memory.recall import recall_sources
from services.memory.scope import ContactNotAuthorized
from services.memory.sessions import new_id


def changes(connection, identity, session_id, body, *, include_local=False):
    if 'owner.manage' not in identity.permissions:
        raise ContactNotAuthorized()
    if body.get('anchor_packet_id'):
        raise StaleContext()
    selection = _digest(body)
    cursor = body['view'].get('cursor')
    since = body['view']['since_version']
    with connection.transaction():
        session, scope, stamp, now, fingerprint = _locked(connection, identity, session_id)
        if since > stamp[0] or body.get('min_version', 0) > stamp[0]:
            raise MinimumVersionUnavailable()
        saved = None
        if cursor:
            saved = connection.execute('''SELECT app_id,tenant_id,user_id,persona_id,principal,credential_digest,
              session_id,config_revision,version,policy_epoch,branch_rev,grant_fingerprint,request_digest,
              owner_request,owner_snapshot,owner_version,dictionary_version,value_hash,clock,expires_at,
              after_version,after_id FROM memory_profile_changes_cursors WHERE cursor_id=%s FOR SHARE''',
              (cursor,)).fetchone()
            expected = scope+(identity.principal,identity.credential_digest,session_id,identity.config_revision)+stamp+(fingerprint,selection)
            if (not saved or tuple(saved[:13]) != expected or now >= saved[19]
                    or saved[13] != {'kind':'owner-v1'} or saved[14] != 'owner-v1' or saved[16] != 0):
                raise StaleContext()
    version, items, digest = _owner_snapshot(scope)
    if saved and (version != saved[15] or digest != bytes(saved[17])):
        raise StaleContext()
    if not saved:
        with connection.transaction():
            session2, scope2, stamp2, now, fingerprint2 = _locked(connection,identity,session_id,exclusive_version=True)
            if scope2 != scope or stamp2 != stamp or fingerprint2 != fingerprint:
                raise StaleContext()
            previous = connection.execute('''SELECT profile_version FROM memory_profile_observations
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) ORDER BY memory_version DESC LIMIT 1''',scope[:3]).fetchone()
            latest = previous[0] if previous else 0
            if version < latest:
                raise StaleContext()
            if version > latest:
                new_version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
                  WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''',scope[:3]).fetchone()[0]
                stamp = (new_version,stamp[1],stamp[2])
            connection.execute('''INSERT INTO memory_profile_observations
              (app_id,tenant_id,user_id,memory_version,profile_version) VALUES (%s,%s,%s,%s,%s)
              ON CONFLICT (app_id,tenant_id,user_id,memory_version) DO NOTHING''',scope[:3]+(stamp[0],version))
        clock_body = body | {'view':{'mode':'known','known_at':now},
                             'lookup':{'by_refs':[{'id':'no-such-source','rev':1}]}}
        result = recall_sources(connection,identity,session_id,clock_body)
        if tuple(result['stamp'][k] for k in ('version','policy_epoch','branch_rev')) != stamp:
            raise StaleContext()
        clock = result['clock']
        clock.update(as_of=now.isoformat(),known_at=now.isoformat(),
                     view={'mode':'changes','since_version':since})
        after = (since,'')
        upcoming = [item['fact'] for item in items]
        if include_local:
            with connection.transaction():
                upcoming.extend(row[0] for row in connection.execute('''SELECT r.fact FROM memory_records m
                  JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
                  WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s) AND m.revoked_at IS NULL
                    AND (m.area='relation' OR (m.scene_key=%s AND m.branch=%s))''',
                  scope+(session[5],session[6])).fetchall())
        expires = min(now+timedelta(minutes=5),_boundaries(now,identity.config.get('timezone'),[],upcoming))
    else:
        clock, expires, after = saved[18], saved[19], (saved[20],saved[21])
    if any(_time(item['revised_at']) > datetime.fromisoformat(clock['known_at'].replace('Z','+00:00')) for item in items):
        raise StaleContext()
    query = body['lookup'].get('query')
    texts=[json.dumps({'field':i['fact']['field'],'value':i['fact']['value'],'qualifier':i['qualifier'],
                      'claim_kind':i['fact']['kind'],'state':i['state']},
                     ensure_ascii=False,separators=(',',':')) for i in items]
    from services.memory.profile_text_search import matching_indices
    matching=matching_indices(connection,query,texts)
    refs = {(x['id'],x['rev']) for x in body['lookup'].get('by_refs',[])}
    filters = body.get('filters') or {}
    hits = []
    with connection.transaction():
        for index,item in enumerate(items):
            fact = item['fact']
            observed = connection.execute('''SELECT min(memory_version) FROM memory_profile_observations
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND profile_version >= %s AND memory_version<=%s''',
              scope[:3]+(item['changed_version'],stamp[0])).fetchone()[0]
            if observed is None:
                raise StaleContext()
            position = (observed,'p:'+item['claim_id'])
            if (observed <= since or position <= after or filters.get('kinds') and fact['kind'] not in filters['kinds']
                    or not event_time_matches({'revised_at':item['revised_at']},filters)):
                continue
            rendered = texts[index]
            if len(rendered) > 16000:
                raise ProfileUnavailable()
            if query is None and (item['claim_id'],item['revision']) not in refs or query is not None and index not in matching:
                continue
            revised = item['revised_at']
            ref = {'authority':'service','id':item['claim_id'],'rev':item['revision']}
            evidence = {'ref':ref,'speaker':scope[2],'origin':'profile_view','at':revised,
                        'recorded_at':revised,'modality':'structured','citation':'value_only'}
            hits.append((position,{'evidence':evidence,'kind':'fact','text':rendered,'area':'profile',
                'record_id':item['claim_id'],'record_rev':item['revision'],'revised_at':revised}))
    if _owner_snapshot(scope)[::2] != (version,digest):
        raise StaleContext()
    with connection.transaction():
        session2,scope2,stamp2,now2,fingerprint2 = _locked(connection,identity,session_id)
        if (scope2 != scope or stamp2 != stamp or fingerprint2 != fingerprint or now2 >= expires
                or body.get('min_version',0) > stamp2[0]):
            raise StaleContext()
        if include_local:
            local = changes_page(connection,identity,session_id,session2,body | {'limit':32},scope,
                {'version':stamp[0],'policy_epoch':stamp[1],'branch_rev':stamp[2]},now2,
                pinned=(datetime.fromisoformat(clock['as_of'].replace('Z','+00:00')),expires,after),
                return_positions=True)
            hits.extend(local)
        hits.sort(key=lambda item:item[0])
        limit = body.get('limit',25)
        next_cursor = None
        if len(hits) > limit:
            next_cursor = new_id('cur')
            connection.execute('''INSERT INTO memory_profile_changes_cursors
              (cursor_id,app_id,tenant_id,user_id,persona_id,principal,credential_digest,session_id,config_revision,
               version,policy_epoch,branch_rev,grant_fingerprint,request_digest,owner_request,owner_snapshot,owner_version,
               dictionary_version,value_hash,clock,expires_at,after_version,after_id)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
              (next_cursor,)+scope+(identity.principal,identity.credential_digest,session_id,identity.config_revision)+
              stamp+(fingerprint,selection,Jsonb({'kind':'owner-v1'}),'owner-v1',version,0,digest,Jsonb(clock),
                     expires,*hits[limit-1][0]))
        return {'stamp':{'version':stamp[0],'policy_epoch':stamp[1],'branch_rev':stamp[2]},
                'hits':[hit for _,hit in hits[:limit]],'next_cursor':next_cursor,
                'coverage':{'observation':'unknown_gaps','facts':'partial','pending':True},'clock':clock}
