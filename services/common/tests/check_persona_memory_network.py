"""One user, two persona relationships, and two channels of one relationship."""
from datetime import datetime, timedelta, timezone
import json
import os
import urllib.request

base = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'

def post(path, body, key=None):
    headers = {'Authorization': 'Bearer bootstrap-a', 'Content-Type': 'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    request = urllib.request.Request(base + path, headers=headers,
        data=json.dumps(body, ensure_ascii=False).encode())
    with urllib.request.urlopen(request, timeout=20) as response:
        assert response.status == 200
        return json.load(response)

def open_persona(persona, channel='web'):
    return post('/sessions', {'client_session': 'persona-network-' + persona + '-' + channel,
        'select': {'user': 'u7', 'persona': persona, 'channel': channel, 'audience': 'private'}},
        'persona-open-' + persona + '-' + channel)

mira, literary = open_persona('mira'), open_persona('literary')
telegram = open_persona('mira', 'telegram')
assert mira['session_id'] != literary['session_id']
assert telegram['session_id'] != mira['session_id']
path_a, path_b = '/sessions/' + mira['session_id'], '/sessions/' + literary['session_id']
now = datetime.now(timezone.utc)
when = now - timedelta(seconds=2)
event = {'meta': {'event_id': 'persona-mira-input', 'source_id': 'persona-mira-input',
    'source_rev': 1, 'turn_id': 'persona-mira-turn', 'role': 'user', 'speaker': 'u7',
    'origin': 'conversation', 'at': when.isoformat(), 'modality': 'text'},
    'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Секретная орбита Миры'}}
source = post(path_a + '/events', {'write_ref': mira['write_ref'],
    'policy_epoch': mira['stamp']['policy_epoch'], 'branch_rev': mira['stamp']['branch_rev'],
    'event': event}, 'persona-mira-input')
fact = post(path_a + '/commands', {'op': 'remember', 'area': 'relation', 'write_ref': mira['write_ref'],
    'fact': {'field': 'persona-orbit', 'kind': 'stated_fact', 'value': 'секретная орбита Миры'},
    'basis': {'refs': [source['source']]}}, 'persona-mira-fact')
telegram_path = '/sessions/' + telegram['session_id']
shared = post(telegram_path + '/recall', {'lookup': {'query': 'секретная орбита'},
    'purpose': 'direct_answer', 'filters': {'kinds': ['stated_fact']}})
assert [(hit['record_id'],hit['text']) for hit in shared['hits']] == [
    (fact['record_id'],'секретная орбита Миры')], shared
request = urllib.request.Request(base + telegram_path + '/state',
    headers={'Authorization':'Bearer bootstrap-a'})
with urllib.request.urlopen(request, timeout=20) as response:
    telegram_state = json.load(response)
assert not telegram_state['tail'], telegram_state
request = urllib.request.Request(base + path_a + '/state', headers={'Authorization':'Bearer bootstrap-a'})
with urllib.request.urlopen(request, timeout=20) as response:
    web_state = json.load(response)
assert any(row['event']['data'].get('text') == 'Секретная орбита Миры'
           for row in web_state['tail']), web_state
cutoff = datetime.now(timezone.utc).isoformat()

for view in ({'mode': 'live'}, {'mode': 'known', 'known_at': cutoff},
             {'mode': 'at', 'valid_at': now.isoformat(), 'known_at': cutoff},
             {'mode': 'between', 'from': (now-timedelta(days=1)).isoformat(),
              'before': (now+timedelta(days=1)).isoformat(), 'known_at': cutoff},
             {'mode': 'changes', 'since_version': 0}):
    search = post(path_b + '/recall', {'lookup': {'query': 'секретная орбита'},
        'purpose': 'direct_answer', 'view': view})
    assert not search['hits'], (view, search)
    exact = post(path_b + '/recall', {'lookup': {'by_refs': [source['source']]},
        'purpose': 'direct_answer', 'view': view})
    assert not exact['hits'], (view, exact)

packet = post(path_b + '/context', {'purpose': 'direct_answer', 'turn_id': 'literary-turn',
    'query': 'секретная орбита', 'budget': {'tokens': 4096, 'encoding': 'o200k_base'}})
assert 'орбита' not in packet['rendered'] and packet['clock']['previous_contact_at'] is None, packet
own = post(path_b + '/commands', {'op': 'remember', 'area': 'relation', 'write_ref': literary['write_ref'],
    'fact': {'field': 'persona-orbit', 'kind': 'stated_fact', 'value': 'литературная орбита'},
    'basis': {'inline': {'id': 'literary-orbit', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
        'at': now.isoformat(), 'modality': 'text', 'text': 'Литературная орбита'}}}, 'persona-literary-fact')
post(path_a + '/commands', {'op': 'forget', 'area': 'relation',
    'if_version': own['stamp']['version'], 'target': {'record_id': fact['record_id']}}, 'persona-mira-forget')
assert not post(telegram_path + '/recall', {'lookup': {'query': 'секретная орбита'},
    'purpose': 'direct_answer'})['hits']
assert not post(telegram_path + '/recall', {'lookup': {'by_refs': [source['source']]},
    'purpose': 'direct_answer'})['hits']
remaining = post(path_b + '/recall', {'lookup': {'query': 'литературная орбита'}, 'purpose': 'direct_answer',
    'filters': {'kinds': ['stated_fact']}})
assert [(hit['record_id'],hit['text']) for hit in remaining['hits']] == [
    (own['record_id'],'литературная орбита')], remaining
assert not post(path_a + '/recall', {'lookup': {'query': 'литературная орбита'},
    'purpose': 'direct_answer'})['hits']
print('Memory HTTP: separate channel windows, shared relation and persona isolation: OK')
