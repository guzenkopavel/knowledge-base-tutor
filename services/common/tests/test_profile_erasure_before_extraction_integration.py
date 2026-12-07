"""Reproduce erasure between scheduling and initial owner-version capture."""
import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

import requests
import uvicorn

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.common.tests.engine_fixtures import pin_published
from services.memory.engine_queue import register_outbox
from services.memory.engine_window_worker import enqueue_window
from services.memory.engine_windows import capture_window
from services.memory.register_contact import register_contact
from services.user_profile.publish_dictionary import publish_dictionary


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ErasureBeforeExtractionTest(unittest.TestCase):
    def test_old_scheduled_window_does_not_repopulate_erased_profile(self):
        import psycopg
        from services.memory import profile_extraction_worker as worker
        port = os.environ['TEST_PG_PORT']
        memory_dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        profile_dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        app = 'erasure-before-extract'
        token = {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend', 'tenants': ['studio']}
        with psycopg.connect(memory_dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
                'config': {'memory_mode': 'standard', 'profile_integration': True,
                    'profile_evidence': {'enabled': True}, 'profile_extraction': {'enabled': True}},
                'credential': token | {'permissions': ['session.open', 'event.write', 'profile.evidence']}})
            register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}]})
        with psycopg.connect(profile_dsn) as db:
            migrate(db, 'user-profile')
            register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'], 'config': {},
                'credential': token | {'permissions': ['profile.write', 'profile.manage', 'profile.delegate',
                                                       'profile.dictionary', 'profile.erase']}})
            register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u'})
            publish_dictionary(db, {'app_id': app, 'expected_revision': 1, 'fields': [
                {'field': 'music.instrument', 'value_type': 'string', 'allowed_values': [],
                 'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': True}]})
        applications = []
        for service, dsn in (('memory', memory_dsn), ('user-profile', profile_dsn)):
            with patch.dict(os.environ, {'COMPANION_SERVICE': service, 'DATABASE_URL': dsn}):
                applications.append(create_app())
        servers = []
        try:
            for application in applications:
                sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(10)
                server = uvicorn.Server(uvicorn.Config(application, log_level='error'))
                thread = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True); thread.start()
                servers.append((server, thread, sock))
            for server, _, _ in servers:
                for _ in range(100):
                    if server.started: break
                    time.sleep(.02)
                self.assertTrue(server.started)
            memory_url, profile_url = [f'http://127.0.0.1:{s.getsockname()[1]}' for _, _, s in servers]
            headers = {'Authorization': 'Bearer ' + app}
            with tempfile.TemporaryDirectory() as tmp:
                routes = Path(tmp) / 'routes.json'; routes.write_text(json.dumps({app: {'studio': app}}))
                env = {'MEMORY_API_URL': memory_url, 'USER_PROFILE_API_URL': profile_url,
                       'PROFILE_MEMORY_ROUTES_FILE': str(routes), 'MEMORY_PROFILE_ROUTES_FILE': str(routes)}
                with patch.dict(os.environ, env):
                    opened = requests.post(memory_url + '/v1/sessions', headers=headers | {'Idempotency-Key': 'open'},
                        json={'client_session': 'c', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web',
                                                                  'audience': 'private'}}, timeout=10)
                    self.assertEqual(opened.status_code, 200, opened.text)
                    session = opened.json()
                    event = requests.post(memory_url + '/v1/sessions/' + session['session_id'] + '/events',
                        headers=headers | {'Idempotency-Key': 'event'}, json={
                        'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                        'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e',
                        'turn_id': 't', 'source_id': 's', 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                        'origin': 'conversation', 'at': '2026-01-01T00:00:00Z', 'modality': 'text'},
                        'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}, timeout=10)
                    self.assertEqual(event.status_code, 200, event.text)
                    class Engine:
                        def profile_proposals(self, bank, sources, fields):
                            return [{'source': sources[0]['id'], 'field': 'music.instrument', 'value': 'альте'}]
                        def verify_profile_hypotheses(self, bank, sources, proposals): return {0}
                    with psycopg.connect(memory_dsn, autocommit=True) as db:
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s", (app,))
                        pin_published(db)
                        bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s', (app,)).fetchone()[0]
                        with db.transaction():
                            window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
                            self.assertTrue(enqueue_window(db, window))
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (window,))
                        self.assertTrue(worker.schedule(db))
                        self.assertEqual(db.execute('''SELECT owner_version FROM memory_source_profile_baselines
                          WHERE source_id=%s AND source_rev=1''', (event.json()['source']['id'],)).fetchone(), (0,))
                        from services.memory.profile_source_baseline import before_event
                        from services.memory.profile_mutation_client import MutationUnavailable
                        identity = applications[0].state.credential_registry.authenticate('Bearer '+app)
                        marker = {'meta': {'role': 'user'}, 'data': {'kind': 'message', 'stage': 'final_input'}}
                        with patch('services.memory.profile_source_baseline.version',side_effect=MutationUnavailable()):
                            self.assertEqual(before_event(db,identity,session['session_id'],marker),
                                             (app,'studio','u',1,0))
                        self.assertEqual(db.execute('SELECT owner_version FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                    (window,)).fetchone(), (None,))
                        erased = requests.post(profile_url + '/v1/users/u/erasure',
                            headers=headers | {'Idempotency-Key': 'erase'}, json={'expected_profile_version': 0}, timeout=10)
                        self.assertEqual(erased.status_code, 200, erased.text)
                        # A stale cache is never an assertion that the owner
                        # did not erase: the worker still certifies it there.
                        with patch('services.memory.profile_source_baseline.version',side_effect=MutationUnavailable()):
                            self.assertEqual(before_event(db,identity,session['session_id'],marker)[-1],0)
                        for _ in range(4): worker.run_once(db, Engine())
                        with psycopg.connect(profile_dsn) as owner:
                            count = owner.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s', (app,)).fetchone()[0]
                        self.assertEqual(count, 0, 'pre-erasure extraction restored a profile claim')
                        self.assertEqual(db.execute('''SELECT reason FROM memory_profile_extraction_exclusions
                          WHERE window_id=%s AND source_id=%s''', (window,event.json()['source']['id'])).fetchone(),
                          ('owner_version_changed',))
                        from services.memory.operations_status import observe
                        observations = observe(db,app)['queues']
                        self.assertTrue(any(item['kind']=='profile_extraction_exclusion'
                            and item['status']=='owner_version_changed' and item['count']==1 for item in observations))
                        offline_body = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'offline',
                            'turn_id': 'offline', 'source_id': 'offline', 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                            'origin': 'conversation', 'at': '2026-01-02T00:00:00Z', 'modality': 'text'},
                            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}
                        with patch('services.memory.profile_source_baseline.version',side_effect=MutationUnavailable()):
                            offline = requests.post(memory_url + '/v1/sessions/' + session['session_id'] + '/events',
                                headers=headers | {'Idempotency-Key': 'offline'},json=offline_body,timeout=10)
                        self.assertEqual(offline.status_code,200,offline.text)
                        offline_source = offline.json()['source']['id']
                        self.assertEqual(db.execute('''SELECT owner_version FROM memory_source_profile_baselines
                          WHERE source_id=%s AND source_rev=1''',(offline_source,)).fetchone(),(0,))
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s",(offline_source,))
                        pin_published(db)
                        with db.transaction():
                            offline_window = capture_window(db,(app,'studio','u','p'),bank,limit=1,minimum=1,unassigned=True)
                            self.assertTrue(enqueue_window(db,offline_window))
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(offline_window,))
                        for _ in range(4): worker.run_once(db,Engine())
                        self.assertEqual(db.execute('''SELECT reason FROM memory_profile_extraction_exclusions
                          WHERE window_id=%s AND source_id=%s''',(offline_window,offline_source)).fetchone(),
                          ('owner_version_changed',))
                        with psycopg.connect(profile_dsn) as owner:
                            self.assertEqual(owner.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s',
                                                           (app,)).fetchone()[0],0)
                        fresh = requests.post(memory_url + '/v1/sessions/' + session['session_id'] + '/events',
                            headers=headers | {'Idempotency-Key': 'fresh'}, json={
                            'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e2',
                            'turn_id': 't2', 'source_id': 's2', 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                            'origin': 'conversation', 'at': '2026-01-02T00:00:00Z', 'modality': 'text'},
                            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}, timeout=10)
                        self.assertEqual(fresh.status_code, 200, fresh.text)
                        self.assertEqual(db.execute('''SELECT owner_version FROM memory_source_profile_baselines
                          WHERE source_id=%s AND source_rev=1''', (fresh.json()['source']['id'],)).fetchone(), (1,))
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s",
                                   (fresh.json()['source']['id'],))
                        pin_published(db)
                        with db.transaction():
                            fresh_window = capture_window(db, (app, 'studio', 'u', 'p'), bank,
                                                          limit=1, minimum=1, unassigned=True)
                            self.assertTrue(enqueue_window(db, fresh_window))
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (fresh_window,))
                        for _ in range(5): worker.run_once(db, Engine())
                        with psycopg.connect(profile_dsn) as owner:
                            count = owner.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s', (app,)).fetchone()[0]
                        self.assertEqual(count, 1, 'new post-erasure source was not extracted')
                        # A different user has no cached owner version. An outage
                        # at capture must preserve the message but never infer a
                        # causal baseline from the owner's later recovery.
                        register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                            'user': 'offline-user', 'persona': 'p', 'relation': 'offline-r', 'channel': 'web',
                            'audience': 'private', 'speakers': [{'role': 'user', 'id': 'offline-user'}]})
                        with psycopg.connect(profile_dsn) as owner:
                            register_subject(owner, {'app_id': app, 'tenant': 'studio',
                                'principal': 'backend', 'user': 'offline-user'})
                        offline_session = requests.post(memory_url + '/v1/sessions',
                            headers=headers | {'Idempotency-Key': 'offline-open'}, json={
                                'client_session': 'offline', 'select': {'user': 'offline-user',
                                'persona': 'p', 'channel': 'web', 'audience': 'private'}}, timeout=10)
                        self.assertEqual(offline_session.status_code, 200, offline_session.text)
                        osession = offline_session.json()
                        with patch('services.memory.profile_source_baseline.version', side_effect=MutationUnavailable()):
                            missing = requests.post(memory_url + '/v1/sessions/' + osession['session_id'] + '/events',
                                headers=headers | {'Idempotency-Key': 'no-baseline'}, json={
                                    'write_ref': osession['write_ref'], 'policy_epoch': osession['stamp']['policy_epoch'],
                                    'branch_rev': osession['stamp']['branch_rev'], 'event': {'meta': {
                                    'event_id': 'no-baseline', 'turn_id': 'no-baseline', 'source_id': 'no-baseline',
                                    'source_rev': 1, 'role': 'user', 'speaker': 'offline-user',
                                    'origin': 'conversation', 'at': '2026-01-03T00:00:00Z', 'modality': 'text'},
                                    'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}, timeout=10)
                        self.assertEqual(missing.status_code, 200, missing.text)
                        missing_source = missing.json()['source']['id']
                        self.assertIsNone(db.execute('SELECT 1 FROM memory_source_profile_baselines WHERE source_id=%s',
                                                     (missing_source,)).fetchone())
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (missing_source,))
                        pin_published(db)
                        offline_bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s',
                                                  (missing_source,)).fetchone()[0]
                        with db.transaction():
                            missing_window = capture_window(db, (app, 'studio', 'offline-user', 'p'), offline_bank,
                                                            limit=1, minimum=1, unassigned=True)
                            self.assertTrue(enqueue_window(db, missing_window))
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (missing_window,))
                        for _ in range(5): worker.run_once(db, Engine())
                        self.assertEqual(db.execute('''SELECT reason FROM memory_profile_extraction_exclusions
                          WHERE window_id=%s AND source_id=%s''', (missing_window, missing_source)).fetchone(),
                          ('missing_baseline',))
                        self.assertTrue(any(item['kind'] == 'profile_extraction_exclusion'
                            and item['status'] == 'missing_baseline' and item['count'] == 1
                            for item in observe(db, app)['queues']))
                        with psycopg.connect(profile_dsn) as owner:
                            self.assertEqual(owner.execute('''SELECT count(*) FROM user_profile_claims
                              WHERE app_id=%s AND user_id=%s''', (app, 'offline-user')).fetchone()[0], 0)
        finally:
            for server, thread, sock in servers:
                server.should_exit = True; thread.join(timeout=5); sock.close()
