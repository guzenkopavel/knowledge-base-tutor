from datetime import datetime, timezone
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact


def db_now(dsn):
    import psycopg
    with psycopg.connect(dsn) as db:
        return db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileEvidenceIntegrationTest(unittest.TestCase):
    def test_revoked_speaker_serializes_with_proof_and_configuration_changes_invalidate(self):
        import psycopg
        from psycopg.types.json import Jsonb
        from queue import Queue
        from threading import Thread
        from time import sleep
        from services.memory.profile_evidence import issue
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app = 'evidence-access-race'
        config = {'memory_mode': 'standard', 'profile_evidence': {'enabled': True}}
        grant = {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u', 'persona': 'p',
                 'relation': 'r', 'channel': 'web', 'audience': 'private',
                 'speakers': [{'role': 'user', 'id': 'u'}]}
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': app, 'config_revision': 1, 'config': config, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                               'permissions': ['session.open', 'event.write', 'profile.evidence'], 'tenants': ['studio']}})
            register_contact(db, grant)
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        def post(path, data, key=None):
            return client.post('/v1/' + path, json=data, headers={'Authorization': 'Bearer ' + app} |
                               ({'Idempotency-Key': key} if key else {}))
        session = post('sessions', {'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p',
            'channel': 'web', 'audience': 'private'}}, 'open').json()
        event = post('sessions/' + session['session_id'] + '/events', {'write_ref': session['write_ref'],
            'policy_epoch': session['stamp']['policy_epoch'], 'branch_rev': session['stamp']['branch_rev'],
            'event': {'meta': {'event_id': 'e', 'turn_id': 't', 'source_id': 's', 'source_rev': 1,
                'role': 'user', 'speaker': 'u', 'origin': 'conversation',
                'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}, 'event')
        self.assertEqual(event.status_code, 200, event.text)
        from services.memory.profile_extraction import issue_candidates
        from services.memory.scope import ContactNotAuthorized
        definition = {'field': 'music.instrument', 'value_type': 'string',
                      'allowed_values': [], 'accept_hypothesis': True}
        proposal = {'field': 'music.instrument', 'value': 'альте', 'start': 11, 'end': 16}
        with psycopg.connect(dsn) as db:
            candidates = issue_candidates(db, app, 'studio', 'u', event.json()['source']['id'], 1,
                                          [proposal], [definition])
            self.assertEqual(candidates[0]['fact']['kind'], 'hypothesis')
        fact = {'field': 'music.instrument', 'value': 'альт', 'kind': 'stated_fact'}
        writer = psycopg.connect(dsn)
        proof = issue(writer, app, 'studio', 'u', event.json()['source']['id'], 1, fact, {})
        pending = Queue()
        outcomes = Queue()
        def revoke():
            try:
                with psycopg.connect(dsn) as db:
                    pending.put(db.info.backend_pid)
                    db.execute("DELETE FROM memory_speaker_grants WHERE app_id=%s AND role='user'", (app,))
                outcomes.put(None)
            except Exception as exc:
                outcomes.put(exc)
        thread = Thread(target=revoke, daemon=True)
        thread.start()
        try:
            pid = pending.get(timeout=5)
            with psycopg.connect(dsn) as monitor:
                for _ in range(100):
                    if monitor.execute('SELECT cardinality(pg_blocking_pids(%s))', (pid,)).fetchone()[0]:
                        break
                    sleep(0.02)
                else:
                    self.fail('speaker revocation did not wait for proof publication')
            writer.commit()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
            self.assertIsNone(outcomes.get(timeout=1))
            with psycopg.connect(dsn) as db, self.assertRaises(ContactNotAuthorized):
                issue_candidates(db, app, 'studio', 'u', event.json()['source']['id'], 1,
                                 [proposal], [definition])
        finally:
            writer.close()
            thread.join(timeout=5)
        now = db_now(dsn)
        body = {'user': 'u', 'proof': proof['proof'], 'fact': fact, 'qualifier': {}, 'purpose': 'read',
            'scope': {'tenant': 'studio', 'user': 'u', 'persona': 'p', 'relation': 'r', 'channel': 'web',
                      'audience': 'private', 'scene': None, 'branch': 'main'}, 'as_of': now, 'known_at': now}
        self.assertEqual(post('internal/evidence/check', body).json(), {'eligible': False})
        with psycopg.connect(dsn) as db:
            notices = db.execute('''SELECT dependency_id,action FROM memory_profile_source_notices
              WHERE app_id=%s''', (app,)).fetchall()
            self.assertEqual(set(notices), {(proof['dependency_id'], 'access_changed'),
                (candidates[0]['evidence']['dependency_id'], 'access_changed')})
            register_contact(db, grant)
        self.assertTrue(post('internal/evidence/check', body).json()['eligible'])
        with psycopg.connect(dsn) as db:
            db.execute('UPDATE applications SET config=%s WHERE app_id=%s',
                       (Jsonb(config | {'profile_evidence': {'enabled': False}}), app))
        self.assertEqual(post('internal/evidence/check', body).json(), {'eligible': False})
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute('''SELECT count(*) FROM memory_profile_source_notices
                WHERE app_id=%s AND dependency_id=%s AND action='access_changed' ''',
                (app, proof['dependency_id'])).fetchone()[0], 2)
            db.execute('UPDATE applications SET config=%s WHERE app_id=%s', (Jsonb(config), app))
            db.execute('DELETE FROM memory_scope_grants WHERE app_id=%s', (app,))
            self.assertGreaterEqual(db.execute('''SELECT count(*) FROM memory_profile_source_notices
                WHERE app_id=%s AND dependency_id=%s AND action='access_changed' ''',
                (app, proof['dependency_id'])).fetchone()[0], 4)
        ingest = {key: body[key] for key in ('user', 'proof', 'fact', 'qualifier', 'as_of', 'known_at')}
        response = client.post('/v1/internal/evidence/check-ingest', json=ingest,
            headers={'Authorization': 'Bearer ' + app, 'X-Expected-App': app, 'X-Expected-Tenant': 'studio'})
        self.assertEqual(response.json(), {'eligible': False})
        with psycopg.connect(dsn) as db:
            register_contact(db, grant)
        self.assertTrue(post('internal/evidence/check', body).json()['eligible'])
        with psycopg.connect(dsn) as db:
            before = db.execute('SELECT count(*) FROM memory_profile_source_notices WHERE app_id=%s', (app,)).fetchone()[0]
            db.execute('UPDATE memory_scope_grants SET grant_generation=gen_random_uuid() WHERE app_id=%s', (app,))
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_source_notices WHERE app_id=%s',
                                        (app,)).fetchone()[0], before + 2)
            db.rollback()
            db.execute("UPDATE credentials SET permissions=array_remove(permissions,'profile.evidence') WHERE app_id=%s", (app,))
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_source_notices WHERE app_id=%s',
                                        (app,)).fetchone()[0], before + 2)
            db.rollback()
            db.execute('DELETE FROM credential_tenants WHERE app_id=%s', (app,))
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_source_notices WHERE app_id=%s',
                                        (app,)).fetchone()[0], before + 2)
            db.rollback()

    def test_policy_changes_recheck_read_and_do_not_reopen_stale_ingest(self):
        import psycopg
        from services.memory.profile_evidence import issue
        from services.memory.scope import ContactNotAuthorized
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app = 'evidence-policy'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': app, 'config_revision': 1, 'config': {'memory_mode': 'standard',
                'allowed_memory_policies': ['standard', 'read-previous', 'off'], 'profile_evidence': {'enabled': True}},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'event.write', 'owner.manage',
                    'product.policy', 'profile.evidence'], 'tenants': ['studio']}})
            register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        def post(path, data, key=None):
            return client.post('/v1/' + path, json=data, headers={'Authorization': 'Bearer ' + app} |
                               ({'Idempotency-Key': key} if key else {}))
        opened = post('sessions', {'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p',
            'channel': 'web', 'audience': 'private'}}, 'open').json()
        sid = opened['session_id']
        saved = post('sessions/' + sid + '/events', {'write_ref': opened['write_ref'],
            'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': opened['stamp']['branch_rev'],
            'event': {'meta': {'event_id': 'e', 'turn_id': 't', 'source_id': 's', 'source_rev': 1,
                'role': 'user', 'speaker': 'u', 'origin': 'conversation',
                'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}}, 'event')
        self.assertEqual(saved.status_code, 200, saved.text)
        source = saved.json()['source']
        fact = {'field': 'music.instrument', 'value': 'альт', 'kind': 'stated_fact'}
        with psycopg.connect(dsn) as db:
            proof = issue(db, app, 'studio', 'u', source['id'], 1, fact, {})
        now = db_now(dsn)
        body = {'user': 'u', 'proof': proof['proof'], 'fact': fact, 'qualifier': {}, 'purpose': 'read',
            'scope': {'tenant': 'studio', 'user': 'u', 'persona': 'p', 'relation': 'r', 'channel': 'web',
                      'audience': 'private', 'scene': None, 'branch': 'main'}, 'as_of': now, 'known_at': now}
        def check(purpose):
            response = post('internal/evidence/check', body | {'purpose': purpose})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['eligible']
        def derived_ingest(data, path='check-ingest'):
            payload = {key: data[key] for key in ('user', 'proof', 'fact', 'qualifier', 'as_of', 'known_at')}
            response = client.post('/v1/internal/evidence/' + path, json=payload,
                headers={'Authorization': 'Bearer ' + app, 'X-Expected-App': app, 'X-Expected-Tenant': 'studio'})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()['eligible']
        version = saved.json()['stamp']['version']
        self.assertTrue(check('read'))
        self.assertTrue(check('ingest'))
        self.assertTrue(derived_ingest(body))
        self.assertTrue(derived_ingest(body, 'check-origin'))
        for mode, can_read in (('read-previous', True), ('off', False), ('standard', True)):
            changed = post('sessions/' + sid + '/commands', {'op': 'set_policy', 'policy_ref': mode,
                'if_version': version}, 'policy-' + mode)
            self.assertEqual(changed.status_code, 200, changed.text)
            version = changed.json()['stamp']['version']
            self.assertEqual(check('read'), can_read)
            self.assertEqual(derived_ingest(body, 'check-origin'), can_read)
            self.assertFalse(check('ingest'))
            self.assertFalse(derived_ingest(body))
            if mode != 'standard':
                with psycopg.connect(dsn) as db, self.assertRaises(ContactNotAuthorized):
                    issue(db, app, 'studio', 'u', source['id'], 1, fact, {})
        with psycopg.connect(dsn) as db:
            current_proof = issue(db, app, 'studio', 'u', source['id'], 1, fact, {})
        self.assertNotEqual(current_proof['proof'], proof['proof'])
        current_time = db_now(dsn)
        current = post('internal/evidence/check', body | {'proof': current_proof['proof'], 'purpose': 'ingest',
            'as_of': current_time, 'known_at': current_time})
        self.assertTrue(current.json()['eligible'], current.text)
        self.assertTrue(derived_ingest(body | {'proof': current_proof['proof'],
                                              'as_of': current_time, 'known_at': current_time}))
        forgotten = post('sessions/' + sid + '/commands', {'op': 'forget', 'area': 'relation',
            'if_version': version, 'target': {'source': source}}, 'forget')
        self.assertEqual(forgotten.status_code, 200, forgotten.text)
        self.assertFalse(check('read'))
        self.assertFalse(derived_ingest(body, 'check-origin'))
        current = post('internal/evidence/check', body | {'proof': current_proof['proof'], 'purpose': 'read',
            'as_of': current_time, 'known_at': current_time})
        self.assertFalse(current.json()['eligible'], current.text)
        self.assertFalse(derived_ingest(body | {'proof': current_proof['proof'],
                                               'as_of': current_time, 'known_at': current_time}))

    def test_proof_is_exact_scoped_temporal_and_revocable(self):
        import psycopg
        from services.memory.profile_evidence import issue
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app in ('evidence-a', 'evidence-b'):
                register(db, {'app_id': app, 'config_revision': 1,
                    'config': {'memory_mode': 'standard', 'profile_evidence': {'enabled': True}},
                    'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(),
                    'principal': 'backend', 'permissions': ['session.open', 'event.write', 'owner.manage',
                    'profile.evidence'], 'tenants': ['studio']}})
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                    'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': 'u'}]})
            register(db, {'app_id': 'evidence-a', 'config_revision': 1,
                'config': {'memory_mode': 'standard', 'profile_evidence': {'enabled': True}},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(b'evidence-unbound').hexdigest(),
                    'principal': 'unbound', 'permissions': ['profile.evidence'], 'tenants': ['studio']}})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        def post(app, path, body, key=None, extra=None):
            return client.post('/v1/' + path, json=body, headers={'Authorization': 'Bearer ' + app} |
                               ({'Idempotency-Key': key} if key else {}) | (extra or {}))
        opened = post('evidence-a', 'sessions', {'client_session': 'chat', 'select': {'user': 'u',
            'persona': 'p', 'channel': 'web', 'audience': 'private'}}, 'open')
        self.assertEqual(opened.status_code, 200, opened.text)
        session = opened.json()
        event = {'meta': {'event_id': 'e', 'turn_id': 't', 'source_id': 's', 'source_rev': 1,
            'role': 'user', 'speaker': 'u', 'origin': 'conversation',
            'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}
        saved = post('evidence-a', 'sessions/' + session['session_id'] + '/events',
            {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
             'branch_rev': session['stamp']['branch_rev'], 'event': event}, 'event')
        self.assertEqual(saved.status_code, 200, saved.text)
        source = saved.json()['source']
        fact = {'field': 'music.instrument', 'value': 'альт', 'kind': 'stated_fact'}
        with psycopg.connect(dsn) as db:
            before_proof = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        with psycopg.connect(dsn) as db:
            proof = issue(db, 'evidence-a', 'studio', 'u', source['id'], 1, fact, {})
            self.assertEqual(proof, issue(db, 'evidence-a', 'studio', 'u', source['id'], 1, fact, {}))
        now = db_now(dsn)
        body = {'user': 'u', 'proof': proof['proof'], 'fact': fact, 'qualifier': {}, 'purpose': 'ingest',
            'scope': {'tenant': 'studio', 'user': 'u', 'persona': 'p', 'relation': 'r', 'channel': 'web',
                      'audience': 'private', 'scene': None, 'branch': 'main'}, 'as_of': now, 'known_at': now}
        def check(app, data, extra=None):
            return post(app, 'internal/evidence/check', data, extra=extra)
        response = check('evidence-a', body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'eligible': True, 'dependency_id': proof['dependency_id'],
                                           'source_epoch': proof['source_epoch']})
        ingest = {key: body[key] for key in ('user', 'proof', 'fact', 'qualifier', 'as_of', 'known_at')}
        headers = {'X-Expected-App': 'evidence-a', 'X-Expected-Tenant': 'studio'}
        def check_ingest(data, token='evidence-a', extra=headers):
            return post(token, 'internal/evidence/check-ingest', data, extra=extra)
        self.assertEqual(check_ingest(ingest).json(), response.json())
        self.assertEqual(check_ingest(ingest, token='evidence-unbound').json(), {'eligible': False})
        self.assertEqual(check_ingest(ingest | {'user': 'other'}).json(), {'eligible': False})
        self.assertEqual(check_ingest(ingest, token='evidence-b', extra={
            'X-Expected-App': 'evidence-b', 'X-Expected-Tenant': 'studio'}).json(), {'eligible': False})
        self.assertEqual(check_ingest(ingest, token='evidence-b').status_code, 403)
        self.assertEqual(check_ingest(ingest | {'scope': body['scope']}).status_code, 400)
        self.assertEqual(check_ingest(ingest, extra={}).status_code, 400)
        self.assertEqual(check_ingest(ingest | {'fact': fact | {'value': 'скрипка'}}).json(), {'eligible': False})
        # Real HTTP transport, with the actual User Profile client and Memory
        # service sharing no in-process request shortcut.
        import json
        import socket
        import tempfile
        import threading
        import time
        import uvicorn
        from pathlib import Path
        from services.user_profile.memory_evidence_client import Evidence, check_ingest as remote_ingest
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(16)
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(client.app, log_level='error', lifespan='off'))
        worker = threading.Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        worker.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.02)
            self.assertTrue(server.started, 'Memory HTTP server did not start')
            with tempfile.TemporaryDirectory() as directory:
                routes = Path(directory) / 'routes.json'
                routes.write_text(json.dumps({'evidence-a': {'studio': 'evidence-a'}}))
                actual = remote_ingest(f'http://127.0.0.1:{port}', routes, 'evidence-a', 'studio', ingest)
                self.assertEqual(actual, Evidence(proof['dependency_id'], proof['source_epoch']))
        finally:
            server.should_exit = True
            worker.join(timeout=5)
            listener.close()
            self.assertFalse(worker.is_alive(), 'Memory HTTP server did not stop')
        for changed in (body | {'fact': fact | {'value': 'скрипка'}},
                        body | {'qualifier': {'domain': 'music'}},
                        body | {'known_at': before_proof},
                        body | {'known_at': '2000-01-01T00:00:00Z'}):
            result = check('evidence-a', changed)
            self.assertEqual(result.json(), {'eligible': False}, result.text)
        self.assertEqual(check('evidence-b', body).json(), {'eligible': False})
        self.assertEqual(check('evidence-a', body, {'X-Expected-App': 'evidence-b',
                                                   'X-Expected-Tenant': 'studio'}).status_code, 403)
        self.assertEqual(check('evidence-a', body | {'scope': body['scope'] | {'persona': 'other'}}).status_code, 403)
        # An aborted source mutation must not leak an invalidation event.
        with psycopg.connect(dsn) as db:
            db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s', (source['id'],))
            self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_source_notices WHERE app_id=%s',
                                        ('evidence-a',)).fetchone()[0], 1)
            db.rollback()
            db.execute('UPDATE memory_event_sources SET current_rev=current_rev+1 WHERE service_id=%s', (source['id'],))
            self.assertEqual(db.execute('SELECT action FROM memory_profile_source_notices WHERE app_id=%s',
                                        ('evidence-a',)).fetchall(), [('corrected',)])
            db.rollback()
            db.execute("UPDATE memory_pair_policies SET policy_epoch=policy_epoch+1 WHERE app_id='evidence-a'")
            self.assertEqual(db.execute('SELECT action FROM memory_profile_source_notices WHERE app_id=%s',
                                        ('evidence-a',)).fetchall(), [('access_changed',)])
            db.rollback()
        self.assertTrue(check('evidence-a', body).json()['eligible'])
        forgotten = post('evidence-a', 'sessions/' + session['session_id'] + '/commands',
            {'op': 'forget', 'area': 'relation', 'if_version': saved.json()['stamp']['version'],
             'target': {'source': source}}, 'forget')
        self.assertEqual(forgotten.status_code, 200, forgotten.text)
        self.assertEqual(check('evidence-a', body).json(), {'eligible': False})
        self.assertEqual(check_ingest(ingest).json(), {'eligible': False})
        with psycopg.connect(dsn) as db:
            notices = db.execute('''SELECT dependency_id,source_revision,source_epoch,action
              FROM memory_profile_source_notices WHERE app_id=%s''', ('evidence-a',)).fetchall()
        self.assertEqual(notices, [(proof['dependency_id'], 1, proof['source_epoch'], 'forgotten')])

        from services.common.register_subject import register_subject
        from services.memory.profile_notice_worker import run_once
        profile_dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        with psycopg.connect(profile_dsn) as db:
            migrate(db, 'user-profile')
            for app in ('evidence-a', 'evidence-b'):
                token = app + '-notice'
                register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(), 'principal': 'notice',
                    'permissions': ['memory.invalidate'], 'tenants': ['studio']}})
                register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'notice', 'user': 'u'})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': profile_dsn}):
            profile = TestClient(create_app())
        deliveries = []
        def deliver(root, token, message, key, app, tenant):
            result = profile.post('/v1/internal/source-changes', json=message,
                headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': key,
                         'X-Expected-App': app, 'X-Expected-Tenant': tenant})
            self.assertEqual(result.status_code, 200, result.text)
            deliveries.append((message, result.json()))
        def lost(*args):
            deliver(*args)
            raise TimeoutError('ack lost after commit')
        with psycopg.connect(dsn, autocommit=True) as db:
            routes = {('evidence-a', 'studio'): 'evidence-a-notice'}
            def wrong(root, token, message, key, app, tenant):
                result = profile.post('/v1/internal/source-changes', json=message,
                    headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': key,
                             'X-Expected-App': app, 'X-Expected-Tenant': tenant})
                self.assertEqual(result.status_code, 403, result.text)
                raise ValueError('wrong application')
            self.assertTrue(run_once(db, {('evidence-a', 'studio'): 'evidence-b-notice'}, 'unused', wrong))
            db.execute('UPDATE memory_profile_source_notices SET next_attempt=clock_timestamp() WHERE app_id=%s',
                       ('evidence-a',))
            self.assertTrue(run_once(db, routes, 'unused', lost))
            self.assertIsNone(db.execute('SELECT delivered_at FROM memory_profile_source_notices WHERE app_id=%s',
                                         ('evidence-a',)).fetchone()[0])
            db.execute('UPDATE memory_profile_source_notices SET next_attempt=clock_timestamp() WHERE app_id=%s',
                       ('evidence-a',))
            self.assertTrue(run_once(db, routes, 'unused', deliver))
            self.assertIsNotNone(db.execute('SELECT delivered_at FROM memory_profile_source_notices WHERE app_id=%s',
                                            ('evidence-a',)).fetchone()[0])
        self.assertEqual(deliveries[0], deliveries[1])
        with psycopg.connect(profile_dsn) as db:
            self.assertEqual(db.execute('''SELECT app_id,source_id,source_epoch,source_revision
                FROM user_profile_source_barriers WHERE app_id='evidence-a' ''').fetchall(),
                [('evidence-a', proof['dependency_id'], proof['source_epoch'], 1)])
