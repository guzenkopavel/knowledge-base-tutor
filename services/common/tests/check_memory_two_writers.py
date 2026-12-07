"""Exercise two independently writable application scopes over real HTTP."""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import json
import os
import urllib.error
import urllib.request

BASE = 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'

def request(app, path, body=None, key=None):
    headers = {'Authorization': 'Bearer bootstrap-' + app}
    if key:
        headers['Idempotency-Key'] = key
    if body is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(BASE + path, headers=headers,
        data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)

def ok(app, path, body, key):
    status, data = request(app, path, body, key)
    assert status == 200, (status, data)
    return data

now = datetime.now(timezone.utc).isoformat()
sessions = {}
receipts = {}
for app, value in [('c', 'скрипка'), ('d', 'флейта')]:
    session = ok(app, '/sessions', {'client_session': 'same-session',
        'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}, 'same-open')
    sessions[app] = session
    path = '/sessions/' + session['session_id'] + '/commands'
    command = {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
        'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': value},
        'basis': {'inline': {'id': 'same-form', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
            'at': now, 'modality': 'text', 'text': 'Я играю на ' + value}}}
    receipt = ok(app, path, command, 'same-intention')
    assert ok(app, path, command, 'same-intention') == receipt
    receipts[app] = receipt

for app, value in [('c', 'скрипка'), ('d', 'флейта')]:
    status, page = request(app, '/sessions/' + sessions[app]['session_id'] + '/records?min_version=' +
        str(receipts[app]['stamp']['version']))
    assert status == 200 and [x['fact']['value'] for x in page['items']] == [value], (status, page)
    other = 'd' if app == 'c' else 'c'
    status, _ = request(app, '/sessions/' + sessions[other]['session_id'] + '/records')
    assert status in (403, 404), status

for app, value in [('c', 'виолончель'), ('d', 'кларнет')]:
    session, previous = sessions[app], receipts[app]
    path = '/sessions/' + session['session_id'] + '/commands'
    revision = {'op': 'revise', 'area': 'relation', 'if_version': previous['stamp']['version'],
        'record_id': previous['record_id'], 'write_ref': session['write_ref'],
        'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': value},
        'basis': {'inline': {'id': 'same-correction', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
            'at': now, 'modality': 'text', 'text': 'Исправление: ' + value}}}
    changed = ok(app, path, revision, 'same-revision')
    receipts[app] = changed
    assert ok(app, path, revision, 'same-revision') == changed
    status, page = request(app, '/sessions/' + session['session_id'] + '/records?min_version=' +
        str(changed['stamp']['version']))
    assert status == 200 and [x['fact']['value'] for x in page['items']] == [value], (status, page)

# Two concurrent CAS updates are submitted through the network to each app.
for app in ('c', 'd'):
    session, previous = sessions[app], receipts[app]
    path = '/sessions/' + session['session_id'] + '/commands'
    def race(n):
        body = {'op': 'revise', 'area': 'relation', 'if_version': previous['stamp']['version'],
            'record_id': previous['record_id'], 'write_ref': session['write_ref'],
            'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'вариант-' + str(n)},
            'basis': {'inline': {'id': 'racing-form-' + str(n), 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                'at': now, 'modality': 'text', 'text': 'Исправление ' + str(n)}}}
        return request(app, path, body, 'race-' + str(n))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(race, (1, 2)))
    assert sorted(status for status, _ in results) == [200, 409], results
    receipts[app] = next(result for status, result in results if status == 200)

# Source and record revocation have separate targets; neither may affect the other app.
for app, target in [('c', {'source': receipts['c']['source']}),
                    ('d', {'record_id': receipts['d']['record_id']})]:
    sid, receipt = sessions[app]['session_id'], receipts[app]
    forgotten = ok(app, '/sessions/' + sid + '/commands', {'op': 'forget', 'area': 'relation',
        'if_version': receipt['stamp']['version'], 'target': target}, 'same-forget')
    status, page = request(app, '/sessions/' + sid + '/records?min_version=' + str(forgotten['stamp']['version']))
    assert status == 200 and not page['items'], (status, page)
    if app == 'c':
        status, other = request('d', '/sessions/' + sessions['d']['session_id'] + '/records')
        assert status == 200 and len(other['items']) == 1, (status, other)

session = sessions['c']
sid = session['session_id']
pending_body = {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
    'fact': {'field': 'length', 'kind': 'stated_preference', 'value': 'short', 'when': {'precision': 'after_event'}},
    'basis': {'inline': {'id': 'unknown-event-form', 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': now,
                          'modality': 'text', 'text': 'После события отвечай кратко'}}}
pending = ok('c', '/sessions/' + sid + '/commands', pending_body, 'pending-event')
status, records = request('c', '/sessions/' + sid + '/records')
assert status == 200 and records['items'][0]['fact']['when'] == {'precision': 'after_event'}, (status, records)
packet = {'purpose': 'direct_answer', 'budget': {'tokens': 1024, 'encoding': 'o200k_base'}}
assert request('c', '/sessions/' + sid + '/context', packet)[0] == 503
fixed = {'op': 'revise', 'area': 'relation', 'record_id': pending['record_id'],
    'if_version': pending['stamp']['version'], 'write_ref': session['write_ref'],
    'fact': {'field': 'length', 'kind': 'stated_preference', 'value': 'short'},
    'basis': {'inline': {'id': 'known-event-form', 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': now,
                          'modality': 'text', 'text': 'Теперь отвечай кратко'}}}
ok('c', '/sessions/' + sid + '/commands', fixed, 'resolve-event')
status, current = request('c', '/sessions/' + sid + '/context', packet)
assert status == 200 and any(block['use'] == 'apply_silently' for block in current['blocks']), (status, current)
print('Memory HTTP: two writable applications, independent corrections, CAS and revocation: OK')
