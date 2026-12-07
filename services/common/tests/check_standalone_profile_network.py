"""AC-11: exercise User Profile while both other HTTP services are stopped."""
from datetime import datetime, timezone
import json
import os
import socket
import urllib.request


for name in ('MEMORY_PORT', 'AGENT_PROFILE_PORT'):
    with socket.socket() as probe:
        probe.settimeout(1)
        assert probe.connect_ex(('127.0.0.1', int(os.environ[name]))) != 0, name + ' is still reachable'

base = 'http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'] + '/v1/users/standalone'


def post(path, body, key=None):
    headers = {'Authorization': 'Bearer bootstrap-c', 'Content-Type': 'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    request = urllib.request.Request(base + path, method='POST', headers=headers,
                                     data=json.dumps(body).encode())
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.status, json.load(response)


status, claim = post('/claims', {'expected_profile_version': 0, 'input': {
    'fact': {'field': 'human.length', 'value': 'compact', 'kind': 'stated_preference'},
    'basis': {'type': 'setting', 'form_id': 'standalone-form'}}}, 'standalone-write')
assert status == 201 and claim['profile_version'] == 1 and claim['state'] == 'active', claim
instant = datetime.now(timezone.utc).isoformat()
status, view = post('/views', {'read_id': 'standalone-view', 'scope': {'tenant': 'studio',
    'user': 'standalone', 'persona': 'mira', 'relation': 'relation-c', 'channel': 'web',
    'audience': 'private', 'scene': None, 'branch': 'main'}, 'as_of': instant, 'known_at': instant,
    'mode': 'live', 'purpose': 'direct_answer'})
assert status == 200 and [(v['field'], v['value']) for v in view['features']] == [('human.length', 'compact')], view
print('Compose User Profile: standalone HTTP write and projection: OK')
