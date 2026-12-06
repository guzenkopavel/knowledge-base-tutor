"""Partial AC-10: resolve authorized profile fields returned by actual HTTP APIs."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request
from uuid import uuid4

import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from services.common.tests.profile_rule_client import resolve

RULES = yaml.safe_load((ROOT / 'KnowledgeBase/discovery/profile-interaction-cases.yaml').read_text())['rules']
BASE = {'agent': 'http://127.0.0.1:' + os.environ['AGENT_PROFILE_PORT'] + '/v1',
        'user': 'http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'] + '/v1',
        'memory': 'http://127.0.0.1:' + os.environ['MEMORY_PORT'] + '/v1'}


def call(service, path, body, key=None, method=None, *, app='a'):
    headers = {'Authorization': 'Bearer bootstrap-' + app, 'Content-Type': 'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    request = urllib.request.Request(BASE[service] + path, method=method, headers=headers,
                                     data=json.dumps(body, ensure_ascii=False).encode())
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        return error.code, json.load(error)


for address in ('formal', 'familiar'):
    persona = 'interaction-' + address
    card = {'name': persona, 'age_band': 'adult', 'profession': 'mentor', 'domains': [],
            'tone': {'address': address, 'length': 'balanced'}, 'editable': ['length', 'address']}
    status, response = call('agent', '/personas', {'persona_id': persona, 'visibility': 'tenant',
                                                   'card': card}, 'create-' + address)
    assert status == 201, (status, response)

status, response = call('agent', '/personas/interaction-familiar/variants/mine',
    {'expected_revision': 0, 'base_revision': 1, 'overrides': {'address': 'formal'}}, 'interaction-variant', 'PUT')
assert status == 200, (status, response)
claim = {'expected_profile_version': 0, 'input': {'fact': {'field': 'human.length', 'value': 'compact',
         'kind': 'stated_preference'}, 'basis': {'type': 'setting', 'form_id': 'interaction-length'}}}
status, response = call('user', '/users/interaction-user/claims', claim, 'interaction-length')
assert status == 201, (status, response)
choice = {'expected_profile_version': 1, 'input': {'fact': {'field': 'human.choice_format', 'value': 'risks_first',
          'kind': 'stated_preference'}, 'basis': {'type': 'setting', 'form_id': 'interaction-choice'}}}
status, response = call('user', '/users/interaction-user/claims', choice, 'interaction-choice')
assert status == 201, (status, response)

sessions = {}
for address in ('formal', 'familiar'):
    persona = 'interaction-' + address
    status, opened = call('memory', '/sessions', {'client_session': 'interaction-' + address, 'select': {
        'user': 'interaction-user', 'persona': persona, 'channel': 'web', 'audience': 'private'}},
        'interaction-open-' + address)
    assert status == 200, (status, opened)
    sessions[persona] = opened

session = sessions['interaction-formal']
path = '/sessions/' + session['session_id']
now = datetime.now(timezone.utc).isoformat()
body = {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
        'fact': {'field': 'address', 'kind': 'stated_preference', 'value': 'ты'},
        'basis': {'inline': {'id': 'interaction-address', 'rev': 1, 'speaker': 'interaction-user',
                             'origin': 'form', 'at': now, 'modality': 'text', 'text': 'Обращайся на ты'}}}
status, remembered = call('memory', path + '/commands', body, 'interaction-address')
assert status == 200, (status, remembered)


def visible(persona, request_fields=None, variant=None):
    status, persona_response = call('agent', '/personas/' + persona + '/resolve',
                                    {'variant_id': variant} if variant else {})
    assert status == 200, (status, persona_response)
    now = datetime.now(timezone.utc).isoformat()
    scope = {'tenant': 'studio', 'user': 'interaction-user', 'persona': persona,
             'relation': 'interaction-' + persona, 'channel': 'web', 'audience': 'private',
             'scene': None, 'branch': 'main'}
    status, projection = call('user', '/users/interaction-user/views',
        {'read_id': 'interaction-' + uuid4().hex, 'scope': scope, 'as_of': now, 'known_at': now, 'mode': 'live'})
    assert status == 200, (status, projection)
    result = {'agent.address': persona_response['card']['tone']['address']}
    result.update({f['field']: f['value'] for f in projection['features']
                   if f['field'] in ('human.length', 'human.choice_format') and f['use'] == 'apply_silently'})
    memory_path = '/sessions/' + sessions[persona]['session_id']
    turn = uuid4().hex
    status, packet = call('memory', memory_path + '/context', {'purpose': 'direct_answer', 'turn_id': turn,
        'budget': {'tokens': 1024, 'encoding': 'o200k_base'}})
    assert status == 200, (status, packet)
    status, typed = call('memory', memory_path + '/turn-inputs', {'turn_id': turn, 'packet_id': packet['packet_id']})
    assert status == 200, (status, typed)
    for item in typed['inputs']:
        if (item['area'], item['field'], item['use']) == ('relation', 'address', 'apply_silently'):
            result['pair.address'] = {'ты': 'familiar', 'вы': 'formal'}.get(item['value'], item['value'])
    result.update(request_fields or {})  # Explicit trusted turn fields, not extracted free text.
    return result


formal = visible('interaction-formal')
familiar = visible('interaction-familiar')
assert resolve(RULES, formal) == {'address': 'familiar', 'length': 'compact'}
assert resolve(RULES, familiar) == {'length': 'compact'}
assert resolve(RULES, visible('interaction-familiar', variant='mine')) == {
    'address': 'formal', 'length': 'compact'}
assert resolve(RULES, visible('interaction-formal', {'turn.task': 'compare'})) == {
    'address': 'familiar', 'length': 'compact', 'opening': 'risk_first'}
assert resolve(RULES, visible('interaction-formal', {'turn.task': 'greet'})) == {
    'address': 'familiar', 'length': 'compact'}
assert resolve(RULES, visible('interaction-formal', {'turn.length': 'detailed'})) == {
    'address': 'familiar', 'length': 'detailed'}
# The API fields are real; these two explicitly trusted fixture rules create
# the equal-priority conflict which is not present in the stock rule set.
tie_rules = RULES + [
    {'id': 'fixture-profile-length', 'when': {'human.length': 'compact'},
     'axis': 'length', 'do': 'compact', 'rank': 80},
    {'id': 'fixture-persona-length', 'when': {'agent.address': 'formal'},
     'axis': 'length', 'do': 'detailed', 'rank': 80},
    {'id': 'fixture-current-length', 'when': {'turn.length': 'detailed'},
     'axis': 'length', 'do': 'detailed', 'rank': 90},
]
assert resolve(tie_rules, visible('interaction-formal')) == {'address': 'familiar'}
assert resolve(tie_rules, visible('interaction-formal', {'turn.length': 'detailed'})) == {
    'address': 'familiar', 'length': 'detailed'}
# A permitted dictionary field can hold a hypothesis, but its unconfirmed
# value must never enter the typed fields used to choose automatic actions.
candidate = {'expected_profile_version': 0, 'input': {'fact': {'field': 'human.interest',
    'value': 'compact', 'kind': 'hypothesis'}, 'basis': {'type': 'setting', 'form_id': 'hypothesis'}}}
status, pending = call('user', '/users/interaction-candidate/claims', candidate,
                       'interaction-candidate', app='c')
assert status == 201 and pending['state'] == 'candidate', (status, pending)
request = urllib.request.Request(BASE['user'] + '/users/interaction-candidate/claims',
                                 headers={'Authorization': 'Bearer bootstrap-c'})
with urllib.request.urlopen(request, timeout=10) as response:
    owner_claims = json.load(response)['items']
assert any(item['claim_id'] == pending['claim_id'] and item['state'] == 'candidate' for item in owner_claims)
now = datetime.now(timezone.utc).isoformat()
status, candidate_view = call('user', '/users/interaction-candidate/views', {
    'read_id': 'candidate-view', 'scope': {'tenant': 'studio', 'user': 'interaction-candidate',
        'persona': 'mira', 'relation': 'candidate-relation', 'channel': 'web', 'audience': 'private',
        'scene': None, 'branch': 'main'}, 'as_of': now, 'known_at': now, 'mode': 'live'}, app='c')
assert status == 200, (status, candidate_view)
assert not any(item['field'] == 'human.interest' for item in candidate_view['features']), candidate_view
candidate_fields = {item['field']: item['value'] for item in candidate_view['features']
                    if item['use'] == 'apply_silently'}
candidate_rule = [{'id': 'fixture-candidate', 'when': {'human.interest': 'compact'},
                   'axis': 'length', 'do': 'compact', 'rank': 100}]
assert 'human.interest' not in candidate_fields and resolve(candidate_rule, candidate_fields) == {}
status, corrected_candidate = call('user', '/users/interaction-candidate/claims/' + pending['claim_id'] + '/changes',
    {'action': 'replace', 'expected_profile_version': 1, 'expected_revision': 1,
     'input': {'fact': {'field': 'human.interest', 'value': 'джаз', 'kind': 'stated_fact'},
               'basis': {'type': 'setting', 'form_id': 'corrected-hypothesis'}}}, 'correct-candidate', app='c')
assert status == 200 and corrected_candidate['state'] == 'active', (status, corrected_candidate)
now = datetime.now(timezone.utc).isoformat()
status, corrected_view = call('user', '/users/interaction-candidate/views', {
    'read_id': 'candidate-corrected', 'scope': {'tenant': 'studio', 'user': 'interaction-candidate',
        'persona': 'mira', 'relation': 'candidate-relation', 'channel': 'web', 'audience': 'private',
        'scene': None, 'branch': 'main'}, 'as_of': now, 'known_at': now, 'mode': 'live'}, app='c')
assert status == 200 and [(item['value'], item['use']) for item in corrected_view['features']
                          if item['field'] == 'human.interest'] == [('джаз', 'on_request')], (status, corrected_view)
# The free-text profession "mentor" is deliberately never turned into agent.role.
assert 'agent.role' not in formal and 'tone' not in resolve(RULES, formal)
access = {'expected_profile_version': 2, 'access': {'readers': {'mode': 'allowlist', 'personas': []},
          'allow_group': False, 'excluded_fields': ['human.length']}}
status, response = call('user', '/users/interaction-user/access', access, 'interaction-access', 'PUT')
assert status == 200, (status, response)
assert resolve(RULES, visible('interaction-formal')) == {'address': 'familiar'}
status, forgotten = call('memory', path + '/commands', {'op': 'forget', 'area': 'relation',
    'if_version': remembered['stamp']['version'], 'target': {'record_id': remembered['record_id']}},
    'interaction-forget')
assert status == 200, (status, forgotten)
assert resolve(RULES, visible('interaction-formal')) == {'address': 'formal'}
print('Partial AC-10 HTTP: cards, profile, relation preference, current request and revocations: OK')
