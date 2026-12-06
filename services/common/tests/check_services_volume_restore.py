"""Verify three owners' durable state through HTTP across a cold cluster copy."""
from datetime import datetime, timezone
import json
import os
import sys

import requests

BASE = {'profile': 'http://user-profile:8000/v1', 'memory': 'http://memory:8000/v1',
        'agent': 'http://agent-profile:8000/v1'}

def call(service, app, method, path, body=None, key=None, status=200):
    headers = {'Authorization': 'Bearer bootstrap-' + app}
    if key:
        headers['Idempotency-Key'] = key
    response = requests.request(method, BASE[service] + path, headers=headers, json=body, timeout=20)
    assert response.status_code == status, (service, app, path, response.status_code, response.text)
    return response.json()

def card(name):
    return {'name': name, 'age_band': 'adult', 'profession': 'mentor', 'domains': [],
            'tone': {'address': 'formal', 'length': 'balanced'}, 'editable': ['length', 'address']}

def fact(session, app, value, source):
    return {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
            'fact': {'field': 'hobby', 'kind': 'stated_fact', 'value': value},
            'basis': {'inline': {'id': source, 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                      'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text', 'text': value}}}

def context(app, session, turn, query):
    return call('memory', app, 'POST', '/sessions/' + session['session_id'] + '/context',
                {'purpose': 'direct_answer', 'turn_id': turn, 'query': query,
                 'budget': {'tokens': 1024, 'encoding': 'o200k_base'}})

if sys.argv[1] == 'create':
    state = {}
    for app, instrument in [('a', 'viola'), ('b', 'piano')]:
        profile_command = {'expected_profile_version': 0, 'input': {
            'fact': {'field': 'music.instrument', 'kind': 'stated_fact', 'value': instrument},
            'basis': {'type': 'setting', 'form_id': 'same-form'}}}
        profile = call('profile', app, 'POST', '/users/u7/claims', profile_command, 'profile', 201)
        persona = call('agent', app, 'POST', '/personas', {'persona_id': 'mira', 'visibility': 'tenant',
                       'card': card('persona-' + app)}, 'persona', 201)
        variant = call('agent', app, 'PUT', '/personas/mira/variants/mine', {'expected_revision': 0,
                       'base_revision': 1, 'overrides': {'address': 'familiar'}}, 'variant')
        session = call('memory', app, 'POST', '/sessions', {'client_session': 'same-session',
                       'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}, 'open')
        path = '/sessions/' + session['session_id']
        retained_command = fact(session, app, 'retained-' + app, 'source-keep')
        retained = call('memory', app, 'POST', path + '/commands', retained_command, 'retain')
        removed_command = fact(session, app, 'removed-' + app, 'source-remove')
        removed = call('memory', app, 'POST', path + '/commands', removed_command, 'removed')
        before = context(app, session, 'before-forget', 'removed-' + app)
        assert 'removed-' + app in json.dumps(before), before
        forget = {'op': 'forget', 'area': 'relation', 'if_version': before['stamp']['version'],
                  'target': {'record_id': removed['record_id']}}
        forgotten = call('memory', app, 'POST', path + '/commands', forget, 'forget')
        after = context(app, session, 'after-forget', 'retained-' + app)
        assert 'retained-' + app in json.dumps(after) and 'removed-' + app not in json.dumps(after), after
        state[app] = {'profile': profile, 'profile_command': profile_command, 'persona': persona,
                      'variant': variant, 'session': session, 'retained': retained,
                      'removed': removed, 'forget': forget, 'forgotten': forgotten, 'before': before}
    print(json.dumps(state))
elif sys.argv[1] == 'verify':
    state = json.loads(os.environ['RESTORE_TEST_STATE'])
    for app, instrument in [('a', 'viola'), ('b', 'piano')]:
        item = state[app]
        profile = call('profile', app, 'GET', '/users/u7/claims')['items']
        assert [(x['claim_id'], x['fact']['value']) for x in profile] == [(item['profile']['claim_id'], instrument)]
        assert call('profile', app, 'POST', '/users/u7/claims', item['profile_command'], 'profile', 201) == item['profile']
        resolved = call('agent', app, 'POST', '/personas/mira/resolve', {'variant_id': 'mine'})
        assert resolved['card']['name'] == 'persona-' + app and resolved['card']['tone']['address'] == 'familiar', resolved
        session = item['session']; path = '/sessions/' + session['session_id']
        assert call('memory', app, 'POST', path + '/commands', item['forget'], 'forget') == item['forgotten']
        after = context(app, session, 'restored', 'retained-' + app)
        assert 'retained-' + app in json.dumps(after) and 'removed-' + app not in json.dumps(after), after
        removed_lookup = context(app, session, 'restored-forgotten', 'removed-' + app)
        assert 'removed-' + app not in json.dumps(removed_lookup), removed_lookup
        stale = call('memory', app, 'POST', path + '/turn-inputs', {'turn_id': 'before-forget',
                     'packet_id': item['before']['packet_id']}, status=409)
        assert stale['code'] == 'stale_context', stale
        other = 'b' if app == 'a' else 'a'
        assert 'retained-' + other not in json.dumps(after), after
    print('Three HTTP owners restored: profile, personal persona, receipts, forgotten memory and isolation: OK')
else:
    raise ValueError(sys.argv[1])
