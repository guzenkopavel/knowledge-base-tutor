"""Exercise late delivery and checkpoint revocation through the Compose HTTP API."""
from datetime import datetime, timezone
import json
import os
import urllib.error
import urllib.parse
import urllib.request

base = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'

def request(path, body=None, key=None):
    headers = {'Authorization': 'Bearer bootstrap-a'}
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(base + path, headers=headers,
        data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)

def post(path, body, key):
    status, result = request(path, body, key)
    assert status == 200, (status, result)
    return result

opened = post('/sessions', {'client_session':'late-delivery-network', 'select':{'user':'u7',
    'persona':'mira', 'channel':'web', 'audience':'private'}}, 'late-open')
sid = opened['session_id']
write = {'write_ref':opened['write_ref'], 'policy_epoch':opened['stamp']['policy_epoch'],
         'branch_rev':opened['stamp']['branch_rev']}
def append(name, role, speaker, data):
    meta = {'event_id':name, 'source_id':name, 'source_rev':1, 'turn_id':'late-turn',
            'speaker':speaker, 'role':role, 'origin':'conversation',
            'at':datetime.now(timezone.utc).isoformat(), 'modality':'text'}
    return post('/sessions/'+sid+'/events', write | {'event':{'meta':meta, 'data':data}}, name)

generated = append('late-generated', 'persona', 'mira',
                   {'kind':'message', 'stage':'generated', 'text':'hello SECRET'})
ended = append('late-ended', 'agent', 'app', {'kind':'turn_end'})
compact = {'mode':'stored', 'if_version':ended['stamp']['version'], 'max_through_seq':ended['seq'],
           'keep_recent_turns':0, 'budget':{'tokens':8192, 'encoding':'o200k_base'}}
first = post('/sessions/'+sid+'/compact', compact, 'late-first')
delivery = append('late-confirmed', 'agent', 'app', {'kind':'delivery', 'target':generated['source'],
                  'confirmed':'shown', 'prefix_chars':5})
state_path = '/sessions/'+sid+'/state?'
def state(checkpoint):
    return request(state_path + urllib.parse.urlencode({'checkpoint_id':checkpoint}))
status, result = state(first['checkpoint_id'])
assert (status, result.get('code')) == (409, 'stale_context'), (status, result)
compact['if_version'] = delivery['stamp']['version']
second = post('/sessions/'+sid+'/compact', compact, 'late-second')
assert second['summary']['points'][0]['text'] == 'hello', second
status, result = state(second['checkpoint_id'])
assert status == 200 and result['summary'] == second['summary'], (status, result)
post('/sessions/'+sid+'/commands', {'op':'forget', 'area':'relation',
    'if_version':delivery['stamp']['version'], 'target':{'source':delivery['source']}}, 'late-forget')
status, result = state(second['checkpoint_id'])
assert (status, result.get('code')) == (409, 'stale_context'), (status, result)
print('Memory HTTP compact: late delivery, confirmed prefix and revocation: OK')
