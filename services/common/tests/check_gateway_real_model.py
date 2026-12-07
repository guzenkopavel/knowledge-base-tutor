"""Synthetic correction test through the public gateway and a real model."""
from datetime import datetime, timezone
import hashlib
import json
import psycopg
import requests
from services.common.register import register
from services.memory.register_contact import register_contact

app='gateway-model-probe'
base='http://127.0.0.1:8000/v1'
headers={'Authorization':'Bearer '+app}
with psycopg.connect('') as db:
    register(db, {'app_id':app,'config_revision':1,'config':{'memory_mode':'standard'},'tenants':['studio'],
        'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
            'permissions':['session.open','event.write','memory.write_explicit','memory.context','model.proxy','owner.manage'], 'tenants':['studio']}})
    register_contact(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
        'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})

def post(path,body,key):
    response=requests.post(base+path,json=body,headers=headers | {'Idempotency-Key':key},timeout=100)
    if not response.ok:
        raise RuntimeError(f'{path}: HTTP {response.status_code}; code {response.json().get("code", "unknown")}')
    return response.json()

opened=post('/sessions',{'client_session':'chat','select':{'user':'u','persona':'p',
    'channel':'web','audience':'private'}},'open')
path='/sessions/'+opened['session_id']
now=datetime.now(timezone.utc).isoformat()
def basis(source,text):
    return {'inline':{'id':source,'rev':1,'speaker':'u','origin':'form','at':now,'modality':'text','text':text}}
independent=post(path+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
    'fact':{'field':'city','kind':'stated_fact','value':'Омск'},
    'basis':basis('independent-city','Мой город — Омск')},'independent-city')
saved=post(path+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
    'fact':{'field':'instrument','kind':'stated_fact','value':'виолончель'},
    'basis':basis('first','Мой музыкальный instrument — виолончель')},'first')
corrected=post(path+'/commands',{'op':'revise','area':'relation','write_ref':opened['write_ref'],
    'if_version':saved['stamp']['version'],'record_id':saved['record_id'],
    'fact':{'field':'instrument','kind':'stated_fact','value':'альт'},
    'basis':basis('correction','Поправка: мой музыкальный instrument — альт')},'correction')
assert corrected['record_rev']==2
packet=post(path+'/context',{'purpose':'direct_answer','query':'Какой мой instrument? Ответь одним словом.',
    'budget':{'tokens':1024,'encoding':'o200k_base'}},'context')
assert 'альт' in packet['rendered'] and 'виолончел' not in packet['rendered'].lower(), packet['rendered']
response=requests.post(base+'/gateway/chat/completions',timeout=100,
    headers=headers | {'Idempotency-Key':'model-after-correction','X-Memory-Session':opened['session_id']},
    json={'model':'chat','messages':[{'role':'system','content':'Назови оба известных значения: музыкальный инструмент и город.'},
                                     {'role':'user','content':'instrument OR город'}],
          'memory':{'capture':'off','inject':'gateway','policy_epoch':opened['stamp']['policy_epoch'],
                    'branch_rev':opened['stamp']['branch_rev'],'purpose':'direct_answer',
                    'budget':{'tokens':1024,'encoding':'o200k_base'}}})
if response.status_code!=200:
    raise RuntimeError(f'gateway: HTTP {response.status_code}')
body=response.json()
answer=body['choices'][0]['message']['content'].lower()
assert 'альт' in answer and 'омск' in answer and 'виолончел' not in answer, ('unexpected synthetic model answer', answer)
assert independent['record_id'] != corrected['record_id']
print('Real model through Memory gateway: corrected fact used in first answer: OK')
print('Real model through Memory gateway: independent fact preserved in first answer: OK')

# The client supplies the already-built packet as data and opts into capture
# only for its new message. The gateway must validate the old packet, record
# that message atomically, and avoid injecting a second copy of the memory.
meta={'event_id':'capture-event','turn_id':'capture-turn','source_id':'capture-source','source_rev':1,
      'role':'user','speaker':'u','origin':'conversation','at':now,'modality':'text'}
question='Какой мой instrument? Ответь одним словом.'
combined=requests.post(base+'/gateway/chat/completions',timeout=100,
    headers=headers | {'Idempotency-Key':'client-packet-capture','X-Memory-Session':opened['session_id']},
    json={'model':'chat','messages':[{'role':'user','content':'Сведения для ответа:\n'+packet['rendered']},
                                     {'role':'user','content':question}],
          'memory':{'capture':'selected','inject':'off','policy_epoch':opened['stamp']['policy_epoch'],
                    'branch_rev':opened['stamp']['branch_rev'],'write_ref':opened['write_ref'],
                    'client_packet_id':packet['packet_id'],
                    'inputs':[{'index':1,'selected':True,'meta':meta}]}})
if combined.status_code!=200:
    raise RuntimeError(f'client packet and capture: HTTP {combined.status_code}')
answer=combined.json()['choices'][0]['message']['content'].lower()
assert 'альт' in answer and 'виолончел' not in answer, ('unexpected synthetic model answer',answer)
with psycopg.connect('') as db:
    events=db.execute('''SELECT r.event->'data'->>'text' FROM memory_event_sources s
      JOIN memory_event_revisions r ON (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,
        r.branch,r.source_id,r.source_rev)=(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,
        s.scene_key,s.branch,s.source_id,s.current_rev)
      WHERE s.app_id=%s AND s.source_id='capture-source' ''',(app,)).fetchall()
    assert events==[(question,)],events
    assert db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id=%s AND source_kind='event'",
                      (app,)).fetchone()[0]==1
# The capture advanced the authoritative version. Reusing the original
# client packet must fail before this second selected event can be recorded.
stale_body=json.loads(combined.request.body)
stale_body['memory']['inputs'][0]['meta'].update(event_id='stale-event',source_id='stale-source')
stale=requests.post(base+'/gateway/chat/completions',timeout=100,
    headers=headers | {'Idempotency-Key':'old-client-packet','X-Memory-Session':opened['session_id']},json=stale_body)
assert stale.status_code==409 and stale.json()['code']=='stale_context', (stale.status_code,stale.text)
with psycopg.connect('') as db:
    assert db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id=%s AND source_id='stale-source'",
                      (app,)).fetchone()[0]==0
print('Real model through Memory gateway: client packet and selected capture after correction: OK')
