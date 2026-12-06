"""Exercise typed live search and revocation through Compose HTTP."""
from datetime import datetime, timedelta, timezone
import json
import os
import time
import urllib.error
import urllib.request

base = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'

def post(token, path, body, key=None):
    headers = {'Authorization':'Bearer '+token, 'Content-Type':'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    request = urllib.request.Request(base+path, data=json.dumps(body,ensure_ascii=False).encode(), headers=headers)
    with urllib.request.urlopen(request, timeout=20) as response:
        assert response.status == 200
        return json.load(response)

def open_session(token):
    return post(token, '/sessions', {'client_session':'typed-live-network',
        'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}}, 'typed-open')

one, other = open_session('bootstrap-a'), open_session('bootstrap-b')
path = '/sessions/'+one['session_id']
now = datetime.now(timezone.utc).isoformat()
def basis(id_, text):
    return {'inline':{'id':id_, 'rev':1, 'speaker':'u7', 'origin':'form', 'at':now,
                      'modality':'text', 'text':text}}
body = {'op':'remember','area':'relation','write_ref':one['write_ref'],
        'fact':{'field':'typed-plan','kind':'reported_plan','value':'сетевая репетиция','outcome':'planned'},
        'basis':basis('typed-plan','Запланирована сетевая репетиция')}
saved = post('bootstrap-a',path+'/commands',body,'typed-write')
changed = post('bootstrap-a',path+'/commands',body | {'op':'revise','record_id':saved['record_id'],
    'if_version':saved['stamp']['version'],
    'fact':body['fact'] | {'value':'сетевая репетиция отменена','outcome':'cancelled',
                         'review_after':(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()},
    'basis':basis('typed-cancel','Сетевая репетиция отменена')},'typed-revise')
search = {'lookup':{'query':'сетевая репетиция'},'purpose':'direct_answer',
          'filters':{'kinds':['reported_plan']}}
result = post('bootstrap-a',path+'/recall',search)
assert [(hit['record_rev'],hit['text']) for hit in result['hits']] == [(2,'сетевая репетиция отменена')], result
assert result['hits'][0]['time']['status'] == 'cancelled', result
packet = post('bootstrap-a',path+'/context',{'purpose':'direct_answer','query':'сетевая репетиция',
    'budget':{'tokens':4096,'encoding':'o200k_base'}})
assert [(block['record_rev'],block['time']['status']) for block in packet['blocks']
        if block.get('record_id') == saved['record_id']] == [(2,'cancelled')], packet
exact = post('bootstrap-a',path+'/recall',search | {'lookup':{'by_refs':[changed['source']]}})
assert exact['hits'][0]['record_rev'] == 2, exact
assert not post('bootstrap-a',path+'/recall',search | {'filters':{'kinds':['stated_fact']}})['hits']
assert not post('bootstrap-b','/sessions/'+other['session_id']+'/recall',search)['hits']
post('bootstrap-a',path+'/commands',{'op':'forget','area':'relation',
    'if_version':changed['stamp']['version'],'target':{'record_id':saved['record_id']}},'typed-forget')
assert not post('bootstrap-a',path+'/recall',search)['hits']
instant = datetime.now(timezone.utc)
preference = post('bootstrap-a',path+'/commands',{'op':'remember','area':'relation',
    'write_ref':one['write_ref'], 'fact':{'field':'network-style','kind':'stated_preference',
    'value':'сетевой краткий стиль', 'review_after':(instant-timedelta(days=1)).isoformat(),
    'effective_until':(instant-timedelta(seconds=1)).isoformat()},
    'basis':basis('network-expired-style','Сетевой краткий стиль')},'network-expired-style')
history = post('bootstrap-a',path+'/recall',{'lookup':{'query':'сетевой краткий стиль'},
    'purpose':'direct_answer','filters':{'kinds':['stated_preference']},
    'view':{'mode':'changes','since_version':0}})
matches = [hit for hit in history['hits'] if hit.get('record_id') == preference['record_id']]
assert len(matches) == 1 and matches[0]['time']['status'] == 'expired', history
review = post('bootstrap-a',path+'/commands',{'op':'remember','area':'relation',
    'write_ref':one['write_ref'], 'fact':{'field':'address','kind':'stated_preference',
    'value':'formal','review_after':(instant-timedelta(seconds=1)).isoformat()},
    'basis':basis('network-review','Обращайся на вы')},'network-review')
review_request = {'purpose':'direct_answer','turn_id':'network-review-turn',
    'budget':{'tokens':4096,'encoding':'o200k_base'}}
review_packet = post('bootstrap-a',path+'/context',review_request)
review_block = next(block for block in review_packet['blocks'] if block.get('record_id') == review['record_id'])
assert (review_block['time']['status'],review_block['use']) == ('needs_check','apply_silently'), review_packet
assert 'не означает отмену' in review_packet['instructions'], review_packet
post('bootstrap-a',path+'/commands',{'op':'set_mention','area':'relation',
    'if_version':review['stamp']['version'],'record_id':review['record_id'],'initiative':'deny'},'network-review-deny')
initiative = post('bootstrap-a',path+'/context',review_request | {'purpose':'initiative'})
assert not any(block.get('record_id') == review['record_id'] for block in initiative['blocks']), initiative
deadline = datetime.now(timezone.utc) + timedelta(seconds=8)
expiring = post('bootstrap-a',path+'/commands',{'op':'remember','area':'relation',
    'write_ref':one['write_ref'],'fact':{'field':'length','kind':'stated_preference',
    'value':'short','effective_until':deadline.isoformat()},
    'basis':basis('network-expiring','Временное сетевое предпочтение')},'network-expiring')
expiring_request = {'purpose':'direct_answer','turn_id':'network-expiring-turn',
    'budget':{'tokens':4096,'encoding':'o200k_base'}}
before = post('bootstrap-a',path+'/context',expiring_request)
block = next(block for block in before['blocks'] if block.get('record_id') == expiring['record_id'])
assert (block['time']['status'],block['use']) == ('active','apply_silently'), before
assert datetime.fromisoformat(before['expires_at'].replace('Z','+00:00')) <= deadline, before
time.sleep(max(0,(deadline-datetime.now(timezone.utc)).total_seconds()) + 0.15)
try:
    post('bootstrap-a',path+'/context',expiring_request | {'anchor_packet_id':before['packet_id']})
    raise AssertionError('expired packet accepted')
except urllib.error.HTTPError as error:
    assert error.code == 409 and json.load(error)['code'] == 'stale_context'
after = post('bootstrap-a',path+'/context',expiring_request)
assert not any(block.get('record_id') == expiring['record_id'] for block in after['blocks']), after
assert before['stamp']['version'] == after['stamp']['version'], (before,after)
print('Memory HTTP live kind filter: revision, exact source, isolation and forgetting: OK')
print('Memory HTTP temporal expiry: packet invalidated without a write: OK')
