"""Concurrent extraction must serialize per profile owner, not per persona."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import os
from threading import Barrier
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.tests.engine_fixtures import pin_published
from services.memory.engine_queue import register_outbox
from services.memory.engine_window_worker import enqueue_window
from services.memory.engine_windows import capture_window
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileSubjectSerializationTest(unittest.TestCase):
    def test_workers_serialize_all_personas_for_the_same_profile(self):
        import psycopg
        from services.memory import profile_extraction_worker as worker

        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        scopes = [('serial-a', 'u', 'p1'), ('serial-a', 'u', 'p2'),
                  ('serial-a', 'other', 'p1'), ('serial-b', 'u', 'p1')]
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app in ('serial-a', 'serial-b'):
                register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
                    'config': {'memory_mode': 'standard', 'max_jobs': 10, 'profile_integration': True,
                        'profile_evidence': {'enabled': True}, 'profile_extraction': {'enabled': True}},
                    'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                        'tenants': ['studio'], 'permissions': ['session.open', 'event.write']}})
            for app, user, persona in scopes:
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': user,
                    'persona': persona, 'relation': 'r-' + user + '-' + persona, 'channel': 'web',
                    'audience': 'private', 'speakers': [{'role': 'user', 'id': user}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        for app, user, persona in scopes:
            suffix = user + '-' + persona
            headers = {'Authorization': 'Bearer ' + app, 'Idempotency-Key': 'open-' + suffix}
            opened = client.post('/v1/sessions', headers=headers, json={'client_session': 's-' + suffix,
                'select': {'user': user, 'persona': persona, 'channel': 'web', 'audience': 'private'}})
            self.assertEqual(opened.status_code, 200, opened.text)
            session = opened.json()
            event = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e-' + suffix,
                    'turn_id': 't-' + suffix, 'source_id': 's-' + suffix, 'source_rev': 1, 'speaker': user,
                    'role': 'user', 'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(),
                    'modality': 'text'}, 'data': {'kind': 'message', 'stage': 'final_input', 'text': 'тест'}}}
            saved = client.post('/v1/sessions/' + session['session_id'] + '/events', json=event,
                                headers=headers | {'Idempotency-Key': 'event-' + suffix})
            self.assertEqual(saved.status_code, 200, saved.text)
        with psycopg.connect(dsn, autocommit=True) as db:
            while register_outbox(db): pass
            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=ANY(%s)",
                       (['serial-a', 'serial-b'],))
            pin_published(db)
            windows = {}
            for app, user, persona in scopes:
                bank = db.execute('''SELECT bank_id FROM memory_engine_jobs WHERE
                  (app_id,tenant_id,user_id,persona_id)=(%s,'studio',%s,%s)''', (app, user, persona)).fetchone()[0]
                with db.transaction():
                    window = capture_window(db, (app, 'studio', user, persona), bank)
                    self.assertTrue(enqueue_window(db, window))
                    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (window,))
                windows[(app, user, persona)] = window
            while worker.schedule(db): pass
            start = Barrier(6)
            def claim():
                with psycopg.connect(dsn, autocommit=True) as connection:
                    start.wait(timeout=10)
                    return worker._claim(connection)
            with ThreadPoolExecutor(max_workers=6) as pool:
                claims = list(pool.map(lambda _: claim(), range(6)))
            for _ in range(6):
                result = worker._claim(db)
                if result: claims.append(result)
            selected = {item[0] for item in claims if item}
            same_user = {windows[('serial-a', 'u', 'p1')], windows[('serial-a', 'u', 'p2')]}
            self.assertEqual(len(selected & same_user), 1)
            self.assertIn(windows[('serial-a', 'other', 'p1')], selected)
            self.assertIn(windows[('serial-b', 'u', 'p1')], selected)
            first = (selected & same_user).pop()
            waiting = (same_user - {first}).pop()
            db.execute("""UPDATE memory_profile_extraction_jobs SET status='delivering',lease_id=NULL,lease_until=NULL,
                          next_attempt=clock_timestamp()+interval '5 minutes' WHERE window_id=%s""", (first,))
            # A network-unknown delivery waiting for retry must not let the
            # next persona pin a competing profile version.
            self.assertIsNone(worker._claim(db))
            db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp() WHERE window_id=%s", (first,))
            delivery = worker._claim(db)
            self.assertIsNotNone(delivery)
            self.assertEqual((delivery[0], delivery[2]), (first, 'delivering'))
            self.assertIsNone(worker._claim(db))
            # A crashed delivery is resumed before the next persona gets an
            # owner version; its original intent remains the only one active.
            db.execute("UPDATE memory_profile_extraction_jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE window_id=%s", (first,))
            resumed = worker._claim(db)
            self.assertIsNotNone(resumed)
            self.assertEqual((resumed[0], resumed[2]), (first, 'delivering'))
            self.assertNotEqual(resumed[1], delivery[1])
            self.assertIsNone(worker._claim(db))
            db.execute("UPDATE memory_profile_extraction_jobs SET status='done',lease_id=NULL,lease_until=NULL WHERE window_id=%s", (first,))
            next_claim = worker._claim(db)
            self.assertIsNotNone(next_claim)
            self.assertEqual(next_claim[0], waiting)
            db.execute("UPDATE memory_profile_extraction_jobs SET status='done',lease_id=NULL,lease_until=NULL WHERE window_id=ANY(%s)",
                       (list(windows.values()),))
