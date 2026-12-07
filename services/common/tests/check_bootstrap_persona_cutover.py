"""Verify the two existing application profiles survive a per-app cutover."""
import json
import os
import time
import urllib.error
import urllib.request

base = 'http://127.0.0.1:' + os.environ['AGENT_PROFILE_PORT']
for _ in range(60):
    try:
        with urllib.request.urlopen(base + '/health/ready', timeout=2) as response:
            if response.status == 200:
                break
    except (OSError, urllib.error.HTTPError):
        time.sleep(.5)
else:
    raise RuntimeError('Agent Profile did not become ready')

for app, expected in [('a', 404), ('b', 200)]:
    request = urllib.request.Request(base + '/v1/personas/mira/resolve', method='POST',
        headers={'Authorization': 'Bearer bootstrap-' + app, 'Content-Type': 'application/json'},
        data=json.dumps({'variant_id': 'mine'}).encode())
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            status, body = response.status, json.load(response)
    except urllib.error.HTTPError as error:
        status, body = error.code, json.load(error)
    assert status == expected, (app, status, body)
    if app == 'b':
        assert body['card']['name'] == 'Вера' and body['card']['tone']['length'] == 'compact', body

# Replaying the original publication must preserve its receipt and must not
# create a third revision, whichever adapter currently serves application B.
card = {'name': 'Вера 2', 'age_band': 'adult', 'profession': 'наставница',
        'domains': ['музыка'], 'tone': {'warmth': 'warm', 'length': 'balanced'}, 'editable': ['length']}
headers = {'Authorization': 'Bearer bootstrap-b', 'Content-Type': 'application/json',
           'Idempotency-Key': 'publish'}
payload = json.dumps({'expected_revision': 1, 'card': card}, ensure_ascii=False).encode()
receipts = []
for _ in range(2):
    request = urllib.request.Request(base + '/v1/personas/mira/versions', method='POST',
                                     headers=headers, data=payload)
    with urllib.request.urlopen(request, timeout=10) as response:
        assert response.status == 201
        receipts.append(json.load(response))
assert receipts[0] == receipts[1] and receipts[0]['revision'] == 2, receipts
request = urllib.request.Request(base + '/v1/personas/mira/versions/3',
                                 headers={'Authorization': 'Bearer bootstrap-b'})
try:
    with urllib.request.urlopen(request, timeout=10) as response:
        raise AssertionError(('duplicate revision exists', response.status, response.read()))
except urllib.error.HTTPError as error:
    assert error.code == 404, error.code
print('Compose Agent Profile: per-application cutover preserves isolation and pinned variant: OK')
