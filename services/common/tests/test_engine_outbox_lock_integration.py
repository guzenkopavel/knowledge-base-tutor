"""Verify a locked outbox row is not evidence of a missing engine intent."""
from datetime import datetime, timezone
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.engine_queue import register_outbox
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class OutboxLockTest(unittest.TestCase):
    def test_locked_outbox_can_appear_empty_before_concurrent_commit(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app = 'outbox-lock-race'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': app, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'event.write'], 'tenants': ['studio']}})
            register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'open'}
        response = client.post('/v1/sessions', headers=headers, json={'client_session': 'same',
            'select': {'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}})
        self.assertEqual(response.status_code, 200, response.text)
        session = response.json()
        event = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e', 'turn_id': 't',
            'source_id': 's', 'source_rev': 1, 'speaker': 'u', 'role': 'user', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'проверка очереди'}}}
        response = client.post('/v1/sessions/' + session['session_id'] + '/events', json=event,
                               headers=headers | {'Idempotency-Key': 'event'})
        self.assertEqual(response.status_code, 200, response.text)
        source = response.json()['source']['id']
        with psycopg.connect(dsn) as claimant, psycopg.connect(dsn, autocommit=True) as observer:
            locked = claimant.execute('''SELECT outbox_id FROM memory_outbox
              WHERE app_id=%s AND payload->>'source_id'=%s FOR UPDATE''', (app, source)).fetchone()
            self.assertIsNotNone(locked)
            register_outbox(observer)
            self.assertIsNone(observer.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',
                                               (source,)).fetchone())
            claimant.rollback()
            register_outbox(observer)
            job = observer.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',
                                   (source,)).fetchone()[0]
        # The shared Compose cutover holds unrelated jobs to keep retain
        # workers away. A full UPDATE lock also blocks the foreign-key check
        # for an embedding task, whereas NO KEY UPDATE does not.
        with psycopg.connect(dsn) as blocker, psycopg.connect(dsn) as scheduler:
            blocker.execute('SELECT 1 FROM memory_engine_jobs WHERE job_id=%s FOR UPDATE', (job,))
            scheduler.execute("SET LOCAL lock_timeout='250ms'")
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                scheduler.execute("INSERT INTO memory_embedding_tasks(job_id,model_revision,dimensions) VALUES (%s,'lock-test',3)", (job,))
            scheduler.rollback()
            blocker.rollback()
            blocker.execute('SELECT 1 FROM memory_engine_jobs WHERE job_id=%s FOR NO KEY UPDATE', (job,))
            scheduler.execute("SET LOCAL lock_timeout='250ms'")
            self.assertIsNone(scheduler.execute('SELECT job_id FROM memory_engine_jobs WHERE job_id=%s FOR UPDATE SKIP LOCKED', (job,)).fetchone())
            scheduler.execute("INSERT INTO memory_embedding_tasks(job_id,model_revision,dimensions) VALUES (%s,'lock-test',3)", (job,))
            scheduler.commit()
