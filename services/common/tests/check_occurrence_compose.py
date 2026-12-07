"""Partial AC-05 over deployed Memory HTTP; disposable database only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
from uuid import uuid4

import psycopg
import requests
from services.common.register import register
from services.memory.register_contact import register_contact

root = 'http://127.0.0.1:8000/v1'
now = datetime.now(timezone.utc).replace(microsecond=0)
quiet = (now.hour + 3) % 24
config = {'memory_mode': 'standard', 'allowed_memory_policies': ['standard', 'reminders', 'read-previous'],
          'memory_policies': {'reminders': {'mode': 'standard', 'reminders': {
              'create': True, 'dispatch': True, 'channels': ['web'],
              'quiet_hours': {'zone': 'UTC', 'start': f'{quiet:02}:00', 'end': f'{(quiet+1)%24:02}:00'}}}}}
suffix = uuid4().hex[:12]
app_a, app_b = 'occurrence-net-a-' + suffix, 'occurrence-net-b-' + suffix
with psycopg.connect() as db:
    for app in (app_a, app_b):
        register(db, {'app_id': app, 'config_revision': 1, 'config': config, 'tenants': ['studio'],
            'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                           'permissions': ['session.open', 'memory.write_explicit', 'owner.manage',
                                           'product.policy', 'product.dispatch'], 'tenants': ['studio']}})
        register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
            'user': 'u', 'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
            'speakers': [{'role': 'user', 'id': 'u'}]})


def post(app, path, body, key=None):
    headers = {'Authorization': 'Bearer ' + app}
    if key:
        headers['Idempotency-Key'] = key
    response = requests.post(root + path, headers=headers, json=body, timeout=20)
    return response.status_code, response.json()


def setup(app, text):
    status, session = post(app, '/sessions', {'client_session': 'same', 'select': {
        'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, 'open')
    assert status == 200, (status, session)
    path = '/sessions/' + session['session_id']
    status, policy = post(app, path + '/commands', {'op': 'set_policy', 'policy_ref': 'reminders',
                                                     'if_version': 0}, 'policy')
    assert status == 200, (status, policy)
    status, record = post(app, path + '/commands', {'op': 'remember', 'area': 'relation',
        'write_ref': policy['write_ref'], 'fact': {'field': 'remind', 'kind': 'reminder_request',
            'value': text, 'outcome': 'planned', 'when': {'precision': 'instant',
            'at': (now - timedelta(seconds=1)).isoformat(), 'zone': 'UTC'},
            'deliver_before': (now + timedelta(minutes=10)).isoformat()},
        'basis': {'inline': {'id': 'same-source', 'rev': 1, 'speaker': 'u', 'origin': 'conversation',
                             'at': now.isoformat(), 'modality': 'text', 'text': 'Напомни проверить заметки'}}}, 'write')
    assert status == 200, (status, record)
    status, page = post(app, path + '/occurrences', {'action': 'poll'})
    assert status == 200 and len(page['items']) == 1, (status, page)
    assert text not in str(page)
    return path, record, page['items'][0], policy['write_ref']


path_a, record_a, item_a, write_ref = setup(app_a, 'private A')
path_b, _, item_b, _ = setup(app_b, 'private B')
assert item_a['occurrence_id'] != item_b['occurrence_id']

def claim(attempt):
    return post(app_a, path_a + '/occurrences', {'action': 'claim',
        'occurrence_id': item_a['occurrence_id'], 'record_rev': item_a['record_rev'], 'attempt_id': attempt})

with ThreadPoolExecutor(max_workers=2) as pool:
    outcomes = list(pool.map(claim, ('one', 'two')))
assert sorted(status for status, _ in outcomes) == [200, 409], outcomes
winner = next(body for status, body in outcomes if status == 200)
assert winner['content'] == 'private A'
assert claim(winner['attempt_id']) == (200, winner)
status, foreign = post(app_b, path_b + '/occurrences', {'action': 'claim',
    'occurrence_id': item_a['occurrence_id'], 'record_rev': item_a['record_rev'], 'attempt_id': 'foreign'})
assert status == 404 and 'private A' not in str(foreign), (status, foreign)
status, other = post(app_b, path_b + '/occurrences', {'action': 'claim',
    'occurrence_id': item_b['occurrence_id'], 'record_rev': item_b['record_rev'], 'attempt_id': winner['attempt_id']})
assert status == 200 and other['content'] == 'private B', (status, other)
status, forgotten = post(app_a, path_a + '/commands', {'op': 'forget', 'area': 'relation',
    'if_version': record_a['stamp']['version'], 'target': {'source': record_a['source']}}, 'forget')
assert status == 200, (status, forgotten)
status, closed = claim(winner['attempt_id'])
assert status == 404 and 'private A' not in str(closed), (status, closed)
status, ack = post(app_a, path_a + '/occurrences', {'action': 'ack', 'occurrence_id': item_a['occurrence_id'],
    'attempt_id': winner['attempt_id'], 'outcome': 'delivered', 'channel_receipt': 'receipt'})
assert status == 200, (status, ack)
assert post(app_a, path_a + '/occurrences', {'action': 'ack', 'occurrence_id': item_a['occurrence_id'],
    'attempt_id': winner['attempt_id'], 'outcome': 'delivered', 'channel_receipt': 'receipt'}) == (200, ack)
assert post(app_b, path_b + '/occurrences', {'action': 'claim', 'occurrence_id': item_b['occurrence_id'],
    'record_rev': item_b['record_rev'], 'attempt_id': winner['attempt_id']}) == (200, other)
# A policy pause between poll and claim closes the old offer; a move creates a
# distinct occurrence, and the old identifier cannot claim the new schedule.
fact = {'field': 'remind-move', 'kind': 'reminder_request', 'value': 'moved private',
        'outcome': 'planned', 'when': {'precision': 'instant',
        'at': (now - timedelta(seconds=2)).isoformat(), 'zone': 'UTC'},
        'deliver_before': (now + timedelta(minutes=10)).isoformat()}
def inline(name):
    return {'id': name, 'rev': 1, 'speaker': 'u', 'origin': 'conversation',
            'at': now.isoformat(), 'modality': 'text', 'text': 'Напомни о другом деле'}
status, second = post(app_a, path_a + '/commands', {'op': 'remember', 'area': 'relation',
    'write_ref': write_ref, 'fact': fact, 'basis': {'inline': inline('second-source')}}, 'second')
assert status == 200, (status, second)
status, page = post(app_a, path_a + '/occurrences', {'action': 'poll'})
assert status == 200 and len(page['items']) == 1, (status, page)
old = page['items'][0]
status, paused = post(app_a, path_a + '/commands', {'op': 'set_policy', 'policy_ref': 'read-previous',
    'if_version': second['stamp']['version']}, 'pause')
assert status == 200, (status, paused)
old_claim = {'action': 'claim', 'occurrence_id': old['occurrence_id'], 'record_rev': old['record_rev'],
             'attempt_id': 'paused-attempt'}
status, blocked = post(app_a, path_a + '/occurrences', old_claim)
assert status == 403 and 'moved private' not in str(blocked), (status, blocked)
status, resumed = post(app_a, path_a + '/commands', {'op': 'set_policy', 'policy_ref': 'reminders',
    'if_version': paused['stamp']['version']}, 'resume')
assert status == 200, (status, resumed)
moved_fact = fact | {'outcome': 'moved', 'when': fact['when'] | {
    'at': (now - timedelta(seconds=1)).isoformat()}}
status, moved = post(app_a, path_a + '/commands', {'op': 'revise', 'area': 'relation',
    'write_ref': resumed['write_ref'], 'if_version': resumed['stamp']['version'],
    'record_id': second['record_id'], 'fact': moved_fact, 'basis': {'inline': inline('move-source')}}, 'move')
assert status == 200, (status, moved)
status, stale = post(app_a, path_a + '/occurrences', old_claim)
assert status == 409 and 'moved private' not in str(stale), (status, stale)
status, page = post(app_a, path_a + '/occurrences', {'action': 'poll'})
assert status == 200 and len(page['items']) == 1, (status, page)
new = page['items'][0]
assert new['occurrence_id'] != old['occurrence_id'] and new['record_rev'] == 2, new
status, new_claim = post(app_a, path_a + '/occurrences', {'action': 'claim',
    'occurrence_id': new['occurrence_id'], 'record_rev': 2, 'attempt_id': 'moved-attempt'})
assert status == 200 and new_claim['content'] == 'moved private', (status, new_claim)
# Move a reminder again after its earlier occurrence was handed off. A late
# channel receipt belongs to that earlier attempt and must not consume the new
# occurrence or reopen the stale handoff.
again_fact = moved_fact | {'when': moved_fact['when'] | {
    'at': (now - timedelta(seconds=3)).isoformat()}}
status, again = post(app_a, path_a + '/commands', {'op':'revise','area':'relation',
    'write_ref':resumed['write_ref'],'if_version':moved['stamp']['version'],
    'record_id':second['record_id'],'fact':again_fact,'basis':{'inline':inline('move-again-source')}}, 'move-again')
assert status == 200, (status, again)
stale_claim = {'action':'claim','occurrence_id':new['occurrence_id'],
               'record_rev':new['record_rev'],'attempt_id':'moved-attempt'}
status, stale = post(app_a,path_a+'/occurrences',stale_claim)
assert status == 409 and 'moved private' not in str(stale), (status,stale)
late = {'action':'ack','occurrence_id':new['occurrence_id'],'attempt_id':'moved-attempt',
        'outcome':'delivered','channel_receipt':'late-channel-receipt'}
status, late_ack = post(app_a,path_a+'/occurrences',late)
assert status == 200 and late_ack['state'] == 'delivered', (status,late_ack)
assert post(app_a,path_a+'/occurrences',late) == (200,late_ack)
status, page = post(app_a,path_a+'/occurrences',{'action':'poll'})
assert status == 200 and len(page['items']) == 1, (status,page)
latest = page['items'][0]
assert latest['occurrence_id'] != new['occurrence_id'] and latest['record_rev'] == 3, latest
status, latest_claim = post(app_a,path_a+'/occurrences',{'action':'claim',
    'occurrence_id':latest['occurrence_id'],'record_rev':3,'attempt_id':'latest-attempt'})
assert status == 200 and latest_claim['content'] == 'moved private', (status,latest_claim)
# An ambiguous channel result must not make the same occurrence available to
# another dispatcher. A later channel receipt can resolve that same attempt.
unknown = {'action':'ack','occurrence_id':latest['occurrence_id'],
           'attempt_id':'latest-attempt','outcome':'unknown'}
status, unknown_ack = post(app_a,path_a+'/occurrences',unknown)
assert status == 200 and unknown_ack['state'] == 'unknown', (status,unknown_ack)
assert post(app_a,path_a+'/occurrences',unknown) == (200,unknown_ack)
status, page = post(app_a,path_a+'/occurrences',{'action':'poll'})
assert status == 200 and page['items'] == [], (status,page)
status, duplicate = post(app_a,path_a+'/occurrences',{'action':'claim',
    'occurrence_id':latest['occurrence_id'],'record_rev':3,'attempt_id':'other-dispatcher'})
assert status == 409 and 'moved private' not in str(duplicate), (status,duplicate)
resolved = unknown | {'outcome':'delivered','channel_receipt':'resolved-receipt'}
status, resolved_ack = post(app_a,path_a+'/occurrences',resolved)
assert status == 200 and resolved_ack['state'] == 'delivered', (status,resolved_ack)
assert post(app_a,path_a+'/occurrences',resolved) == (200,resolved_ack)
status, page = post(app_a,path_a+'/occurrences',{'action':'poll'})
assert status == 200 and page['items'] == [], (status,page)
# Revocation after poll must invalidate the offer before any dispatcher sees
# its content, while the second application's handoff remains independent.
status, pending = post(app_a, path_a + '/commands', {'op': 'remember', 'area': 'relation',
    'write_ref': resumed['write_ref'], 'fact': fact | {'field': 'remind-revoked', 'value': 'revoke-before-claim'},
    'basis': {'inline': inline('revoked-after-poll')}}, 'pending-revocation')
assert status == 200, (status, pending)
status, page = post(app_a, path_a + '/occurrences', {'action': 'poll'})
assert status == 200 and len(page['items']) == 1, (status, page)
offered = page['items'][0]
status, revoked = post(app_a, path_a + '/commands', {'op': 'forget', 'area': 'relation',
    'if_version': pending['stamp']['version'], 'target': {'source': pending['source']}}, 'revoke-pending')
assert status == 200, (status, revoked)
status, denied = post(app_a, path_a + '/occurrences', {'action': 'claim',
    'occurrence_id': offered['occurrence_id'], 'record_rev': offered['record_rev'],
    'attempt_id': 'after-revocation'})
assert status == 404 and 'revoke-before-claim' not in str(denied), (status, denied)
status, page = post(app_a, path_a + '/occurrences', {'action': 'poll'})
assert status == 200 and page['items'] == [], (status, page)
status, other_ack = post(app_b, path_b + '/occurrences', {'action': 'ack',
    'occurrence_id': item_b['occurrence_id'], 'attempt_id': winner['attempt_id'],
    'outcome': 'delivered', 'channel_receipt': 'other-app-receipt'})
assert status == 200 and other_ack['state'] == 'delivered', (status, other_ack)
print('Partial AC-05 HTTP: concurrent claim, two applications, source revocation and delivered receipt: OK')
print('Partial AC-05 HTTP: policy pause, moved schedule and late channel receipt: OK')
print('Partial AC-05 HTTP: unknown outcome blocks redispatch until receipt: OK')
print('Partial AC-05 HTTP: revocation between poll and claim and application isolation: OK')
