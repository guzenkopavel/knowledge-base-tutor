"""The previous contact must precede the beginning of the requested turn."""
from datetime import datetime, timedelta, timezone
import json
import os
import urllib.request

base = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'
def post(path, body, key=None):
    headers = {'Authorization':'Bearer bootstrap-a','Content-Type':'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    request = urllib.request.Request(base+path,headers=headers,data=json.dumps(body).encode())
    with urllib.request.urlopen(request,timeout=15) as response:
        assert response.status == 200
        return json.load(response)

opened = post('/sessions',{'client_session':'contact-boundary-network', 'select':{'user':'u7',
    'persona':'mira','channel':'web','audience':'private'}},'contact-boundary-open')
path = '/sessions/'+opened['session_id']
write = {'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],
         'branch_rev':opened['stamp']['branch_rev']}
now = datetime.now(timezone.utc)
times = [now-timedelta(seconds=i) for i in (3,2,1)]
events = {}
for name,at in zip(('previous','current','later'),times):
    event = {'meta':{'event_id':'contact-'+name,'source_id':'contact-'+name,'source_rev':1,
        'turn_id':'turn-'+name,'role':'user','speaker':'u7','origin':'conversation',
        'at':at.isoformat(),'modality':'text'},'data':{'kind':'message','stage':'final_input','text':name}}
    events[name] = post(path+'/events',write | {'event':event},'contact-'+name)
for view in ({'mode':'live'},{'mode':'known','known_at':datetime.now(timezone.utc).isoformat()}):
    packet = post(path+'/context',{'purpose':'direct_answer','turn_id':'turn-current','view':view,
        'budget':{'tokens':4096,'encoding':'o200k_base'}})
    found = datetime.fromisoformat(packet['clock']['previous_contact_at'])
    assert times[0] <= found < times[1], packet
saved = post(path+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
    'fact':{'field':'network-current','kind':'stated_fact','value':'current'},
    'basis':{'refs':[events['current']['source']]}},'contact-remember-current')
post(path+'/commands',{'op':'set_mention','area':'relation','if_version':saved['stamp']['version'],
    'record_id':saved['record_id'],'initiative':'deny'},'contact-deny-current')
restricted = post(path+'/recall',{'lookup':{'query':'previous'},'purpose':'initiative',
    'turn_id':'turn-current'})
assert restricted['clock']['previous_contact_at'] is None, restricted
print('Memory HTTP: previous contact precedes current turn in live and known views: OK')
