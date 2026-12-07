"""Exercise staged index cutover on a running disposable three-service installation."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time

import psycopg
import requests

from services.common.register import register
from services.memory.embedding_coverage import coverage
from services.memory.embedding_cutover import promote
from services.memory.register_contact import register_contact

APPS = (os.getenv('CUTOVER_APP_A', 'cutover-one'), os.getenv('CUTOVER_APP_B', 'cutover-two'))
BASE = 'http://127.0.0.1:8000/v1'
PERMISSIONS = ['session.open', 'event.write', 'memory.write_explicit', 'memory.search', 'owner.manage']
CONFIG = {'memory_mode': 'standard', 'embeddings': {'enabled': True,
          'model_revision': 'minilm', 'dimensions': 384}}


def registration(app, revision, config):
    return {'app_id': app, 'config_revision': revision, 'config': config, 'tenants': ['studio'],
            'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                           'permissions': PERMISSIONS, 'tenants': ['studio']}}


def post(app, path, body, key=None):
    headers = {'Authorization': 'Bearer ' + app}
    if key:
        headers['Idempotency-Key'] = key
    response = requests.post(BASE + path, headers=headers, json=body, timeout=40)
    assert response.status_code == 200, (response.status_code, response.text)
    return response.json()


with psycopg.connect('', autocommit=True) as db:
    sessions = {}
    for app in APPS:
        register(db, registration(app, 1, CONFIG))
        register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
            'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
            'speakers': [{'role': 'user', 'id': 'u'}]})
        sessions[app] = post(app, '/sessions', {'client_session': 'same', 'select': {'user': 'u',
            'persona': 'p', 'channel': 'web', 'audience': 'private'}}, 'open')
    a, b = APPS
    session = sessions[a]
    path = '/sessions/' + session['session_id']
    now = datetime.now(timezone.utc).isoformat()

    def event(revision, text):
        return {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'event-' + str(revision),
            'source_id': 'same-event', 'source_rev': revision, 'turn_id': 'turn', 'speaker': 'u', 'role': 'user',
            'origin': 'conversation', 'at': now, 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': text}}}

    original = post(a, path + '/events', event(1, 'Я занимаюсь керамикой'), 'event-1')
    cutoff = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()

    def remember(app, name, text):
        current = sessions[app]
        return post(app, '/sessions/' + current['session_id'] + '/commands', {'op': 'remember',
            'area': 'relation', 'write_ref': current['write_ref'], 'fact': {'field': name,
            'kind': 'stated_fact', 'value': text}, 'basis': {'inline': {'id': name, 'rev': 1,
            'speaker': 'u', 'origin': 'form', 'at': now, 'modality': 'text', 'text': text}}}, name)

    survivor = remember(a, 'instrument', 'Я учусь играть на альте')
    removed = remember(a, 'removed', 'Мне нравятся красные шляпы')
    foreign = remember(b, 'instrument', 'Я учусь играть на виолончели')
    staged = CONFIG | {'embeddings': CONFIG['embeddings'] | {'staged': {
        'model_revision': 'minilm-next', 'dimensions': 384}}}
    register(db, registration(a, 2, staged))

    def wait_coverage(expected):
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            report = coverage(db, a)
            if report['complete_at_observation'] and report['eligible'] == expected:
                return report
            time.sleep(1)
        raise AssertionError(('staged index not complete', report))

    wait_coverage(3)
    corrected = post(a, path + '/events', event(2, 'Я занимаюсь гончарным делом'), 'event-2')
    forgotten = post(a, path + '/commands', {'op': 'forget', 'area': 'relation',
        'if_version': corrected['stamp']['version'], 'target': {'source': removed['source']}}, 'forget')
    assert forgotten['stamp']['version'] > corrected['stamp']['version']
    wait_coverage(2)

    def check():
        def recall(lookup, **extra):
            return post(a, path + '/recall', {'purpose': 'direct_answer', 'lookup': lookup} | extra)['hits']
        assert not recall({'by_refs': [removed['source']]})
        assert all(hit['evidence']['ref']['id'] != removed['source']['id']
                   for hit in recall({'query': 'Что мне нравилось носить?'}))
        assert not recall({'by_refs': [foreign['source']]})
        current = recall({'by_refs': [corrected['source']]})
        assert [hit['text'] for hit in current] == ['Я занимаюсь гончарным делом'], current
        previous = recall({'query': 'керамикой'}, view={'mode': 'known', 'known_at': cutoff})
        assert [hit['text'] for hit in previous if hit['evidence']['ref']['id'] == original['source']['id']] == [
            'Я занимаюсь керамикой'], previous
        assert post(a, path + '/events', event(1, 'Я занимаюсь керамикой'), 'event-1') == original
        semantic = recall({'query': 'Какой струнный инструмент я изучаю?'})
        found = {hit['evidence']['ref']['id'] for hit in semantic}
        assert survivor['source']['id'] in found and foreign['source']['id'] not in found, semantic

    check()
    switched = promote(db, a, 2)
    assert switched['active']['model_revision'] == 'minilm-next'
    check()
    rolled = promote(db, a, switched['config_revision'])
    assert rolled['active']['model_revision'] == 'minilm'
    check()
    assert db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s', (b,)).fetchone() == (1, CONFIG)
    Path('/tmp/companion-shared-cutover-memory.json').write_text(json.dumps({
        'app': a, 'path': path, 'cutoff': cutoff, 'original': original['source'],
        'corrected': corrected['source'], 'removed': removed['source'],
        'survivor': survivor['source'], 'foreign': foreign['source']}), encoding='utf-8')
    print('Same-install semantic adapter cutover and rollback preserve corrections, revocations and isolation: OK')
