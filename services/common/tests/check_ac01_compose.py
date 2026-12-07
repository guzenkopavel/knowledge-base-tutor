"""AC-01 through the deployed Memory HTTP API, with a disposable compactor."""
from datetime import datetime, timezone
import hashlib
import os
import time
import psycopg
import requests
from services.common.register import register
from services.memory.register_contact import register_contact

app='ac01-compose'; token='ac01-compose-token'
with_embedding=os.environ.get('AC01_REQUIRE_EMBEDDING')=='1'
config={'memory_mode':'standard','allowed_memory_policies':['standard','read-previous']}
if with_embedding:
    config['embeddings']={'enabled':True,'model_revision':'minilm','dimensions':384}
with psycopg.connect('') as db:
    register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
        'config':config,
        'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'backend','tenants':['studio'],
        'permissions':['session.open','session.read','session.compact','transient.compact','product.policy','event.write',
                       'memory.write_explicit','memory.search']}})
    register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p','relation':'r',
        'channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
base='http://127.0.0.1:8000/v1'; h={'Authorization':'Bearer '+token}
def post(path,body,key):
    response=requests.post(base+path,headers=h | {'Idempotency-Key':key},json=body,timeout=20)
    assert response.status_code==200,(path,response.status_code,response.text)
    return response.json()
select={'user':'u','persona':'p','channel':'web','audience':'private'}
opened=post('/sessions',{'client_session':'active','select':select},'open')
assert opened['access']['write'] and opened['write_ref'],opened
sid=opened['session_id']; now=datetime.now(timezone.utc).isoformat()
old=post('/sessions/'+sid+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
    'fact':{'field':'ac01_old','kind':'stated_fact','value':'старое разрешённое значение'},
    'basis':{'inline':{'id':'old','rev':1,'speaker':'u','origin':'form','at':now,'modality':'text',
                       'text':'старое разрешённое значение'}}},'old')
if with_embedding:
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        with psycopg.connect('') as db:
            indexed=db.execute('''SELECT count(*) FROM memory_source_embeddings e JOIN memory_engine_jobs j ON j.job_id=e.job_id
                WHERE j.app_id=%s AND j.source_id=%s''',(app,old['source']['id'])).fetchone()[0]
        if indexed:
            break
        time.sleep(1)
    else:
        raise AssertionError('active embedding worker did not index the allowed source')
paused=post('/sessions/'+sid+'/commands',{'op':'set_policy','policy_ref':'read-previous',
    'if_version':old['stamp']['version']},'pause')
assert paused['access']['read'] and not paused['access']['write'],paused
paused_open=post('/sessions',{'client_session':'paused','select':select},'paused-open')
assert paused_open['access']['read'] and not paused_open['access']['write'] and not paused_open.get('write_ref'),paused_open
recall=post('/sessions/'+sid+'/recall',{'purpose':'direct_answer','lookup':{'by_refs':[old['source']]}},'read-old')
assert any('старое разрешённое значение' in hit['text'] for hit in recall['hits']),recall
at=datetime.now(timezone.utc).isoformat()
def row(seq,kind,data):
    return {'seq':seq,'event':{'meta':{'event_id':'transient-'+str(seq),'turn_id':'t',
        'source_id':'transient-'+str(seq),'source_rev':1,'speaker':'u','role':'user','origin':'conversation',
        'at':at,'modality':'text'},'data':{'kind':kind} | data}}
rows=[row(1,'message',{'stage':'final_input','text':'Слова только во время паузы'}),row(2,'turn_end',{})]
def counts(db):
    return [db.execute('SELECT count(*) FROM memory_event_sources WHERE app_id=%s',(app,)).fetchone()[0],
            db.execute('SELECT count(*) FROM memory_checkpoints WHERE session_id=%s',(sid,)).fetchone()[0],
            db.execute('SELECT count(*) FROM memory_outbox WHERE app_id=%s',(app,)).fetchone()[0]]
with psycopg.connect('') as db:
    before=counts(db)
compact=post('/sessions/'+sid+'/compact',{'mode':'transient','max_through_seq':2,'keep_recent_turns':0,
    'budget':{'tokens':8192,'encoding':'o200k_base'},'rows':rows},'compact')
assert compact['mode']=='transient' and compact['checkpoint_id'] is None and compact['summary']['points'],compact
with psycopg.connect('') as db:
    after=counts(db)
assert before==after,(before,after)
event={'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],
    'branch_rev':opened['stamp']['branch_rev'],'event':rows[0]['event']}
rejected=requests.post(base+'/sessions/'+sid+'/events',headers=h | {'Idempotency-Key':'during'},json=event,timeout=10)
assert rejected.json()['code']=='memory_disabled',(rejected.status_code,rejected.text)
resumed=post('/sessions/'+sid+'/commands',{'op':'set_policy','policy_ref':'standard',
    'if_version':paused['stamp']['version']},'resume')
assert resumed['access']['write'] and resumed['write_ref']!=opened['write_ref'],resumed
late=event | {'write_ref':resumed['write_ref'],'policy_epoch':resumed['stamp']['policy_epoch']}
rejected=requests.post(base+'/sessions/'+sid+'/events',headers=h | {'Idempotency-Key':'late'},json=late,timeout=10)
assert rejected.json()['code']=='stale_context',(rejected.status_code,rejected.text)
lookup=post('/sessions/'+sid+'/recall',{'purpose':'direct_answer',
    'lookup':{'query':'Слова только во время паузы'}},'lookup-gap')
assert not any('Слова только во время паузы' in hit['text'] for hit in lookup['hits']),lookup
with psycopg.connect('') as db:
    assert db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id=%s AND source_id='transient-1'",(app,)).fetchone()[0]==0
    if not with_embedding:
        assert db.execute("SELECT count(*) FROM memory_engine_jobs WHERE app_id=%s",(app,)).fetchone()[0]==0
    else:
        assert db.execute('''SELECT count(*) FROM memory_engine_jobs j JOIN memory_event_sources s
            ON s.service_id=j.source_id WHERE j.app_id=%s AND s.source_id='transient-1' ''',(app,)).fetchone()[0]==0
        assert db.execute('''SELECT count(*) FROM memory_source_embeddings e JOIN memory_engine_jobs j ON j.job_id=e.job_id
            JOIN memory_event_sources s ON s.service_id=j.source_id
            WHERE j.app_id=%s AND s.source_id='transient-1' ''',(app,)).fetchone()[0]==0
print('Compose AC-01: pause, transient compact, resume and rejected late event: OK')
if with_embedding:
    print('Compose AC-01: embedding worker indexed allowed source; paused source was not indexed: OK')
