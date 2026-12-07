"""Real Hindsight, controlled embeddings: correction and source deletion during retain."""
from datetime import datetime, timezone
from hashlib import sha256
import os
import time
from uuid import uuid4

import psycopg
import requests
from services.common.register import register
from services.memory.register_contact import register_contact
from services.memory.engine_queue import register_outbox
from services.memory.engine_worker import run_once
from services.memory.hindsight import Hindsight

app = 'fence-correction-' + uuid4().hex[:12]
base = 'http://127.0.0.1:8000/v1'
control = 'http://hindsight:19999/__control/'
engine = Hindsight('http://hindsight:8888')
now = datetime.now(timezone.utc).isoformat()
target_kind = os.environ.get('INFLIGHT_FORGET_TARGET', 'source')
if target_kind not in ('source','record'):
    raise ValueError('invalid forget target')


def post(path, body, key):
    result = requests.post(base + path, json=body, timeout=30, headers={
        'Authorization': 'Bearer ' + app, 'Idempotency-Key': key})
    result.raise_for_status()
    return result.json()


def source(name, text):
    return {'inline': {'id': name, 'rev': 1, 'speaker': 'u', 'origin': 'form',
                       'at': now, 'modality': 'text', 'text': text}}


def context(path, key, version):
    return post(path + '/context', {'purpose': 'direct_answer',
        'query': 'Что известно об instrument?', 'budget': {'tokens': 1024, 'encoding': 'o200k_base'}, 'min_version': version}, key)


with psycopg.connect('', autocommit=True) as db:
    with db.transaction():
        register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
            'config': {'memory_mode': 'standard', 'max_jobs': 1},
            'credential': {'sha256': sha256(app.encode()).hexdigest(), 'principal': 'backend',
                'permissions': ['session.open', 'memory.context', 'memory.write_explicit', 'owner.manage'],
                'tenants': ['studio']}})
        register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
            'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
            'speakers': [{'role': 'user', 'id': 'u'}]})
    session = post('/sessions', {'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p',
        'channel': 'web', 'audience': 'private'}}, 'open')
    path = '/sessions/' + session['session_id']
    old = post(path + '/commands', {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
        'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'old-violin'},
        'basis': source('old', 'My instrument is old-violin')}, 'old')
    while register_outbox(db):
        pass
    job, bank, document, operation = db.execute('''SELECT job_id,bank_id,document_id,operation_id
        FROM memory_engine_jobs WHERE app_id=%s AND source_id=%s''', (app, old['source']['id'])).fetchone()
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s", (job,))
    engine._request('PUT', '/' + bank, {})
    engine._request('PATCH', '/' + bank + '/config', {'updates': {'retain_extraction_mode': 'chunks',
                                                                   'enable_auto_consolidation': False}})
    requests.post(control + 'hold', timeout=10).raise_for_status()
    try:
        assert run_once(db, engine)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            state = engine.operation(bank, operation)
            if requests.get(control + 'status', timeout=10).json()['started'] and state in ('pending', 'processing'):
                break
            assert state not in ('failed', 'cancelled', 'completed'), state
            time.sleep(.2)
        else:
            raise AssertionError('retain did not enter the controlled embedding gate')
        corrected = post(path + '/commands', {'op': 'revise', 'area': 'relation',
            'write_ref': session['write_ref'], 'if_version': old['stamp']['version'], 'record_id': old['record_id'],
            'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'new-viola'},
            'basis': source('corrected', 'My instrument is new-viola')}, 'correct')
        immediate = context(path, 'immediate', corrected['stamp']['version'])
        assert 'new-viola' in immediate['rendered'], immediate
        version = corrected['stamp']['version']
        if target_kind == 'record':
            independent = post(path + '/commands', {'op':'remember','area':'relation','write_ref':session['write_ref'],
                'fact':{'field':'instrument_other','kind':'stated_fact','value':'independent-cello'},
                'basis':source('independent','My instrument is independent-cello')}, 'independent')
            version = independent['stamp']['version']
        target = {'source':old['source']} if target_kind == 'source' else {'record_id':old['record_id']}
        forgotten = post(path + '/commands', {'op': 'forget', 'area': 'relation',
            'if_version': version, 'target': target}, 'forget-old')
        def check_visible(value):
            assert 'old-violin' not in value['rendered'], value
            if target_kind == 'source':
                assert 'new-viola' in value['rendered'], value
            else:
                assert 'new-viola' not in value['rendered'] and 'independent-cello' in value['rendered'], value
        before = context(path, 'before-release', forgotten['stamp']['version'])
        check_visible(before)
        # Recovery must not acknowledge cleanup while Hindsight is still
        # processing the retained data. Force a genuine worker poll before
        # allowing the controlled embedding call to return.
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s', (job,))
        assert run_once(db, engine)
        held_status = db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s', (job,)).fetchone()[0]
        held_operation = engine.operation(bank, operation)
        assert held_status in ('polling','retiring'), held_status
        assert held_operation in ('pending','processing'), held_operation
        still_hidden = context(path, 'while-retain-active', forgotten['stamp']['version'])
        check_visible(still_hidden)
    finally:
        requests.post(control + 'release', timeout=10).raise_for_status()
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s', (job,))
        run_once(db, engine)
        status = db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s', (job,)).fetchone()[0]
        if status == 'cleaned':
            break
        time.sleep(.2)
    else:
        raise AssertionError('revoked source was not cleaned: ' + status)
    assert document not in engine.recall_document_ids(bank, 'old-violin')
    after = context(path, 'after-release', forgotten['stamp']['version'])
    check_visible(after)
    print('real Hindsight: correction immediate and forgotten ' + target_kind + ' absent during and after in-flight retain')
