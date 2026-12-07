"""Exercise a memory-backed profile through the actual Compose HTTP routes."""
from datetime import datetime, timezone
import hashlib
import sys

import psycopg
import requests

from services.common.register import register


APP = 'delegation-net'
TOKEN = 'delegation-net-token'
CREDENTIAL = {'sha256': hashlib.sha256(TOKEN.encode()).hexdigest(),
              'principal': 'backend', 'tenants': ['studio']}


def seed(service):
    with psycopg.connect('') as db:
        if service == 'memory':
            from services.memory.register_contact import register_contact
            register(db, {'app_id': APP, 'config_revision': 1, 'tenants': ['studio'],
                'config': {'memory_mode': 'standard', 'profile_integration': True,
                           'profile_evidence': {'enabled': True}},
                'credential': CREDENTIAL | {'permissions': ['session.open', 'event.write',
                    'memory.context', 'context.read', 'memory.write_explicit', 'owner.manage',
                    'memory.search', 'profile.evidence']}})
            register_contact(db, {'app_id': APP, 'tenant': 'studio', 'principal': 'backend',
                'user': 'u', 'persona': 'p', 'relation': 'r', 'channel': 'web',
                'audience': 'private', 'speakers': [{'role': 'user', 'id': 'u'}]})
        else:
            from services.common.register_subject import register_subject
            from services.user_profile.register_projection import register_projection
            register(db, {'app_id': APP, 'config_revision': 1, 'tenants': ['studio'], 'config': {},
                'credential': CREDENTIAL | {'permissions': ['profile.write', 'profile.manage',
                    'profile.project', 'profile.erase', 'memory.invalidate', 'profile.delegate']}})
            register_subject(db, {'app_id': APP, 'tenant': 'studio', 'principal': 'backend', 'user': 'u'})
            register_projection(db, {'app_id': APP, 'tenant': 'studio', 'principal': 'backend',
                'user': 'u', 'persona': 'p', 'relation': 'r', 'channel': 'web',
                'audience': 'private', 'scene': None, 'branch': 'main', 'allow_initiative': False})


def exercise(lose_response=False):
    base = 'http://127.0.0.1:8000/v1'
    headers = {'Authorization': 'Bearer ' + TOKEN}
    def post(path, body, key=None):
        response = requests.post(base + path, json=body, headers=headers | (
            {'Idempotency-Key': key} if key else {}), timeout=20)
        response.raise_for_status()
        return response.json()
    session = post('/sessions', {'client_session': 'same', 'select': {'user': 'u', 'persona': 'p',
        'channel': 'web', 'audience': 'private'}}, 'open')
    path = '/sessions/' + session['session_id']
    def event(number, text):
        return post(path + '/events', {'write_ref': session['write_ref'],
            'policy_epoch': session['stamp']['policy_epoch'], 'branch_rev': session['stamp']['branch_rev'],
            'event': {'meta': {'event_id': 'e' + str(number), 'turn_id': 't' + str(number),
                'source_id': 's' + str(number), 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                'data': {'kind': 'message', 'stage': 'final_input', 'text': text}}}, 'event-' + str(number))
    def context(turn):
        return post(path + '/context', {'purpose': 'direct_answer', 'turn_id': turn,
            'budget': {'tokens': 1024, 'encoding': 'o200k_base'}})
    first = event(1, 'Я играю на альте')
    command = {'op': 'remember', 'area': 'profile',
        'write_ref': session['write_ref'], 'fact': {'field': 'music.instrument', 'kind': 'stated_fact',
        'value': 'альт'}, 'basis': {'refs': [first['source']]}}
    if lose_response:
        lost = requests.post(base + path + '/commands', json=command,
                             headers=headers | {'Idempotency-Key': 'remember'}, timeout=30)
        assert lost.status_code == 503, (lost.status_code, lost.text)
    remembered = post(path + '/commands', command, 'remember')
    assert post(path + '/commands', command, 'remember') == remembered
    original = context('t2')
    assert any('альт' in b['text'] for b in original['blocks'] if b['area'] == 'profile')
    second = event(2, 'Поправка: я играю на виолончели')
    revised = post(path + '/commands', {'op': 'revise', 'area': 'profile',
        'if_version': second['stamp']['version'], 'record_id': remembered['record_id'],
        'write_ref': session['write_ref'], 'fact': {'field': 'music.instrument',
        'kind': 'stated_fact', 'value': 'виолончель'}, 'basis': {'refs': [second['source']]}}, 'revise')
    assert revised['record_id'] == remembered['record_id'] and revised['record_rev'] == 2
    stale = requests.post(base + path + '/turn-inputs', headers=headers,
                          json={'turn_id': 't2', 'packet_id': original['packet_id']}, timeout=20)
    assert stale.status_code == 409, stale.text
    corrected = context('t3')
    profile = [b['text'] for b in corrected['blocks'] if b['area'] == 'profile']
    assert any('виолончель' in text for text in profile) and not any('альт' in text for text in profile)
    post(path + '/commands', {'op': 'forget', 'if_version': corrected['stamp']['version'],
        'area': 'relation', 'target': {'source': second['source']}}, 'forget')
    # The notification worker is deliberately not running at this point.
    # Verify the actual source notice is still pending before asking Profile
    # to revalidate its evidence through Memory.
    with psycopg.connect('') as db:
        notice=db.execute('''SELECT n.delivered_at FROM memory_profile_source_notices n
          JOIN memory_profile_proofs p ON p.dependency_id=n.dependency_id
          WHERE p.app_id=%s AND p.source_id=%s AND n.action='forgotten'
          ORDER BY n.created_at DESC LIMIT 1''',(APP,second['source']['id'])).fetchone()
        assert notice==(None,),notice
    after = context('t4')
    assert not any('виолончель' in b['text'] for b in after['blocks'] if b['area'] == 'profile')
    with psycopg.connect('') as db:
        assert db.execute('''SELECT n.delivered_at FROM memory_profile_source_notices n
          JOIN memory_profile_proofs p ON p.dependency_id=n.dependency_id
          WHERE p.app_id=%s AND p.source_id=%s AND n.action='forgotten'
          ORDER BY n.created_at DESC LIMIT 1''',(APP,second['source']['id'])).fetchone()==(None,)
    print('Compose delegated profile: forgotten source excluded before notice delivery: OK')
    print('Compose Memory ↔ User Profile: delegated fact, correction, stale packet and source revocation: OK')
    if lose_response:
        print('Compose delegated claim: response lost after owner commit; retry recovered original receipt: OK')


def independent_evidence():
    memory = 'http://127.0.0.1:8000/v1'
    profile = 'http://user-profile:8000/v1/users/u'
    headers = {'Authorization': 'Bearer ' + TOKEN}
    def request(method, url, body=None, key=None):
        response = requests.request(method, url, json=body, headers=headers | (
            {'Idempotency-Key': key} if key else {}), timeout=20)
        return response
    def post(path, body, key=None):
        response = request('POST', memory + path, body, key)
        response.raise_for_status()
        return response.json()
    session = post('/sessions', {'client_session': 'independent-evidence', 'select': {
        'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}}, 'independent-open')
    path = '/sessions/' + session['session_id']
    refs = []
    for number in (1, 2):
        name = 'independent-' + str(number)
        event = {'meta': {'event_id': name, 'turn_id': name, 'source_id': name,
            'source_rev': 1, 'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': (
                'Сегодня я играл на фаготе на репетиции.' if number == 1
                else 'На прошлом концерте я выступал с фаготом.')}}
        saved = post(path + '/events', {'write_ref': session['write_ref'],
            'policy_epoch': session['stamp']['policy_epoch'], 'branch_rev': session['stamp']['branch_rev'],
            'event': event}, name)
        refs.append(saved['source'])
    command = {'op': 'remember', 'area': 'profile', 'write_ref': session['write_ref'],
        'fact': {'field': 'music.instrument', 'kind': 'stated_fact', 'value': 'фагот'},
        'basis': {'refs': refs}}
    remembered = post(path + '/commands', command, 'independent-remember')
    def context(turn):
        return post(path + '/context', {'purpose': 'direct_answer', 'turn_id': turn,
            'budget': {'tokens': 1024, 'encoding': 'o200k_base'}})
    initial = context('independent-before')
    assert any('фагот' in b['text'] for b in initial['blocks'] if b['area'] == 'profile'), initial
    post(path + '/commands', {'op': 'forget', 'area': 'profile',
        'if_version': initial['stamp']['version'], 'target': {'source': refs[0]}}, 'independent-forget-source')
    surviving = context('independent-surviving')
    assert any('фагот' in b['text'] for b in surviving['blocks'] if b['area'] == 'profile'), surviving
    post(path + '/commands', {'op': 'forget', 'area': 'profile',
        'if_version': surviving['stamp']['version'], 'target': {'record_id': remembered['record_id']}},
        'independent-forget-claim')
    stale = request('POST', memory + path + '/turn-inputs', {'turn_id': 'independent-surviving',
        'packet_id': surviving['packet_id']})
    assert stale.status_code == 409, (stale.status_code, stale.text)
    after = context('independent-forgotten')
    assert not any('фагот' in b['text'] for b in after['blocks'] if b['area'] == 'profile'), after
    access = request('GET', profile + '/access')
    access.raise_for_status()
    erased = request('POST', profile + '/erasure', {'expected_profile_version': access.json()['profile_version']},
                     'independent-erase')
    erased.raise_for_status()
    replay = request('POST', memory + path + '/commands', command, 'independent-remember')
    assert replay.status_code in (403, 409), (replay.status_code, replay.text)
    final = context('independent-erased')
    assert not any('фагот' in b['text'] for b in final['blocks'] if b['area'] == 'profile'), final
    episodes = post(path + '/recall', {'lookup': {'by_refs': refs}, 'purpose': 'direct_answer'})
    # Forgetting a source through Memory revokes that episode too. Forgetting the
    # claim and erasing the profile do not revoke the other primary episode.
    assert {hit['evidence']['ref']['id'] for hit in episodes['hits']} == {refs[1]['id']}, episodes
    print('Partial AC-14: independent Memory evidence, forgotten claim and profile erasure: OK')


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] in ('memory', 'user-profile'):
        seed(sys.argv[1])
    elif len(sys.argv) > 1 and sys.argv[1] == 'independent':
        independent_evidence()
    else:
        exercise(len(sys.argv) > 1 and sys.argv[1] == 'lost')
