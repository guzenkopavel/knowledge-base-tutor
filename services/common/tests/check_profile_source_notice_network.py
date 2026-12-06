"""Exercise the source invalidation receiver over the Compose network."""
import json
import os
import urllib.request

url = 'http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'] + '/v1/internal/source-changes'
body = json.dumps({'event_id': 'network-source-event', 'user': 'u2', 'source_id': 'dependency-1',
                   'source_revision': 2, 'source_epoch': 4, 'action': 'forgotten'}).encode()
headers = {'Authorization': 'Bearer notice-net-memory', 'Content-Type': 'application/json',
           'Idempotency-Key': 'network-source-event', 'X-Expected-App': 'notice-net',
           'X-Expected-Tenant': 'studio'}
def call():
    with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=10) as response:
        assert response.status == 200
        return json.load(response)

first = call()
assert first == {'event_id': 'network-source-event', 'state': 'applied', 'profile_version': 2}, first
assert call() == first
print('Profile source invalidation: real HTTP, durable receipt: OK')
