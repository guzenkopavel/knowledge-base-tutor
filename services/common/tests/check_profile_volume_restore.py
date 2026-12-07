"""Exercise actual User Profile HTTP state before/after a cold cluster copy."""
import json
import os
import sys
from datetime import datetime, timezone

import requests

base = 'http://127.0.0.1:8000/v1/users/u7'
phase = sys.argv[1]

def request(app, method, path, body=None, key=None):
    headers = {'Authorization': 'Bearer bootstrap-' + app}
    if key:
        headers['Idempotency-Key'] = key
    response = requests.request(method, base + path, json=body, headers=headers, timeout=15)
    try:
        payload = response.json()
    except ValueError:
        raise AssertionError((response.status_code, response.text)) from None
    return response.status_code, payload

def call(app, method, path, body=None, key=None, status=200):
    actual, payload = request(app, method, path, body, key)
    assert actual == status, (app, method, path, actual, payload)
    return payload

def claim(version, value, form):
    return {'expected_profile_version': version, 'input': {
        'fact': {'field': 'music.instrument', 'value': value, 'kind': 'stated_fact'},
        'basis': {'type': 'setting', 'form_id': form}}}

def view(app):
    now = datetime.now(timezone.utc).isoformat()
    return {'read_id': 'restore-view-' + app, 'scope': {'tenant': 'studio', 'user': 'u7',
            'persona': 'mira', 'relation': 'relation-' + app, 'channel': 'web',
            'audience': 'private', 'scene': None, 'branch': 'main'},
            'as_of': now, 'known_at': now, 'mode': 'live'}

if phase in ('create', 'prepare'):
    created = call('a', 'POST', '/claims', claim(0, 'violin', 'form-a'), 'create', 201)
    other = call('b', 'POST', '/claims', claim(0, 'piano', 'form-a'), 'create', 201)
    view_b = view('b')
    snapshot_b = call('b', 'POST', '/views', view_b)
    assert [x['value'] for x in snapshot_b['features']] == ['piano']
    if phase == 'prepare':
        print(json.dumps({'created': created, 'other': other, 'view_b': view_b,
                          'snapshot_b': snapshot_b}, ensure_ascii=False))
        sys.exit(0)
elif phase == 'mutate':
    before = json.loads(os.environ['RESTORE_TEST_STATE'])
    created, other = before['created'], before['other']
    view_b, snapshot_b = before['view_b'], before['snapshot_b']

if phase in ('create', 'mutate'):
    change = {'action': 'replace', 'expected_profile_version': 1, 'expected_revision': 1,
              'input': claim(0, 'viola', 'form-corrected')['input']}
    corrected = call('a', 'POST', '/claims/' + created['claim_id'] + '/changes', change, 'correct')
    removed = call('a', 'POST', '/claims', claim(2, 'drums', 'form-forgotten'), 'create-forgotten', 201)
    forget = {'action': 'forget', 'expected_profile_version': 3, 'expected_revision': 1}
    forgotten = call('a', 'POST', '/claims/' + removed['claim_id'] + '/changes', forget, 'forget')
    view_a = view('a')
    snapshot_a = call('a', 'POST', '/views', view_a)
    assert [x['value'] for x in snapshot_a['features']] == ['viola']
    assert [x['value'] for x in snapshot_b['features']] == ['piano']
    policy = {'expected_profile_version': 4, 'access': {'readers': {'mode': 'allowlist', 'personas': []},
              'allow_group': False, 'excluded_fields': ['music.instrument']}}
    access = call('a', 'PUT', '/access', policy, 'restrict')
    state = {'created': created, 'change': change, 'corrected': corrected, 'removed': removed,
             'forget': forget, 'forgotten': forgotten, 'other': other, 'policy': policy, 'access': access,
             'list_a': call('a', 'GET', '/claims')['items'], 'list_b': call('b', 'GET', '/claims')['items'],
             'view_a': view_a, 'view_b': view_b, 'snapshot_a': snapshot_a, 'snapshot_b': snapshot_b}
    print(json.dumps(state, ensure_ascii=False))
elif phase == 'verify':
    state = json.loads(os.environ['RESTORE_TEST_STATE'])
    a = call('a', 'GET', '/claims')['items']
    b = call('b', 'GET', '/claims')['items']
    assert a == state['list_a'] and b == state['list_b'], (a, b)
    assert [(x['claim_id'], x['fact']['value']) for x in a] == [(state['created']['claim_id'], 'viola')], a
    assert [(x['claim_id'], x['fact']['value']) for x in b] == [(state['other']['claim_id'], 'piano')], b
    assert call('a', 'POST', '/claims/' + state['created']['claim_id'] + '/changes',
                state['change'], 'correct') == state['corrected']
    assert call('a', 'POST', '/claims/' + state['removed']['claim_id'] + '/changes',
                state['forget'], 'forget') == state['forgotten']
    assert call('a', 'PUT', '/access', state['policy'], 'restrict') == state['access']
    assert call('a', 'GET', '/access')['access'] == state['policy']['access']
    assert request('a', 'POST', '/claims', claim(5, 'drums', 'form-forgotten'), 'replay')[0] == 422
    assert request('b', 'POST', '/claims/' + state['created']['claim_id'] + '/changes',
                   state['forget'], 'cross-app')[0] == 404
    stale = state['view_a'] | {'profile_snapshot': state['snapshot_a']['profile_snapshot']}
    valid = state['view_b'] | {'profile_snapshot': state['snapshot_b']['profile_snapshot']}
    assert request('a', 'POST', '/views', stale)[0] == 409
    resumed = call('b', 'POST', '/views', valid)
    assert resumed['profile_snapshot'] == state['snapshot_b']['profile_snapshot'], resumed
    assert resumed['features'] == state['snapshot_b']['features'], resumed
    print('Profile HTTP restored: corrected revision, forgotten-form barrier, receipts, rights and app isolation: OK')
elif phase == 'rollback-mutate':
    state = json.loads(os.environ['RESTORE_TEST_STATE'])
    current = call('a', 'GET', '/claims')['items'][0]
    version = call('a', 'GET', '/access')['profile_version']
    change = {'action': 'replace', 'expected_profile_version': version, 'expected_revision': current['revision'],
              'input': claim(0, 'cello', 'form-after-switch')['input']}
    receipt = call('a', 'POST', '/claims/' + state['created']['claim_id'] + '/changes', change, 'after-switch')
    current_b = call('b', 'GET', '/claims')['items'][0]
    version_b = call('b', 'GET', '/access')['profile_version']
    change_b = {'action': 'replace', 'expected_profile_version': version_b,
                'expected_revision': current_b['revision'],
                'input': claim(0, 'guitar', 'form-b-after-switch')['input']}
    receipt_b = call('b', 'POST', '/claims/' + state['other']['claim_id'] + '/changes',
                     change_b, 'b-after-switch')
    print(json.dumps({'before': state, 'change': change, 'receipt': receipt,
                      'change_b': change_b, 'receipt_b': receipt_b,
                      'list_a': call('a', 'GET', '/claims')['items'],
                      'list_b': call('b', 'GET', '/claims')['items']}, ensure_ascii=False))
elif phase == 'rollback-verify':
    state = json.loads(os.environ['RESTORE_TEST_STATE'])
    before = state['before']
    a = call('a', 'GET', '/claims')['items']
    b = call('b', 'GET', '/claims')['items']
    assert a == state['list_a'] and b == state['list_b'], (a, b)
    assert [(x['claim_id'], x['fact']['value']) for x in a] == [(before['created']['claim_id'], 'cello')], a
    assert [(x['claim_id'], x['fact']['value']) for x in b] == [(before['other']['claim_id'], 'guitar')], b
    assert call('a', 'POST', '/claims/' + before['created']['claim_id'] + '/changes',
                state['change'], 'after-switch') == state['receipt']
    assert call('b', 'POST', '/claims/' + before['other']['claim_id'] + '/changes',
                state['change_b'], 'b-after-switch') == state['receipt_b']
    assert call('a', 'POST', '/claims/' + before['removed']['claim_id'] + '/changes',
                before['forget'], 'forget') == before['forgotten']
    assert call('a', 'GET', '/access')['access'] == before['policy']['access']
    version = call('a', 'GET', '/access')['profile_version']
    assert request('a', 'POST', '/claims', claim(version, 'drums', 'form-forgotten'), 'replay-rollback')[0] == 422
    assert request('b', 'POST', '/claims/' + before['created']['claim_id'] + '/changes',
                   before['forget'], 'cross-app-rollback')[0] == 404
    print('Profile HTTP rollback: latest correction, original forget barrier, receipts, rights and isolation: OK')
else:
    raise ValueError(phase)
