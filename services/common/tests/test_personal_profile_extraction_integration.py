"""Exercise the new personal grants with the existing evidence-backed worker.

PostgreSQL and both owner HTTP services are real. The optional model case uses
real Hindsight with a fixture window. A separate opt-in case exercises the
engine workers too and requires isolated databases and a real model.
"""
from datetime import datetime, timedelta, timezone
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
from uuid import uuid4

import requests
import uvicorn

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.tests.engine_fixtures import pin_published
from services.memory.engine_queue import register_outbox
from services.memory.engine_window_worker import enqueue_window
from services.memory.engine_windows import capture_window
from services.user_profile.publish_dictionary import publish_dictionary


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class PersonalExtractionTest(unittest.TestCase):
    def test_personal_grant_accepts_source_backed_fact_and_revocation(self):
        self._check_personal_grant(real_engine=False)

    @unittest.skipUnless(os.environ.get('TEST_HINDSIGHT_URL'), 'requires disposable Hindsight and model')
    def test_personal_grant_with_real_model(self):
        self._check_personal_grant(real_engine=True)

    @unittest.skipUnless(all(os.environ.get(key) for key in (
        'TEST_HINDSIGHT_FULL', 'TEST_HINDSIGHT_URL', 'TEST_PERSONAL_MEMORY_DSN', 'TEST_PERSONAL_PROFILE_DSN')),
        'requires disposable engine, databases, and model')
    def test_personal_grant_with_full_engine(self):
        self._check_personal_grant(real_engine=True, full_engine=True)

    def _check_personal_grant(self, *, real_engine, full_engine=False):
        import psycopg
        import services.memory.profile_extraction_worker as worker
        from services.memory.hindsight import Hindsight

        port = os.environ['TEST_PG_PORT']
        memory_dsn = os.environ.get('TEST_PERSONAL_MEMORY_DSN') or f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        profile_dsn = os.environ.get('TEST_PERSONAL_PROFILE_DSN') or f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        app = 'personal-extraction-' + uuid4().hex
        tenant, user, character, relation = 'studio', 'alice', 'anna', 'pair'
        memory_tokens = {role: app + '-memory-' + role for role in ('provisioner', 'backend')}
        profile_tokens = {role: app + '-profile-' + role for role in ('provisioner', 'reader', 'writer', 'notice')}
        memory_config = {'memory_mode': 'standard', 'profile_integration': True, 'max_jobs': 1,
            'profile_evidence': {'enabled': True}, 'profile_extraction': {'enabled': True},
            'personal_contact_provision': {'enabled': True, 'tenants': [tenant], 'personas': [character],
                                           'target_principal': 'backend', 'agent': 'app'}}
        if full_engine:
            memory_config['consolidation'] = {'enabled': True, 'threshold': 3, 'interval_seconds': 1, 'window_size': 32}
        profile_config = {'personal_profile_provision': {'enabled': True, 'tenants': [tenant],
            'personas': [character], 'reader': 'reader', 'writer': 'writer', 'notice': 'notice',
            'fields': ['human.birthplace'], 'initiative': False}}

        def credential(db, config, tokens, role, permissions):
            register(db, {'app_id': app, 'config_revision': 1, 'config': config, 'tenants': [tenant],
                'credential': {'sha256': hashlib.sha256(tokens[role].encode()).hexdigest(),
                    'principal': role, 'permissions': permissions, 'tenants': [tenant]}})

        with psycopg.connect(memory_dsn) as db:
            migrate(db, 'memory')
            credential(db, memory_config, memory_tokens, 'provisioner', ['memory.contact.provision'])
            credential(db, memory_config, memory_tokens, 'backend',
                ['session.open', 'event.write', 'owner.manage', 'profile.evidence'])
        with psycopg.connect(profile_dsn) as db:
            migrate(db, 'user-profile')
            for role, permissions in (
                ('provisioner', ['profile.personal.provision']), ('reader', ['profile.project']),
                ('writer', ['profile.write', 'profile.delegate', 'profile.dictionary']),
                ('notice', ['memory.invalidate']),
            ):
                credential(db, profile_config, profile_tokens, role, permissions)
            revision, fields = db.execute('''SELECT revision,fields FROM profile_dictionary_revisions
              WHERE app_id=%s AND is_current''', (app,)).fetchone()
            fields.append({'field': 'human.birthplace', 'value_type': 'string', 'allowed_values': [],
                'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': False})
            publish_dictionary(db, {'app_id': app, 'expected_revision': revision, 'fields': fields})

        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': memory_dsn}):
            memory_app = create_app()
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': profile_dsn}):
            profile_app = create_app()
        servers = []
        try:
            for application in (memory_app, profile_app):
                sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(10)
                server = uvicorn.Server(uvicorn.Config(application, log_level='error'))
                thread = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True); thread.start()
                servers.append((server, thread, sock))
            for server, _, _ in servers:
                for _ in range(100):
                    if server.started:
                        break
                    time.sleep(.02)
                self.assertTrue(server.started)
            memory = f'http://127.0.0.1:{servers[0][2].getsockname()[1]}'
            profile = f'http://127.0.0.1:{servers[1][2].getsockname()[1]}'
            with tempfile.TemporaryDirectory() as temporary:
                memory_routes = Path(temporary) / 'memory-routes.json'
                profile_routes = Path(temporary) / 'profile-routes.json'
                memory_routes.write_text(json.dumps({app: {tenant: profile_tokens['writer']}}))
                profile_routes.write_text(json.dumps({app: {tenant: memory_tokens['backend']}}))
                env = {'MEMORY_API_URL': memory, 'USER_PROFILE_API_URL': profile,
                       'MEMORY_PROFILE_ROUTES_FILE': str(memory_routes),
                       'PROFILE_MEMORY_ROUTES_FILE': str(profile_routes)}
                with patch.dict(os.environ, env):
                    def post(root, path, token, body, key):
                        return requests.post(root + '/v1' + path, json=body, timeout=10,
                            headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': key})

                    body = {'tenant': tenant, 'user': user, 'persona': character, 'relation': relation}
                    for root, path, token in ((memory, '/personal-contacts', memory_tokens['provisioner']),
                                              (profile, '/personal-projections', profile_tokens['provisioner'])):
                        response = post(root, path, token, body, 'prepare')
                        self.assertEqual(response.status_code, 200, response.text)
                    opened = post(memory, '/sessions', memory_tokens['backend'], {'client_session': 'call',
                        'select': {'user': user, 'persona': character, 'channel': 'web', 'audience': 'private'}}, 'open')
                    self.assertEqual(opened.status_code, 200, opened.text)
                    session = opened.json()
                    sources = []
                    for index, text in enumerate(('Я родился в Перми.', 'Я не родился в Омске.',
                                                   'Моя сестра родилась в Омске.')):
                        # The accepted source remains valid even when it is a year old.
                        at = datetime.now(timezone.utc) - timedelta(days=365 if index == 0 else 0)
                        event = post(memory, '/sessions/' + session['session_id'] + '/events', memory_tokens['backend'], {
                            'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {
                                'event_id': f'event-{index}', 'turn_id': f'turn-{index}', 'source_id': f'source-{index}',
                                'source_rev': 1, 'role': 'user', 'speaker': user, 'origin': 'conversation',
                                'at': at.isoformat(), 'modality': 'text'},
                                'data': {'kind': 'message', 'stage': 'final_input', 'text': text}}}, f'write-{index}')
                        self.assertEqual(event.status_code, 200, event.text)
                        sources.append(event.json())

                    class FixtureEngine:
                        def independent_profile_sources(self, bank, comparisons):
                            return set(range(len(comparisons)))

                        def profile_proposals(self, bank, items, fields, *, hints=None):
                            return [{'source': item['id'], 'field': 'human.birthplace',
                                'value': 'Перми' if 'Перми' in item['text'] else 'Омске',
                                'kind': 'stated_fact', 'evidence': item['text']} for item in items]

                        def verify_profile_proposals(self, bank, items, proposals):
                            return set(range(len(proposals)))

                    with psycopg.connect(memory_dsn, autocommit=True) as db:
                        while register_outbox(db):
                            pass
                        engine = (Hindsight(os.environ['TEST_HINDSIGHT_URL'], timeout=(5, 180))
                                  if real_engine else FixtureEngine())
                        if full_engine:
                            from services.memory.engine_worker import run_once as run_engine
                            from services.memory.engine_window_worker import run_window_once, schedule_window

                            def advance_until(step, query, expected, timeout=180):
                                deadline = time.monotonic() + timeout
                                state = None
                                while time.monotonic() < deadline:
                                    state = db.execute(*query).fetchone()
                                    if state == expected:
                                        return
                                    step(db, engine)
                                    time.sleep(.25)
                                self.fail(f'worker did not reach {expected}: {state}')

                            advance_until(run_engine, ('''SELECT count(*) FROM memory_engine_jobs
                              WHERE app_id=%s AND status='published' ''', (app,)), (3,))
                            self.assertTrue(schedule_window(db))
                            window = db.execute('''SELECT window_id FROM memory_engine_windows
                              WHERE app_id=%s''', (app,)).fetchone()[0]
                            advance_until(run_window_once, ('''SELECT status FROM memory_engine_window_runs
                              WHERE window_id=%s''', (window,)), ('summarized',))
                            advance_until(worker.run_once, ('''SELECT status FROM memory_profile_extraction_jobs
                              WHERE window_id=%s''', (window,)), ('done',))
                        else:
                            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s", (app,))
                            pin_published(db)
                            bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s LIMIT 1', (app,)).fetchone()[0]
                            with db.transaction():
                                window = capture_window(db, (app, tenant, user, character), bank)
                                self.assertTrue(enqueue_window(db, window))
                                # This branch substitutes engine window publication and summary.
                                db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (window,))
                                lease = uuid4()
                                db.execute('''INSERT INTO memory_profile_extraction_jobs(window_id,status,lease_id,lease_until)
                                  VALUES (%s,'extracting',%s,clock_timestamp()+interval '5 minutes')''', (window, lease))
                            if real_engine:
                                snapshot_bank = worker.capture(db, window)['bank']
                                engine._request('PUT', '/' + snapshot_bank, {})
                            worker._extract(db, engine, window, lease)
                            self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                        (window,)).fetchone()[0], 'delivering')
                            for _ in range(3):
                                lease = uuid4()
                                db.execute('''UPDATE memory_profile_extraction_jobs SET lease_id=%s,
                                  lease_until=clock_timestamp()+interval '5 minutes' WHERE window_id=%s''', (lease, window))
                                worker._deliver(db, window, lease)
                                if db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                              (window,)).fetchone()[0] == 'done':
                                    break
                        self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                    (window,)).fetchone()[0], 'done')
                        self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE window_id=%s',
                                                    (window,)).fetchone()[0], 1)

                    def view(read_id):
                        now = datetime.now(timezone.utc).isoformat()
                        response = post(profile, '/users/' + user + '/views', profile_tokens['reader'], {
                            'read_id': read_id, 'scope': {'tenant': tenant, 'user': user, 'persona': character,
                                'relation': relation, 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
                            'as_of': now, 'known_at': now, 'mode': 'live'}, read_id)
                        self.assertEqual(response.status_code, 200, response.text)
                        return response.json()['features']

                    self.assertEqual([(item['field'], item['value']) for item in view('before-forget')],
                                     [('human.birthplace', 'Перми')])
                    forgotten = post(memory, '/sessions/' + session['session_id'] + '/commands', memory_tokens['backend'], {
                        'op': 'forget', 'area': 'relation', 'if_version': sources[-1]['stamp']['version'],
                        'target': {'source': sources[0]['source']}}, 'forget')
                    self.assertEqual(forgotten.status_code, 200, forgotten.text)
                    self.assertEqual(view('after-forget'), [])
                    if full_engine:
                        from services.memory.profile_notice_worker import run_once as send_notice
                        with psycopg.connect(memory_dsn, autocommit=True) as db:
                            count = db.execute('''SELECT count(*) FROM memory_profile_source_notices
                              WHERE app_id=%s''', (app,)).fetchone()[0]
                            self.assertGreater(count, 0)
                            while send_notice(db, {(app, tenant): profile_tokens['notice']}, profile):
                                pass
                            self.assertEqual(db.execute('''SELECT count(*) FROM memory_profile_source_notices
                              WHERE app_id=%s AND delivered_at IS NULL''', (app,)).fetchone()[0], 0)
        finally:
            for server, thread, sock in servers:
                server.should_exit = True; thread.join(timeout=5); sock.close()
