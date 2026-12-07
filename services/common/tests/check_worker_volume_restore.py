"""Recover an interrupted retain after revocation and a cold cluster restore."""
from datetime import datetime, timezone
from uuid import uuid4
import json
import os
import sys
import time

import psycopg
import requests

from services.memory.engine_queue import register_outbox
from services.memory.engine_worker import _claim
from services.memory.hindsight import Hindsight

root = 'http://127.0.0.1:8000/v1'
headers = {'Authorization': 'Bearer bootstrap-a'}
engine = Hindsight('http://hindsight:8888')

def post(path, body, key=None):
    response = requests.post(root + path, json=body, headers=headers | (
        {'Idempotency-Key': key} if key else {}), timeout=30)
    response.raise_for_status()
    return response.json()

if sys.argv[1] == 'create':
    opened = post('/sessions', {'client_session': 'restore-worker', 'select': {'user': 'u7', 'persona': 'mira',
        'channel': 'web', 'audience': 'private'}}, 'restore-worker-open')
    path = '/sessions/' + opened['session_id']
    fact = post(path + '/commands', {'op': 'remember', 'area': 'relation', 'write_ref': opened['write_ref'],
        'fact': {'field': 'restore-worker', 'kind': 'stated_fact', 'value': 'restore-worker-revoked'},
        'basis': {'inline': {'id': 'restore-worker-source', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
        'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text', 'text': 'restore-worker-revoked'}}},
        'restore-worker-write')
    with psycopg.connect('', autocommit=True) as db:
        while register_outbox(db):
            pass
        job, bank, document, operation = db.execute('''SELECT job_id,bank_id,document_id,operation_id
          FROM memory_engine_jobs WHERE source_id=%s''', (fact['source']['id'],)).fetchone()
        db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s", (job,))
        db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s', (job,))
        selected = _claim(db)
        assert selected[0] == job and selected[2] == 'submit', selected
        # The worker's intent has committed, but the worker dies before it
        # persists the result of a request already accepted by Hindsight.
        assert engine.operation(bank, operation) == 'not_found'
        base = 'http://hindsight:8888/v1/default/banks/' + bank
        requests.put(base, json={}, timeout=20).raise_for_status()
        requests.patch(base + '/config', json={'updates': {'retain_extraction_mode': 'chunks',
            'enable_auto_consolidation': False}}, timeout=20).raise_for_status()
        engine.submit(bank, document, operation, 'restore-worker-revoked')
        for _ in range(120):
            outcome = engine.operation(bank, operation)
            if outcome == 'completed':
                break
            if outcome in ('failed', 'cancelled'):
                raise AssertionError(('retain failed', outcome))
            time.sleep(1)
        else:
            raise AssertionError(('retain did not complete', outcome))
        assert document in engine.recall_document_ids(bank, 'restore-worker-revoked')
        revoked_started = time.time()
        forgotten = post(path + '/commands', {'op': 'forget', 'area': 'relation',
            'if_version': fact['stamp']['version'], 'target': {'source': fact['source']}}, 'restore-worker-forget')
        db.execute("UPDATE memory_engine_jobs SET lease_until=clock_timestamp()-interval '1 second', next_attempt=clock_timestamp() WHERE job_id=%s", (job,))
    print(json.dumps({'job': str(job), 'bank': bank, 'document': document, 'operation': str(operation),
                      'path': path, 'version': forgotten['stamp']['version'], 'revoked_started': revoked_started}))
elif sys.argv[1] == 'inspect':
    state = json.loads(os.environ['RESTORE_WORKER_STATE'])
    with psycopg.connect('', autocommit=True) as db:
        assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s', (state['job'],)).fetchone() == ('submitting',)
elif sys.argv[1] == 'verify':
    state = json.loads(os.environ['RESTORE_WORKER_STATE'])
    with psycopg.connect('', autocommit=True) as db:
        for _ in range(180):
            status = db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s', (state['job'],)).fetchone()
            if status == ('cleaned',):
                break
            time.sleep(1)
        else:
            raise AssertionError(('worker did not clean restored job', status))
    elapsed = time.time() - state['revoked_started']
    assert elapsed >= 0
    print('Cold restore: observed revoke-to-cleanup seconds:', round(elapsed, 3), flush=True)
    with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as db:
        assert db.execute('''SELECT retired_at IS NOT NULL FROM companion_retired_documents
          WHERE bank_id=%s AND document_id=%s''', (state['bank'], state['document'])).fetchone() == (True,)
    assert state['document'] not in engine.recall_document_ids(state['bank'], 'restore-worker-revoked')
    try:
        engine.submit(state['bank'], state['document'], str(uuid4()), 'restore-worker-revoked')
    except requests.HTTPError as error:
        assert error.response.status_code >= 400
    else:
        raise AssertionError('late retain bypassed restored document fence')
    result = post(state['path'] + '/context', {'purpose': 'direct_answer', 'query': 'restore-worker-revoked',
        'budget': {'tokens': 512, 'encoding': 'o200k_base'}, 'min_version': state['version']})
    assert 'restore-worker-revoked' not in result['rendered'], result
    print('Worker restored: revoked interrupted retain fenced and cleaned, late submit rejected: OK')
else:
    raise ValueError(sys.argv[1])
