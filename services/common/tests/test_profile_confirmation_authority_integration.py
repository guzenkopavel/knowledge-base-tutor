"""Memory's durable ordering point for explicit Profile confirmations."""
from datetime import datetime, timezone
import hashlib
import os
from queue import Queue
from threading import Thread
from time import sleep
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ConfirmationAuthorityTest(unittest.TestCase):
    def test_receipt_is_serialized_with_revocation_and_is_idempotent(self):
        import psycopg
        from services.memory.profile_evidence import issue
        from services.memory.profile_confirmation import check_ingest
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app = 'confirmation-ordering'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': app, 'config_revision': 1,
                'config': {'memory_mode': 'standard', 'profile_evidence': {'enabled': True}}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'profile',
                    'permissions': ['session.open', 'event.write', 'profile.evidence', 'profile.confirm_evidence'],
                    'tenants': ['studio']}})
            register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'profile', 'user': 'u',
                'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + app, 'X-Expected-App': app, 'X-Expected-Tenant': 'studio'}
        opened = client.post('/v1/sessions', headers=headers | {'Idempotency-Key': 'open'}, json={
            'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web',
                                                 'audience': 'private'}}).json()
        event = client.post('/v1/sessions/' + opened['session_id'] + '/events',
            headers=headers | {'Idempotency-Key': 'message'}, json={'write_ref': opened['write_ref'],
            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
            'event': {'meta': {'event_id': 'e', 'turn_id': 't', 'source_id': 's', 'source_rev': 1,
                'role': 'user', 'speaker': 'u', 'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(),
                'modality': 'text'}, 'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}})
        self.assertEqual(event.status_code, 200, event.text)
        source = event.json()['source']['id']
        fact = {'field': 'music.instrument', 'value': 'альт', 'kind': 'hypothesis'}
        with psycopg.connect(dsn) as db:
            proof = issue(db, app, 'studio', 'u', source, 1, fact, {})['proof']
        request = {'user': 'u', 'intent_id': 'i1', 'claim_id': 'c1', 'claim_revision': 1,
                   'profile_version': 2, 'fact': fact, 'qualifier': {}, 'proofs': [proof]}
        path = '/v1/internal/evidence/confirm'
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE credentials SET permissions=array_remove(permissions,'profile.confirm_evidence') WHERE app_id=%s", (app,))
        self.assertEqual(client.post(path, headers=headers, json=request).status_code, 403)
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE credentials SET permissions=array_append(permissions,'profile.confirm_evidence') WHERE app_id=%s", (app,))
        pending, outcomes = Queue(), Queue()
        def revoke():
            try:
                with psycopg.connect(dsn) as db:
                    pending.put(db.info.backend_pid)
                    db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s', (source,))
                outcomes.put(None)
            except Exception as exc:
                outcomes.put(exc)
        worker = None
        def checked(*args, **kwargs):
            nonlocal worker
            result = check_ingest(*args, **kwargs)
            self.assertTrue(result['eligible'])
            worker = Thread(target=revoke, daemon=True)
            worker.start()
            pid = pending.get(timeout=5)
            with psycopg.connect(dsn) as monitor:
                for _ in range(100):
                    if monitor.execute('SELECT cardinality(pg_blocking_pids(%s))', (pid,)).fetchone()[0]:
                        break
                    sleep(0.02)
                else:
                    self.fail('revocation did not wait for confirmation')
            return result
        with patch('services.memory.profile_confirmation.check_ingest', side_effect=checked):
            first = client.post(path, headers=headers, json=request)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), {'confirmed': True})
        worker.join(timeout=5)
        self.assertFalse(worker.is_alive())
        self.assertIsNone(outcomes.get(timeout=1))
        self.assertEqual(client.post(path, headers=headers, json=request).json(), {'confirmed': True})
        self.assertEqual(client.post(path, headers=headers, json=request | {'intent_id': 'i2'}).json(), {'confirmed': False})
        self.assertEqual(client.post(path, headers=headers, json=request | {'profile_version': 3}).status_code, 409)
        self.assertEqual(client.post(path, headers=headers | {'X-Expected-App': 'other'}, json=request).status_code, 403)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_confirmation_receipts WHERE app_id=%s',
                                        (app,)).fetchone()[0], 1)
        # A second application can use the same local identifiers and intent
        # without observing or replaying the first application's receipt.
        other = 'confirmation-ordering-b'
        with psycopg.connect(dsn) as db:
            register(db, {'app_id': other, 'config_revision': 1,
                'config': {'memory_mode': 'standard', 'profile_evidence': {'enabled': True}}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(other.encode()).hexdigest(), 'principal': 'profile',
                    'permissions': ['session.open', 'event.write', 'profile.evidence', 'profile.confirm_evidence'],
                    'tenants': ['studio']}})
            register_contact(db, {'app_id': other, 'tenant': 'studio', 'principal': 'profile', 'user': 'u',
                'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}]})
        other_headers = {'Authorization': 'Bearer ' + other, 'X-Expected-App': other, 'X-Expected-Tenant': 'studio'}
        self.assertEqual(client.post(path, headers=other_headers, json=request).json(), {'confirmed': False})
        opened2 = client.post('/v1/sessions', headers=other_headers | {'Idempotency-Key': 'open'}, json={
            'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web',
                                                 'audience': 'private'}}).json()
        event2 = client.post('/v1/sessions/' + opened2['session_id'] + '/events',
            headers=other_headers | {'Idempotency-Key': 'message'}, json={'write_ref': opened2['write_ref'],
            'policy_epoch': opened2['stamp']['policy_epoch'], 'branch_rev': opened2['stamp']['branch_rev'],
            'event': {'meta': {'event_id': 'e', 'turn_id': 't', 'source_id': 's', 'source_rev': 1,
                'role': 'user', 'speaker': 'u', 'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(),
                'modality': 'text'}, 'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}})
        self.assertEqual(event2.status_code, 200, event2.text)
        with psycopg.connect(dsn) as db:
            proof2 = issue(db, other, 'studio', 'u', event2.json()['source']['id'], 1, fact, {})['proof']
        result2 = client.post(path, headers=other_headers, json=request | {'proofs': [proof2]})
        self.assertEqual(result2.status_code, 200, result2.text)
        self.assertEqual(result2.json(), {'confirmed': True})
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_confirmation_receipts WHERE app_id=%s',
                                        (other,)).fetchone()[0], 1)
