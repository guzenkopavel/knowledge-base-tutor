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
print('Compose Agent Profile: per-application cutover preserves isolation and pinned variant: OK')
