"""Unbound temporal assertions remain searchable and scoped over deployed HTTP."""
from datetime import datetime, timedelta, timezone
import hashlib
import psycopg
import requests
from services.common.register import register
from services.memory.register_contact import register_contact

root = 'http://127.0.0.1:8000/v1'
now = datetime.now(timezone.utc)
records = {}
for app, value in (('unbound-a', 'travel'), ('unbound-b', 'concert')):
    with psycopg.connect('') as db:
        register(db, {'app_id':app, 'config_revision':1, 'config':{'memory_mode':'standard'},
            'tenants':['studio'], 'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
            'principal':'backend', 'permissions':['session.open','memory.write_explicit','memory.search','owner.manage'],
            'tenants':['studio']}})
        register_contact(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u',
            'persona':'p','relation':'r','channel':'web','audience':'private',
            'speakers':[{'role':'user','id':'u'}]})
    def post(path, body, key):
        response = requests.post(root+path, json=body, headers={
            'Authorization':'Bearer '+app, 'Idempotency-Key':key}, timeout=20)
        assert response.status_code == 200, (path, response.status_code, response.text)
        return response.json()
    opened=post('/sessions', {'client_session':'chat','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}}, 'open')
    path='/sessions/'+opened['session_id']
    saved=post(path+'/commands', {'op':'remember','area':'relation','write_ref':opened['write_ref'],
        'fact':{'field':'plan','value':value,'kind':'reported_plan','when':{'precision':'after_event'}},
        'basis':{'inline':{'id':'shared-source','rev':1,'speaker':'u','origin':'form',
                           'at':now.isoformat(),'modality':'text','text':value+' after event'}}}, 'remember')
    with psycopg.connect('') as db:
        known=db.execute('SELECT clock_timestamp()').fetchone()[0]
    query={'lookup':{'query':value},'purpose':'direct_answer','filters':{'kinds':['reported_plan']}}
    live=post(path+'/recall', query, 'live')
    expected=[(saved['record_id'],'unresolved')]
    assert [(h['record_id'],h['time']['status']) for h in live['hits']] == expected, live
    historical=query | {'view':{'mode':'known','known_at':known.isoformat()}}
    read=post(path+'/recall', historical, 'historical')
    assert [(h['record_id'],h['time']['status']) for h in read['hits']] == expected, read
    for view in ({'mode':'at','valid_at':now.isoformat()},
                 {'mode':'between','from':(now-timedelta(days=1)).isoformat(),
                  'before':(now+timedelta(days=1)).isoformat()}):
        assert post(path+'/recall',query | {'view':view}, 'timed')['hits'] == []
    records[app]=(path,saved,query,historical)

# A's revocation must not affect B, even though local identities and keys match.
app='unbound-a'
path,saved,query,historical=records[app]
post(path+'/commands', {'op':'forget','area':'relation','if_version':saved['stamp']['version'],
     'target':{'record_id':saved['record_id']}}, 'forget')
assert post(path+'/recall',query,'after')['hits'] == []
assert post(path+'/recall',historical,'after-history')['hits'] == []
app='unbound-b'
path,saved,query,historical=records[app]
assert [(h['record_id'],h['time']['status']) for h in post(path+'/recall',query,'after')['hits']] == [(saved['record_id'],'unresolved')]
assert [(h['record_id'],h['time']['status']) for h in post(path+'/recall',historical,'after-history')['hits']] == [(saved['record_id'],'unresolved')]
print('Unbound time: live and historical HTTP search, temporal exclusion and app-isolated forget: OK')
