"""Public Memory HTTP against real User Profile initiative grant changes."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

import psycopg
import requests
from services.common.register import register

app = 'occurrence-profile-net'
phase = sys.argv[1]
grant = {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
         'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
         'scene': None, 'branch': 'main', 'allow_initiative': phase != 'revoke'}
if phase in ('profile', 'revoke', 'restore'):
    from services.common.register_subject import register_subject
    from services.user_profile.register_projection import register_projection
    with psycopg.connect('') as db:
        if phase == 'profile':
            register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                               'permissions': ['profile.project'], 'tenants': ['studio']}})
            register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u'})
        register_projection(db, grant)
    sys.exit(0)

root = 'http://127.0.0.1:8000/v1'
headers = {'Authorization': 'Bearer ' + app}
state_file = Path('/tmp/occurrence-profile-network.json')
def post(path, body, key=None):
    response = requests.post(root + path, json=body,
        headers=headers | ({'Idempotency-Key': key} if key else {}), timeout=20)
    return response.status_code, response.json()

if phase == 'prepare':
    from services.memory.register_contact import register_contact
    now = datetime.now(timezone.utc).replace(microsecond=0)
    controlled = os.environ.get('CONTROL_OCCURRENCE_CLOCK') == '1'
    clock_dsns = ('', 'postgresql://companion_user_profile:test-user@postgres:5432/companion_user_profile')
    if controlled:
        # Both owners must agree on time for profile snapshot validation.
        for dsn in clock_dsns:
            with psycopg.connect(dsn) as db:
                db.execute('CREATE SCHEMA walkthrough_clock')
                db.execute('CREATE TABLE walkthrough_clock.instant (value timestamptz NOT NULL)')
                db.execute('INSERT INTO walkthrough_clock.instant VALUES (%s)', (now,))
                db.execute("CREATE FUNCTION walkthrough_clock.clock_timestamp() RETURNS timestamptz LANGUAGE sql STABLE AS 'SELECT value FROM walkthrough_clock.instant'")
    quiet = (now.hour + 3) % 24
    config = {'memory_mode': 'standard', 'profile_integration': True,
              'allowed_memory_policies': ['standard', 'reminders'],
              'memory_policies': {'reminders': {'mode': 'standard', 'reminders': {
                  'create': True, 'dispatch': True, 'channels': ['web'],
                  'quiet_hours': {'zone': 'UTC', 'start': f'{quiet:02}:00', 'end': f'{(quiet+1)%24:02}:00'}}}}}
    with psycopg.connect('') as db:
        register(db, {'app_id': app, 'config_revision': 1, 'config': config, 'tenants': ['studio'],
            'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                'permissions': ['session.open', 'memory.write_explicit', 'product.policy', 'product.dispatch'],
                'tenants': ['studio']}})
        register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
            'user': 'u', 'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
            'speakers': [{'role': 'user', 'id': 'u'}]})
    status, opened = post('/sessions', {'client_session': 'chat', 'select': {
        'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, 'open')
    assert status == 200, (status, opened)
    path = '/sessions/' + opened['session_id']
    status, policy = post(path + '/commands', {'op': 'set_policy', 'policy_ref': 'reminders', 'if_version': 0}, 'policy')
    assert status == 200, (status, policy)
    status, saved = post(path + '/commands', {'op': 'remember', 'area': 'relation', 'write_ref': policy['write_ref'],
        'fact': {'field': 'reminder', 'kind': 'reminder_request', 'value': 'private profile reminder',
            'outcome': 'planned', 'when': {'precision': 'instant', 'at': (now+timedelta(seconds=15) if controlled else now-timedelta(seconds=1)).isoformat(), 'zone': 'UTC'},
            'deliver_before': (now+timedelta(minutes=10)).isoformat()},
        'basis': {'inline': {'id': 'source', 'rev': 1, 'speaker': 'u', 'origin': 'form',
            'at': now.isoformat(), 'modality': 'text', 'text': 'Напомни проверить планы'}}}, 'remember')
    assert status == 200, (status, saved)
    if controlled:
        status, page = post(path + '/occurrences', {'action': 'poll'})
        assert status == 200 and page['items'] == [], (status, page)
        for dsn in clock_dsns:
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE walkthrough_clock.instant SET value=%s', (now+timedelta(seconds=16),))
    status, page = post(path + '/occurrences', {'action': 'poll'})
    assert status == 200 and len(page['items']) == 1, (status, page)
    item = page['items'][0]
    command = {'action': 'claim', 'occurrence_id': item['occurrence_id'],
               'record_rev': item['record_rev'], 'attempt_id': 'attempt'}
    state_file.write_text(json.dumps({'path': path, 'command': command}), encoding='utf-8')
elif phase == 'denied-before-claim':
    state = json.loads(state_file.read_text(encoding='utf-8'))
    status, body = post(state['path'] + '/occurrences', state['command'])
    assert status in (409, 503) and 'private profile reminder' not in str(body), (status, body)
    status, page = post(state['path'] + '/occurrences', {'action': 'poll'})
    assert status in (200, 409, 503) and 'private profile reminder' not in str(page), (status, page)
    if status == 200:
        assert page['items'] == [], page
elif phase == 'claim':
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    state = json.loads(state_file.read_text(encoding='utf-8'))
    barrier = Barrier(2)
    def concurrent_claim(attempt):
        command = state['command'] | {'attempt_id': attempt}
        barrier.wait(timeout=10)
        return attempt, post(state['path'] + '/occurrences', command)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(concurrent_claim, ('attempt-a', 'attempt-b')))
    winners = [(attempt, body) for attempt, (status, body) in results if status == 200]
    losers = [(status, body) for _, (status, body) in results if status != 200]
    assert len(winners) == 1 and winners[0][1]['content'] == 'private profile reminder', results
    assert len(losers) == 1 and losers[0][0] == 409 and 'private profile reminder' not in str(losers[0][1]), results
    state['command']['attempt_id'] = winners[0][0]
    state_file.write_text(json.dumps(state), encoding='utf-8')
elif phase == 'denied':
    state = json.loads(state_file.read_text(encoding='utf-8'))
    status, body = post(state['path'] + '/occurrences', state['command'])
    assert status in (409, 503) and 'private profile reminder' not in str(body), (status, body)
    ack = {'action': 'ack', 'occurrence_id': state['command']['occurrence_id'], 'attempt_id': state['command']['attempt_id'],
           'outcome': 'delivered', 'channel_receipt': 'channel-receipt'}
    status, receipt = post(state['path'] + '/occurrences', ack)
    assert status == 200 and receipt['state'] == 'delivered', (status, receipt)
    assert post(state['path'] + '/occurrences', ack) == (status, receipt)
elif phase == 'check':
    state = json.loads(state_file.read_text(encoding='utf-8'))
    status, page = post(state['path'] + '/occurrences', {'action': 'poll'})
    assert status == 200 and page['items'] == [], (status, page)
    if os.environ.get('CONTROL_OCCURRENCE_CLOCK') == '1':
        for dsn in ('', 'postgresql://companion_user_profile:test-user@postgres:5432/companion_user_profile'):
            with psycopg.connect(dsn) as db:
                db.execute('DROP SCHEMA walkthrough_clock CASCADE')
        print('Partial AC-05: controlled time, concurrent claims, profile revocation and receipt: OK')
    else:
        print('Partial AC-05: real HTTP profile initiative revocation closes claim, preserves receipt: OK')
else:
    raise ValueError('unknown phase')
