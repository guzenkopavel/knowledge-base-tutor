import json
import os
import sys
import urllib.error
import urllib.request

url = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1/sessions'
body = {'client_session': 'shared-chat', 'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}


def post(token, data=body):
    request = urllib.request.Request(url, data=json.dumps(data).encode(), method='POST',
        headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': 'shared-key', 'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


if sys.argv[1] == 'before':
    status_a, a = post('bootstrap-a')
    status_b, b = post('bootstrap-b')
    assert status_a == status_b == 200, (status_a, a, status_b, b)
    assert a['session_id'] != b['session_id']
    assert a['scope']['relation'] == 'relation-a' and b['scope']['relation'] == 'relation-b'
    assert a['access'] == {'read': True, 'write': True} and a['write_ref']
    assert b['access'] == {'read': True, 'write': False} and b['write_ref'] is None
    assert post('bootstrap-a')[1]['session_id'] == a['session_id']
    with open(sys.argv[2], 'w') as file:
        json.dump({'a': a['session_id'], 'b': b['session_id']}, file)
else:
    with open(sys.argv[2]) as file:
        saved = json.load(file)
    assert post('bootstrap-a')[0] == 401
    status, result = post('bootstrap-a-rotated')
    assert status == 200 and result['session_id'] == saved['a'], (status, result)
    assert post('bootstrap-b')[1]['session_id'] == saved['b']
print('Memory HTTP sessions: ' + sys.argv[1] + ': OK')
