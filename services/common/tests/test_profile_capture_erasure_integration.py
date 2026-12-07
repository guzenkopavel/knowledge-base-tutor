"""Causal erasure fences for HTTP gateway and inline source ingestion."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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
class CaptureErasureTest(unittest.TestCase):
    def test_erasure_after_owner_read_fences_gateway_and_inline_sources(self):
        import psycopg
        from services.memory import profile_extraction_worker as worker
        from services.memory.profile_mutation_client import version as owner_version

        port = os.environ['TEST_PG_PORT']
        memory_dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        profile_dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        app = 'capture-before-erasure'
        cred = {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend', 'tenants': ['studio']}
        with psycopg.connect(memory_dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
                'config': {'memory_mode': 'standard', 'profile_integration': True,
                    'profile_evidence': {'enabled': True}, 'profile_extraction': {'enabled': True},
                    'consolidation': {'enabled': True}},
                'credential': cred | {'permissions': ['session.open', 'event.write', 'model.proxy',
                                                       'memory.write_explicit', 'profile.evidence']}})
            for user in ('gateway', 'inline'):
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': user,
                    'persona': 'p', 'relation': 'r-' + user, 'channel': 'web', 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': user}]})
        with psycopg.connect(profile_dsn) as db:
            migrate(db, 'user-profile')
            register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'], 'config': {},
                'credential': cred | {'permissions': ['profile.write', 'profile.manage', 'profile.delegate',
                                                       'profile.dictionary', 'profile.erase']}})
            for user in ('gateway', 'inline'):
                register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': user})
            publish_dictionary(db, {'app_id': app, 'expected_revision': 1, 'fields': [
                {'field': 'music.instrument', 'value_type': 'string', 'allowed_values': [],
                 'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': True}]})

        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                data = json.dumps({'id': 'reply', 'object': 'chat.completion', 'created': 1, 'model': 'provider',
                    'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'ok'},
                                 'finish_reason': 'stop'}]}).encode()
                self.send_response(200); self.send_header('Content-Length', str(len(data)))
                self.end_headers(); self.wfile.write(data)
            def log_message(self, *args): pass

        upstream = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        upstream_thread = Thread(target=upstream.serve_forever, daemon=True); upstream_thread.start()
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
            memory, profile = [f'http://127.0.0.1:{sock.getsockname()[1]}' for _, _, sock in servers]
            headers = {'Authorization': 'Bearer ' + app}
            with tempfile.TemporaryDirectory() as directory:
                routes = Path(directory) / 'profile.json'; routes.write_text(json.dumps({app: {'studio': app}}))
                gateway = Path(directory) / 'gateway.json'; gateway.write_text(json.dumps({app: {'studio': {
                    'chat': {'url': f'http://127.0.0.1:{upstream.server_port}/chat/completions',
                             'token': 'provider-token', 'model': 'provider'}}}}))
                env = {'MEMORY_API_URL': memory, 'USER_PROFILE_API_URL': profile,
                       'PROFILE_MEMORY_ROUTES_FILE': str(routes), 'MEMORY_PROFILE_ROUTES_FILE': str(routes),
                       'MEMORY_GATEWAY_ROUTES_FILE': str(gateway),
                       'MEMORY_GATEWAY_HASH_KEY': 'capture-erasure-test-hmac-key-32-bytes'}
                with patch.dict(os.environ, env):
                    for user in ('gateway', 'inline'):
                        with self.subTest(user=user):
                            opened = requests.post(memory + '/v1/sessions', headers=headers | {'Idempotency-Key': 'open-' + user},
                                json={'client_session': 'c-' + user, 'select': {'user': user, 'persona': 'p', 'channel': 'web',
                                                                         'audience': 'private'}}, timeout=10)
                            self.assertEqual(opened.status_code, 200, opened.text)
                            session = opened.json(); sid = session['session_id']
                            def erased_between_read_and_commit(*args, **kwargs):
                                result = owner_version(*args, **kwargs)
                                self.assertEqual(result, 0)
                                erased = requests.post(profile + f'/v1/users/{user}/erasure',
                                    headers=headers | {'Idempotency-Key': 'erase'},
                                    json={'expected_profile_version': 0}, timeout=10)
                                self.assertEqual(erased.status_code, 200, erased.text)
                                return result
                            meta = {'event_id': 'event', 'turn_id': 'turn', 'source_id': 'source', 'source_rev': 1,
                                    'role': 'user', 'speaker': user, 'origin': 'conversation',
                                    'at': '2026-01-01T00:00:00Z', 'modality': 'text'}
                            if user == 'gateway':
                                path = '/v1/gateway/chat/completions'
                                body = {'model': 'chat', 'messages': [{'role': 'user', 'content': 'Я играю на альте'}],
                                    'memory': {'capture': 'selected', 'inject': 'off', 'write_ref': session['write_ref'],
                                        'policy_epoch': session['stamp']['policy_epoch'],
                                        'branch_rev': session['stamp']['branch_rev'],
                                        'inputs': [{'index': 0, 'selected': True, 'meta': meta}]}}
                                request_headers = headers | {'Idempotency-Key': 'write', 'X-Memory-Session': sid}
                            else:
                                path = f'/v1/sessions/{sid}/commands'
                                body = {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
                                    'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'альт'},
                                    'basis': {'inline': {'id': 'source', 'rev': 1, 'speaker': user,
                                        'origin': 'conversation', 'at': meta['at'], 'modality': 'text',
                                        'text': 'Я играю на альте'}}}
                                request_headers = headers | {'Idempotency-Key': 'write'}
                            with patch('services.memory.profile_source_baseline.version',
                                       side_effect=erased_between_read_and_commit):
                                result = requests.post(memory + path, headers=request_headers, json=body, timeout=15)
                            self.assertEqual(result.status_code, 200, result.text)
                            extra_body=json.loads(json.dumps(body))
                            if user == 'gateway':
                                extra_body['memory']['inputs'][0]['meta'].update(
                                    {'event_id':'event-revoked','turn_id':'turn-revoked','source_id':'source-revoked'})
                            else:
                                extra_body['basis']['inline']['id']='source-revoked'
                            extra=requests.post(memory+path,headers=request_headers | {'Idempotency-Key':'revoked'},
                                                json=extra_body,timeout=15)
                            self.assertEqual(extra.status_code,200,extra.text)
                            with psycopg.connect(memory_dsn, autocommit=True) as db:
                                source, baseline = db.execute('''SELECT s.service_id,b.owner_version
                                  FROM memory_event_sources s JOIN memory_source_profile_baselines b
                                    ON b.source_id=s.service_id AND b.source_rev=s.current_rev
                                  WHERE s.app_id=%s AND s.user_id=%s AND s.source_id='source' ''', (app, user)).fetchone()
                                self.assertEqual(baseline, 0)
                                while register_outbox(db): pass
                                extra_source=db.execute('''SELECT service_id FROM memory_event_sources
                                  WHERE app_id=%s AND user_id=%s AND source_id='source-revoked' ''',(app,user)).fetchone()[0]
                                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=ANY(%s)", ([source,extra_source],))
                                pin_published(db)
                                bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s', (source,)).fetchone()[0]
                                with db.transaction():
                                    origin = capture_window(db, (app, 'studio', user, 'p'), bank,limit=2,minimum=2)
                                    self.assertTrue(enqueue_window(db, origin))
                                    db.execute("UPDATE memory_engine_window_runs SET status='skipped' WHERE window_id=%s", (origin,))
                                    if user == 'gateway':
                                        # The job pinned a version but retired before
                                        # producing any delivery intent.
                                        db.execute("INSERT INTO memory_profile_extraction_jobs(window_id,status,owner_version) VALUES (%s,'retired',0)",(origin,))
                                    db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',(extra_source,))
                                    from services.memory.engine_window_worker import _queue_recovery
                                    _queue_recovery(db,origin)
                                from services.memory.engine_window_worker import recover_window
                                from services.memory.profile_recovery_reconcile import run_once as reconcile
                                self.assertTrue(recover_window(db))
                                window=db.execute('SELECT window_id FROM memory_profile_recovery_pending WHERE origin_window_id=%s',(origin,)).fetchone()[0]
                                db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(window,))
                                self.assertTrue(reconcile(db))
                                self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,)).fetchone())
                                class Engine:
                                    def profile_proposals(self, bank, sources, fields):
                                        return [{'source': sources[0]['id'], 'field': 'music.instrument', 'value': 'альт'}]
                                    def verify_profile_hypotheses(self, bank, sources, proposals): return {0}
                                    def independent_profile_sources(self, bank, comparisons):
                                        # The distinct activities below are independent
                                        # synthetic attestations, not copied messages.
                                        return set(range(len(comparisons)))
                                for _ in range(4): worker.run_once(db, Engine())
                                excluded = db.execute('''SELECT reason FROM memory_profile_extraction_exclusions
                                    WHERE window_id=%s AND source_id=%s''', (window, source)).fetchone()
                                self.assertEqual(excluded, ('owner_version_changed',))
                            with psycopg.connect(profile_dsn) as owner:
                                self.assertEqual(owner.execute('''SELECT count(*) FROM user_profile_claims
                                    WHERE app_id=%s AND user_id=%s''', (app, user)).fetchone()[0], 0)
                            fresh_body = json.loads(json.dumps(body))
                            if user == 'gateway':
                                fresh_body['memory']['inputs'][0]['meta'].update(
                                    {'event_id': 'event-fresh', 'turn_id': 'turn-fresh', 'source_id': 'source-fresh'})
                            else:
                                fresh_body['basis']['inline']['id'] = 'source-fresh'
                            fresh_headers = request_headers | {'Idempotency-Key': 'fresh'}
                            fresh = requests.post(memory + path, headers=fresh_headers, json=fresh_body, timeout=15)
                            self.assertEqual(fresh.status_code, 200, fresh.text)
                            # Both sources are committed before the first extraction changes
                            # the owner version. The second must not be lost merely because
                            # the first worker's own extracted claim advanced that version.
                            later_body = json.loads(json.dumps(fresh_body))
                            if user == 'gateway':
                                later_body['memory']['inputs'][0]['meta'].update(
                                    {'event_id': 'event-later', 'turn_id': 'turn-later', 'source_id': 'source-later'})
                                later_body['messages'][0]['content'] = 'В оркестре я играю на альте'
                            else:
                                later_body['basis']['inline']['id'] = 'source-later'
                                later_body['basis']['inline']['text'] = 'В оркестре я играю на альте'
                            later = requests.post(memory + path, headers=request_headers | {'Idempotency-Key': 'later'},
                                                  json=later_body, timeout=15)
                            self.assertEqual(later.status_code, 200, later.text)
                            pinned_body = json.loads(json.dumps(later_body))
                            if user == 'gateway':
                                pinned_body['memory']['inputs'][0]['meta'].update(
                                    {'event_id': 'event-pinned', 'turn_id': 'turn-pinned', 'source_id': 'source-pinned'})
                                pinned_body['messages'][0]['content'] = 'На концерте я играю на альте'
                            else:
                                pinned_body['basis']['inline']['id'] = 'source-pinned'
                                pinned_body['basis']['inline']['text'] = 'На концерте я играю на альте'
                            pinned = requests.post(memory + path, headers=request_headers | {'Idempotency-Key': 'pinned'},
                                                   json=pinned_body, timeout=15)
                            self.assertEqual(pinned.status_code, 200, pinned.text)
                            stale_body = json.loads(json.dumps(pinned_body))
                            if user == 'gateway':
                                stale_body['memory']['inputs'][0]['meta'].update(
                                    {'event_id': 'event-stale', 'turn_id': 'turn-stale', 'source_id': 'source-stale'})
                                stale_body['messages'][0]['content'] = 'В ансамбле я играю на альте'
                            else:
                                stale_body['basis']['inline']['id'] = 'source-stale'
                                stale_body['basis']['inline']['text'] = 'В ансамбле я играю на альте'
                            stale = requests.post(memory + path, headers=request_headers | {'Idempotency-Key': 'stale'},
                                                  json=stale_body, timeout=15)
                            self.assertEqual(stale.status_code, 200, stale.text)
                            with psycopg.connect(memory_dsn, autocommit=True) as db:
                                fresh_source, baseline = db.execute('''SELECT s.service_id,b.owner_version
                                  FROM memory_event_sources s JOIN memory_source_profile_baselines b
                                    ON b.source_id=s.service_id AND b.source_rev=s.current_rev
                                  WHERE s.app_id=%s AND s.user_id=%s AND s.source_id='source-fresh' ''',
                                  (app, user)).fetchone()
                                self.assertEqual(baseline, 1)
                                while register_outbox(db): pass
                                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (fresh_source,))
                                pin_published(db)
                                with db.transaction():
                                    fresh_window = capture_window(db, (app, 'studio', user, 'p'), bank,
                                                                  limit=1, minimum=1, unassigned=True)
                                    self.assertTrue(enqueue_window(db, fresh_window))
                                    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",
                                               (fresh_window,))
                                for _ in range(5): worker.run_once(db, Engine())
                                owner_headers = headers | {'X-Expected-App': app, 'X-Expected-Tenant': 'studio',
                                                           'X-Profile-Delegation': 'durable-v1'}
                                admitted = requests.get(profile + f'/v1/internal/users/{user}/source-admission-version',
                                    headers=owner_headers, params={'since': 1}, timeout=10)
                                self.assertEqual(admitted.status_code, 200, admitted.text)
                                self.assertEqual(admitted.json()['profile_version'], 2)
                                # This narrower certification must not relax recovery
                                # of already submitted or partially delivered jobs.
                                recovery = requests.get(profile + f'/v1/internal/users/{user}/recovery-version',
                                    headers=owner_headers, params={'since': 1}, timeout=10)
                                self.assertEqual(recovery.status_code, 409, recovery.text)
                                later_source, later_baseline = db.execute('''SELECT s.service_id,b.owner_version
                                  FROM memory_event_sources s JOIN memory_source_profile_baselines b
                                    ON b.source_id=s.service_id AND b.source_rev=s.current_rev
                                  WHERE s.app_id=%s AND s.user_id=%s AND s.source_id='source-later' ''',
                                  (app, user)).fetchone()
                                self.assertEqual(later_baseline, 1)
                                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (later_source,))
                                pin_published(db)
                                with db.transaction():
                                    later_window = capture_window(db, (app, 'studio', user, 'p'), bank,
                                                                  limit=1, minimum=1, unassigned=True)
                                    self.assertTrue(enqueue_window(db, later_window))
                                    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",
                                               (later_window,))
                                for _ in range(5): worker.run_once(db, Engine())
                                self.assertIsNone(db.execute('''SELECT reason FROM memory_profile_extraction_exclusions
                                    WHERE window_id=%s AND source_id=%s''', (later_window, later_source)).fetchone())
                            with psycopg.connect(profile_dsn) as owner:
                                self.assertEqual(owner.execute('''SELECT count(*) FROM user_profile_claims
                                    WHERE app_id=%s AND user_id=%s''', (app, user)).fetchone()[0], 1)
                                self.assertEqual(owner.execute('''SELECT current_revision FROM user_profile_claims
                                    WHERE app_id=%s AND user_id=%s''', (app, user)).fetchone()[0], 2)
                                dictionary_revision = owner.execute('''SELECT revision FROM profile_dictionary_revisions
                                    WHERE app_id=%s AND is_current''', (app,)).fetchone()[0]
                            # Simulate an older worker that pinned its owner
                            # version before the preceding jobs completed, but
                            # crashed before creating any delivery intent.
                            with psycopg.connect(memory_dsn, autocommit=True) as db:
                                pinned_source = db.execute('''SELECT service_id FROM memory_event_sources
                                  WHERE app_id=%s AND user_id=%s AND source_id='source-pinned' ''', (app,user)).fetchone()[0]
                                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (pinned_source,))
                                pin_published(db)
                                with db.transaction():
                                    pinned_window = capture_window(db, (app, 'studio', user, 'p'), bank,
                                                                   limit=1, minimum=1, unassigned=True)
                                    self.assertTrue(enqueue_window(db, pinned_window))
                                    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",
                                               (pinned_window,))
                                self.assertTrue(worker.schedule(db))
                                snapshot_bank = db.execute('''SELECT snapshot_bank FROM memory_engine_window_runs
                                    WHERE window_id=%s''',(pinned_window,)).fetchone()[0]
                                db.execute('''UPDATE memory_profile_extraction_jobs SET status='extracting',
                                  config_revision=1,snapshot_bank=%s,owner_version=1,dictionary_revision=%s
                                  WHERE window_id=%s''', (snapshot_bank,dictionary_revision,pinned_window))
                                self.assertTrue(worker.run_once(db, Engine()))  # create intent
                                original_submit = worker.submit
                                def committed_but_conflicted(*args, **kwargs):
                                    original_submit(*args, **kwargs)
                                    raise worker.MutationConflict('simulated ambiguous response')
                                with patch.object(worker,'submit',side_effect=committed_but_conflicted):
                                    self.assertTrue(worker.run_once(db, Engine()))
                                for _ in range(5): worker.run_once(db, Engine())
                                self.assertEqual(db.execute('''SELECT status FROM memory_profile_extraction_jobs
                                  WHERE window_id=%s''',(pinned_window,)).fetchone(),('done',))
                                self.assertEqual(db.execute('''SELECT count(*) FROM memory_profile_intent_rebases
                                  WHERE window_id=%s''',(pinned_window,)).fetchone()[0],0)
                            with psycopg.connect(profile_dsn) as owner:
                                self.assertEqual(owner.execute('''SELECT current_revision FROM user_profile_claims
                                    WHERE app_id=%s AND user_id=%s''', (app, user)).fetchone()[0], 3)
                            # A legacy parallel worker already produced an
                            # intent against version 1. Stage that exact state,
                            # then exercise the actual owner 409 and recovery.
                            with psycopg.connect(memory_dsn, autocommit=True) as db:
                                stale_source = db.execute('''SELECT service_id FROM memory_event_sources
                                  WHERE app_id=%s AND user_id=%s AND source_id='source-stale' ''', (app,user)).fetchone()[0]
                                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (stale_source,))
                                pin_published(db)
                                with db.transaction():
                                    stale_window = capture_window(db, (app, 'studio', user, 'p'), bank,
                                                                  limit=1, minimum=1, unassigned=True)
                                    self.assertTrue(enqueue_window(db, stale_window))
                                    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",
                                               (stale_window,))
                                self.assertTrue(worker.schedule(db))
                                stale_bank = db.execute('SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',
                                                        (stale_window,)).fetchone()[0]
                                db.execute('''UPDATE memory_profile_extraction_jobs SET status='extracting',
                                  config_revision=1,snapshot_bank=%s,owner_version=1,dictionary_revision=%s
                                  WHERE window_id=%s''', (stale_bank,dictionary_revision,stale_window))
                                claim = worker._claim(db)
                                self.assertEqual(claim[0], stale_window)
                                # Model the legacy worker, before it checked
                                # owner proof membership at extraction time.
                                with patch.object(worker,'source_admission_version',return_value=1), \
                                     patch.object(worker,'extraction_proof_present',return_value=False):
                                    worker._extract(db, Engine(), stale_window, claim[1])
                                self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                            (stale_window,)).fetchone(),('delivering',))
                                old_key = db.execute('''SELECT owner_key FROM memory_profile_extraction_items
                                  WHERE window_id=%s ORDER BY ordinal LIMIT 1''',(stale_window,)).fetchone()[0]
                                if os.environ.get('TEST_PROFILE_REBASE_UPGRADE') == '1' and user == 'gateway':
                                    # This mode runs only against a disposable database.
                                    # Recreate the exact pre-0088 state, then apply the
                                    # real checked migration over an existing conflict.
                                    self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_intent_rebases').fetchone()[0],0)
                                    with db.transaction():
                                        db.execute('DROP TABLE memory_profile_intent_rebase_pending')
                                        db.execute('DROP TABLE memory_profile_intent_rebases')
                                        db.execute("DELETE FROM schema_migrations WHERE name IN ('memory/0088_profile_intent_rebase.sql','memory/0089_rebased_extractor_switch.sql')")
                                        db.execute("UPDATE memory_profile_extraction_jobs SET status='conflict' WHERE window_id=%s",(stale_window,))
                                    migrate(db,'memory')
                                    self.assertEqual(db.execute('''SELECT ordinal,owner_key,owner_version
                                      FROM memory_profile_intent_rebase_pending WHERE window_id=%s''',
                                      (stale_window,)).fetchone(),(0,old_key,1))
                                    self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                                (stale_window,)).fetchone(),('delivering',))
                                else:
                                    worker.run_once(db, Engine())  # owner rejects the old version
                                original_fence = worker.fence_extraction
                                def lost_fence_response(*args, **kwargs):
                                    original_fence(*args, **kwargs)
                                    raise ConnectionError('simulated lost fence response')
                                with patch.object(worker,'fence_extraction',side_effect=lost_fence_response):
                                    worker.run_once(db, Engine())
                                db.execute('''UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()
                                  WHERE window_id=%s''',(stale_window,))
                                for _ in range(8): worker.run_once(db, Engine())
                                self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                            (stale_window,)).fetchone(),('done',))
                                self.assertEqual(db.execute('''SELECT count(*) FROM memory_profile_intent_rebases
                                  WHERE window_id=%s AND old_key=%s''',(stale_window,old_key)).fetchone()[0],1)
                                self.assertEqual(original_fence(app,'studio',user,old_key)['state'],'fenced')
                                # A later source revocation must also reconcile
                                # the non-contiguous certified version history.
                                from services.memory.profile_recovery_reconcile import run_once as reconcile
                                db.execute('''INSERT INTO memory_profile_recovery_pending(window_id,origin_window_id)
                                  VALUES (%s,%s)''',(stale_window,stale_window))
                                self.assertTrue(reconcile(db))
                                self.assertIsNone(db.execute('''SELECT status FROM memory_profile_recovery_pending
                                  WHERE window_id=%s''',(stale_window,)).fetchone())
                                # Reconciled, cleaned windows must not block a
                                # later extractor switch merely because their
                                # owner-version sequence includes a rebase.
                                # Roll back this artificial retirement so the
                                # rest of the HTTP scenario uses its real state.
                                class RollbackFixture(Exception): pass
                                with self.assertRaises(RollbackFixture):
                                    with db.transaction():
                                        # A rebuilt window inherits the last
                                        # confirmed owner version, including
                                        # the certified gap, not base+count.
                                        db.execute('''INSERT INTO memory_profile_recovery_pending(window_id,origin_window_id)
                                          VALUES (%s,%s)''',(pinned_window,stale_window))
                                        self.assertTrue(reconcile(db))
                                        inherited = db.execute('''SELECT origin_window_id,owner_version
                                          FROM memory_profile_recovery_baselines WHERE window_id=%s''',
                                          (pinned_window,)).fetchone()
                                        confirmed = db.execute('''SELECT (receipt->>'profile_version')::bigint
                                          FROM memory_profile_extraction_items WHERE window_id=%s ORDER BY ordinal DESC LIMIT 1''',
                                          (stale_window,)).fetchone()[0]
                                        self.assertEqual(inherited,(stale_window,confirmed))
                                        db.execute('DELETE FROM memory_profile_recovery_baselines WHERE window_id=%s',(pinned_window,))
                                        db.execute("UPDATE memory_profile_extraction_jobs SET status='retired' WHERE window_id=%s",(stale_window,))
                                        db.execute("UPDATE memory_engine_window_runs SET status='cleaned' WHERE window_id=%s",(stale_window,))
                                        db.execute('''INSERT INTO memory_engine_window_recovery(window_id,completed_at)
                                          VALUES (%s,clock_timestamp()) ON CONFLICT(window_id)
                                          DO UPDATE SET completed_at=EXCLUDED.completed_at''',(stale_window,))
                                        with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                                            with db.transaction():
                                                db.execute('''UPDATE memory_profile_intent_rebases SET new_version=new_version+1
                                                  WHERE window_id=%s''',(stale_window,))
                                                db.execute('''UPDATE applications SET config=jsonb_set(config,
                                                  '{profile_extraction,extractor}','"memobase"'::jsonb) WHERE app_id=%s''',(app,))
                                        diagnostic = db.execute('''SELECT j.window_id,j.status,j.owner_version,r.status,q.completed_at,
                                          (SELECT count(*) FROM memory_profile_recovery_pending p WHERE p.origin_window_id=j.window_id),
                                          (SELECT count(*) FROM memory_profile_recovery_exclusions e WHERE e.window_id=j.window_id)
                                          FROM memory_profile_extraction_jobs j JOIN memory_engine_windows w USING(window_id)
                                          JOIN memory_engine_window_runs r USING(window_id)
                                          LEFT JOIN memory_engine_window_recovery q USING(window_id)
                                          WHERE w.app_id=%s ORDER BY j.created_at''',(app,)).fetchall()
                                        try:
                                            with db.transaction():
                                                db.execute('''UPDATE applications SET config=jsonb_set(config,
                                                  '{profile_extraction,extractor}','"memobase"'::jsonb) WHERE app_id=%s''',(app,))
                                        except psycopg.errors.ObjectNotInPrerequisiteState:
                                            self.fail(f'unexpected switch blocker: {diagnostic}')
                                        raise RollbackFixture()
                            with psycopg.connect(profile_dsn) as owner:
                                self.assertEqual(owner.execute('''SELECT current_revision FROM user_profile_claims
                                    WHERE app_id=%s AND user_id=%s''', (app, user)).fetchone()[0], 4)
                                before_erase = owner.execute('''SELECT profile_version FROM user_profile_state
                                  WHERE app_id=%s AND tenant_id='studio' AND user_id=%s''', (app,user)).fetchone()[0]
                            blocked_body = json.loads(json.dumps(pinned_body))
                            if user == 'gateway':
                                blocked_body['memory']['inputs'][0]['meta'].update(
                                    {'event_id': 'event-blocked', 'turn_id': 'turn-blocked', 'source_id': 'source-blocked'})
                            else:
                                blocked_body['basis']['inline']['id'] = 'source-blocked'
                            blocked = requests.post(memory + path, headers=request_headers | {'Idempotency-Key': 'blocked'},
                                                    json=blocked_body, timeout=15)
                            self.assertEqual(blocked.status_code, 200, blocked.text)
                            with psycopg.connect(memory_dsn, autocommit=True) as db:
                                blocked_source = db.execute('''SELECT service_id FROM memory_event_sources
                                  WHERE app_id=%s AND user_id=%s AND source_id='source-blocked' ''', (app,user)).fetchone()[0]
                                while register_outbox(db): pass
                                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (blocked_source,))
                                pin_published(db)
                                with db.transaction():
                                    blocked_window = capture_window(db, (app, 'studio', user, 'p'), bank,
                                                                    limit=1, minimum=1, unassigned=True)
                                    self.assertTrue(enqueue_window(db, blocked_window))
                                    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",
                                               (blocked_window,))
                                self.assertTrue(worker.schedule(db))
                                snapshot_bank = db.execute('''SELECT snapshot_bank FROM memory_engine_window_runs
                                    WHERE window_id=%s''',(blocked_window,)).fetchone()[0]
                                db.execute('''UPDATE memory_profile_extraction_jobs SET status='extracting',
                                  config_revision=1,snapshot_bank=%s,owner_version=%s,dictionary_revision=%s
                                  WHERE window_id=%s''', (snapshot_bank,before_erase,dictionary_revision,blocked_window))
                                erased = requests.post(profile + f'/v1/users/{user}/erasure',
                                    headers=headers | {'Idempotency-Key': 'erase-after-pin'},
                                    json={'expected_profile_version': before_erase}, timeout=10)
                                self.assertEqual(erased.status_code, 200, erased.text)
                                for _ in range(3): worker.run_once(db, Engine())
                                self.assertEqual(db.execute('''SELECT status FROM memory_profile_extraction_jobs
                                  WHERE window_id=%s''',(blocked_window,)).fetchone(),('conflict',))
                            with psycopg.connect(profile_dsn) as owner:
                                self.assertEqual(owner.execute('''SELECT count(*) FROM user_profile_claims
                                  WHERE app_id=%s AND user_id=%s''',(app,user)).fetchone()[0],0)
        finally:
            for server, thread, sock in servers:
                server.should_exit = True; thread.join(timeout=5); sock.close()
            upstream.shutdown(); upstream.server_close(); upstream_thread.join(timeout=5)
