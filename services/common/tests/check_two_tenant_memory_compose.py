"""Two tenants reuse local identities and idempotency keys via deployed Memory HTTP."""
from datetime import datetime, timezone
import hashlib
import sys

import psycopg
import requests

from services.common.register import register
from services.memory.register_contact import register_contact

app = 'tenant-boundary-net'
tenants = ('north', 'south')
if len(sys.argv) > 1 and sys.argv[1] == 'profile':
    from services.common.register_subject import register_subject
    from services.user_profile.register_projection import register_projection
    with psycopg.connect() as db:
        for tenant in tenants:
            token = 'tenant-boundary-' + tenant
            register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': list(tenants),
                'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(), 'principal': 'backend',
                    'permissions': ['profile.write', 'profile.project'], 'tenants': [tenant]}})
            register_subject(db, {'app_id': app, 'tenant': tenant, 'principal': 'backend', 'user': 'u'})
            for persona, channel in (('mira', 'web'), ('mira', 'telegram'), ('vera', 'web')):
                register_projection(db, {'app_id': app, 'tenant': tenant, 'principal': 'backend', 'user': 'u',
                    'persona': persona, 'relation': 'relation-' + persona, 'channel': channel,
                    'audience': 'private', 'scene': None, 'branch': 'main', 'allow_initiative': False})
    sys.exit(0)

with psycopg.connect() as db:
    for tenant in tenants:
        token = 'tenant-boundary-' + tenant
        register(db, {'app_id': app, 'config_revision': 1,
            'config': {'memory_mode': 'standard', 'profile_integration': True},
            'tenants': list(tenants), 'credential': {
                'sha256': hashlib.sha256(token.encode()).hexdigest(), 'principal': 'backend',
                'permissions': ['session.open', 'session.read', 'event.write', 'memory.write_explicit',
                                'memory.search', 'memory.context', 'context.read'], 'tenants': [tenant]}})
        for persona, channel in (('mira', 'web'), ('mira', 'telegram'), ('vera', 'web')):
            register_contact(db, {'app_id': app, 'tenant': tenant, 'principal': 'backend',
                'user': 'u', 'persona': persona, 'relation': 'relation-' + persona,
                'channel': channel, 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}]})

base = 'http://127.0.0.1:8000/v1'
def post(tenant, path, body, key=None):
    headers = {'Authorization': 'Bearer tenant-boundary-' + tenant}
    if key:
        headers['Idempotency-Key'] = key
    response = requests.post(base + path, json=body, headers=headers, timeout=20)
    assert response.status_code == 200, (tenant, path, response.status_code, response.text)
    return response.json()

sessions, sources, records = {}, {}, {}
for tenant in tenants:
    for persona, channel in (('mira', 'web'), ('mira', 'telegram'), ('vera', 'web')):
        key = persona + '-' + channel
        sessions[tenant, key] = post(tenant, '/sessions', {
            'client_session': key,
            'select': {'user': 'u', 'persona': persona, 'channel': channel, 'audience': 'private'}}, 'open-' + key)
    session = sessions[tenant, 'mira-web']
    path = '/sessions/' + session['session_id']
    text = 'северный альт' if tenant == 'north' else 'южная арфа'
    sources[tenant] = post(tenant, path + '/events', {'write_ref': session['write_ref'],
        'policy_epoch': session['stamp']['policy_epoch'], 'branch_rev': session['stamp']['branch_rev'],
        'event': {'meta': {'event_id': 'same-event', 'source_id': 'same-source', 'source_rev': 1,
            'turn_id': 'same-turn', 'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': text}}}, 'same-event')['source']
    records[tenant] = post(tenant, path + '/commands', {'op': 'remember', 'area': 'relation',
        'write_ref': session['write_ref'], 'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': text},
        'basis': {'refs': [sources[tenant]]}}, 'same-record')['record_id']

for tenant, other in (('north', 'south'), ('south', 'north')):
    telegram = '/sessions/' + sessions[tenant, 'mira-telegram']['session_id']
    vera = '/sessions/' + sessions[tenant, 'vera-web']['session_id']
    own_term = 'северный альт' if tenant == 'north' else 'южная арфа'
    other_term = 'южная арфа' if tenant == 'north' else 'северный альт'
    hits = post(tenant, telegram + '/recall', {'lookup': {'query': own_term},
        'purpose': 'direct_answer', 'filters': {'kinds': ['stated_fact']}})['hits']
    assert [(x['record_id'], x['text']) for x in hits] == [(records[tenant], own_term)], hits
    for path, lookup in ((telegram, {'query': other_term}), (telegram, {'by_refs': [sources[other]]}),
                         (vera, {'query': own_term}), (vera, {'by_refs': [sources[tenant]]})):
        result = post(tenant, path + '/recall', {'lookup': lookup, 'purpose': 'direct_answer'})
        assert result['hits'] == [], (tenant, path, result)
    state = requests.get(base + telegram + '/state',
        headers={'Authorization': 'Bearer tenant-boundary-' + tenant}, timeout=20)
    assert state.status_code == 200 and state.json()['tail'] == [], state.text

print('Memory HTTP: same IDs in two tenants, channel windows, relation and exact-reference isolation: OK')

profile = 'http://user-profile:8000/v1/users/u'
for tenant, other in (('north', 'south'), ('south', 'north')):
    headers = {'Authorization': 'Bearer tenant-boundary-' + tenant, 'Idempotency-Key': 'same-claim'}
    value = 'compact' if tenant == 'north' else 'detailed'
    response = requests.post(profile + '/claims', headers=headers, timeout=20, json={
        'expected_profile_version': 0, 'input': {'fact': {'field': 'human.length', 'value': value,
            'kind': 'stated_preference'}, 'basis': {'type': 'setting', 'form_id': 'same-setting'}}})
    assert response.status_code == 201, (tenant, response.status_code, response.text)
    for persona, channel in (('mira', 'web'), ('mira', 'telegram'), ('vera', 'web')):
        instant = datetime.now(timezone.utc).isoformat()
        scope = {'tenant': tenant, 'user': 'u', 'persona': persona, 'relation': 'relation-' + persona,
                 'channel': channel, 'audience': 'private', 'scene': None, 'branch': 'main'}
        body = {'read_id': 'view-' + persona + '-' + channel, 'scope': scope, 'as_of': instant,
                'known_at': instant, 'mode': 'live'}
        response = requests.post(profile + '/views', headers=headers, json=body, timeout=20)
        assert response.status_code == 200, (tenant, persona, response.status_code, response.text)
        values = [item['value'] for item in response.json()['features'] if item['field'] == 'human.length']
        assert values == [value], (tenant, persona, values)
        body['read_id'] += '-foreign'
        body['scope'] = scope | {'tenant': other}
        foreign = requests.post(profile + '/views', headers=headers, json=body, timeout=20)
        assert foreign.status_code in (403, 404), (tenant, persona, foreign.status_code, foreign.text)
        path = '/sessions/' + sessions[tenant, persona + '-' + channel]['session_id']
        turn = 'profile-' + persona + '-' + channel
        packet = post(tenant, path + '/context', {'purpose': 'direct_answer', 'turn_id': turn,
            'budget': {'tokens': 2048, 'encoding': 'o200k_base'}}, 'context-' + turn)
        typed = post(tenant, path + '/turn-inputs', {'turn_id': turn, 'packet_id': packet['packet_id']})
        inputs = [item['value'] for item in typed['inputs'] if item.get('field') == 'human.length']
        assert inputs == [value], (tenant, persona, channel, inputs)
print('User Profile HTTP: shared preference visible to both personas in each tenant; foreign tenant denied: OK')
print('Memory HTTP: shared profile enters each permitted persona/channel packet in the correct tenant: OK')
