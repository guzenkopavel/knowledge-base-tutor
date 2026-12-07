"""Exercise tail filtering through the deployed Memory HTTP endpoint."""
from datetime import datetime, timezone
import json
import os
import urllib.request

base = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'
headers = {'Authorization':'Bearer bootstrap-a', 'Content-Type':'application/json'}

def post(path, body, key=None):
    request = urllib.request.Request(base+path, data=json.dumps(body,ensure_ascii=False).encode(),
        headers=headers | ({'Idempotency-Key':key} if key else {}))
    with urllib.request.urlopen(request, timeout=20) as response:
        assert response.status == 200
        return json.load(response)

opened = post('/sessions', {'client_session':'tail-filter-network', 'select':{'user':'u7','persona':'mira',
    'channel':'web','audience':'private'}}, 'tail-network-open')
path = '/sessions/'+opened['session_id']
write = {'write_ref':opened['write_ref'], 'policy_epoch':opened['stamp']['policy_epoch'],
         'branch_rev':opened['stamp']['branch_rev']}
now = datetime.now(timezone.utc).isoformat()
def append(index, role, speaker, stage, text):
    name = 'tail-network-'+str(index)
    event = {'meta':{'event_id':name,'source_id':name,'source_rev':1,'turn_id':'t1','speaker':speaker,
                     'role':role,'origin':'conversation','at':now,'modality':'text'},
             'data':{'kind':'message','stage':stage,'text':text}}
    post(path+'/events', write | {'event':event}, name)

append(0,'user','u7','final_input','Разрешённый сетевой хвост')
for index in range(1,129):
    append(index,'persona','mira','generated','Не доставлено '+str(index))
known = datetime.now(timezone.utc).isoformat()
for view in ({'mode':'live'}, {'mode':'known','known_at':known}):
    packet = post(path+'/context', {'purpose':'direct_answer','view':view,
        'budget':{'tokens':4096,'encoding':'o200k_base'}})
    assert 'Разрешённый сетевой хвост' in packet['rendered'], packet
    assert 'Не доставлено' not in packet['rendered'], packet
print('Memory HTTP context: authorized tail after undelivered messages in live and known views: OK')
