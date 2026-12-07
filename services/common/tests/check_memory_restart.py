"""Verify a committed HTTP command is replayable after a process restart."""
from datetime import datetime, timezone
import http.client
import json
import os
from pathlib import Path
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

base = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'
state_file = Path(sys.argv[2])


def request(path, body=None, key=None):
    headers = {'Authorization': 'Bearer bootstrap-a'}
    if key: headers['Idempotency-Key'] = key
    if body is not None: headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(base + path, headers=headers,
        data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


if sys.argv[1] == 'before':
    code, session = request('/sessions', {'client_session': 'restart-test',
        'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}, 'restart-open')
    assert code == 200, (code, session)
    command = {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
        'fact': {'field': 'restart_fact', 'kind': 'stated_fact', 'value': 'после перезапуска'},
        'basis': {'inline': {'id': 'restart-form', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                             'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text',
                             'text': 'Факт для проверки перезапуска'}}}
    path = '/sessions/' + session['session_id'] + '/commands'
    code, receipt = request(path, command, 'restart-intention')
    assert code == 200, (code, receipt)
    state_file.write_text(json.dumps({'session': session['session_id'], 'command': command, 'receipt': receipt}))
elif sys.argv[1] == 'after':
    for _ in range(50):
        try:
            with urllib.request.urlopen(base[:-3] + '/health/ready', timeout=2) as ready:
                if ready.status == 200: break
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            time.sleep(.2)
    else:
        raise RuntimeError('Memory did not become ready after restart')
    saved = json.loads(state_file.read_text())
    sid = saved['session']
    code, receipt = request('/sessions/' + sid + '/commands', saved['command'], 'restart-intention')
    assert code == 200 and receipt == saved['receipt'], (code, receipt)
    altered = saved['command'] | {'fact': saved['command']['fact'] | {'value': 'изменено'}}
    code, result = request('/sessions/' + sid + '/commands', altered, 'restart-intention')
    assert code == 409 and result['code'] == 'idempotency_conflict', (code, result)
    params = {'min_version': receipt['stamp']['version']}
    found = 0
    while True:
        code, result = request('/sessions/' + sid + '/records?' + urllib.parse.urlencode(params))
        assert code == 200, code
        found += sum(row['fact']['value'] == 'после перезапуска' for row in result['items'])
        if not result['next_cursor']:
            break
        params['cursor'] = result['next_cursor']
    assert found == 1, found
    print('Memory HTTP restart: committed receipt replay and current record: OK')
else:
    raise ValueError('unknown phase')
