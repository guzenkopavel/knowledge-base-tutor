"""AC-11 network checks; called only while other service containers are stopped."""
from datetime import datetime, timezone
import json
import os
import socket
import sys
import urllib.request


def call(port, token, path, body, key=None):
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    request = urllib.request.Request('http://127.0.0.1:' + os.environ[port] + '/v1' + path,
        data=json.dumps(body, ensure_ascii=False).encode(), headers=headers, method='POST')
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status, json.load(response)


other_ports = {'memory': ('USER_PROFILE_PORT', 'AGENT_PROFILE_PORT'),
               'agent': ('USER_PROFILE_PORT', 'MEMORY_PORT')}[sys.argv[1]]
for name in other_ports:
    with socket.socket() as probe:
        probe.settimeout(1)
        assert probe.connect_ex(('127.0.0.1', int(os.environ[name]))) != 0, name + ' is still reachable'

if sys.argv[1] == 'memory':
    port, token = 'MEMORY_PORT', 'bootstrap-c'
    status, session = call(port, token, '/sessions', {'client_session': 'standalone-memory',
        'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}, 'standalone-open')
    assert status == 200 and session['access']['write'], session
    path = '/sessions/' + session['session_id']
    now = datetime.now(timezone.utc).isoformat()
    event = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
        'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'standalone-event',
        'turn_id': 'standalone-turn', 'source_id': 'standalone-source', 'source_rev': 1,
        'speaker': 'u7', 'role': 'user', 'origin': 'conversation', 'at': now, 'modality': 'text'},
        'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Автономный тест: играю на флейте'}}}
    status, saved = call(port, token, path + '/events', event, 'standalone-event')
    assert status == 200, saved
    status, recall = call(port, token, path + '/recall', {'lookup': {'by_refs': [saved['source']]},
        'purpose': 'direct_answer'})
    assert status == 200 and any('флейте' in hit['text'] for hit in recall['hits']), recall
    status, record = call(port, token, path + '/commands', {'op': 'remember', 'area': 'relation',
        'write_ref': session['write_ref'], 'fact': {'field': 'instrument', 'kind': 'stated_fact',
        'value': 'флейте'}, 'basis': {'refs': [saved['source']]}}, 'standalone-fact')
    assert status == 200, record
    status, packet = call(port, token, path + '/context', {'turn_id': 'standalone-next',
        'purpose': 'direct_answer', 'budget': {'tokens': 1024, 'encoding': 'o200k_base'}})
    assert status == 200 and 'флейте' in packet['rendered'], packet
    assert all(block['area'] != 'profile' for block in packet['blocks']), packet
    status, typed = call(port, token, path + '/turn-inputs',
        {'turn_id': 'standalone-next', 'packet_id': packet['packet_id']})
    assert status == 200 and any('флейте' in str(item.get('value', '')) for item in typed['inputs']), typed
    print('Compose Memory: standalone HTTP write, recall and typed packet: OK')
elif sys.argv[1] == 'agent':
    status, result = call('AGENT_PROFILE_PORT', 'bootstrap-b', '/personas/mira/resolve', {'variant_id': 'mine'})
    assert status == 200 and result['card']['name'] == 'Вера' and result['card']['tone']['length'] == 'compact', result
    print('Compose Agent Profile: standalone pinned variant: OK')
else:
    raise ValueError('unknown service')
