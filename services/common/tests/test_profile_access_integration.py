from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register, revoke
from services.common.register_subject import register_subject

PORT = os.environ.get('TEST_PG_PORT')


class ProfileAccessFailureTest(unittest.TestCase):
    def test_storage_error_logs_only_sqlstate(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        import psycopg
        from fastapi import HTTPException
        from services.user_profile.http import ChangeAccess, set_user_access

        request = SimpleNamespace(state=SimpleNamespace(profile_connect=lambda: nullcontext(object())))
        body = ChangeAccess.model_validate({'expected_profile_version': 0,
            'access': {'readers': {'mode': 'product_policy'}, 'allow_group': False, 'excluded_fields': []}})
        for error, state in ((psycopg.errors.DeadlockDetected('private value'), '40P01'),
                             (psycopg.OperationalError('private value'), 'unknown')):
            with self.subTest(state=state), patch('services.user_profile.access.set_access', side_effect=error):
                with self.assertLogs('services.user_profile.http', level='WARNING') as logs:
                    with self.assertRaises(HTTPException) as raised:
                        set_user_access('private-user', body, request, 'private-key', identity=object())
                self.assertEqual(raised.exception.status_code, 503)
                self.assertIn('SQLSTATE ' + state, logs.output[0])
                self.assertNotIn('private', ' '.join(logs.output))


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class ProfileAccessTest(unittest.TestCase):
    def test_access_change_while_notice_is_in_flight(self):
        import psycopg
        from threading import Event
        from services.user_profile.notice_worker import run_once

        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        token = 'access-notice-race'
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            register(db, {'app_id': token, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(), 'principal': 'backend',
                               'permissions': ['profile.manage'], 'tenants': ['studio']}})
            register_subject(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            app = create_app()
        client = TestClient(app)
        access = {'readers': {'mode': 'product_policy'}, 'allow_group': False, 'excluded_fields': []}
        headers = {'Authorization': 'Bearer ' + token, 'Idempotency-Key': 'first'}
        first = client.put('/v1/users/u7/access', headers=headers,
                           json={'expected_profile_version': 0, 'access': access})
        self.assertEqual(first.status_code, 200, first.text)
        entered, release = Event(), Event()
        def send(*_):
            entered.set()
            if not release.wait(10):
                raise TimeoutError('notice was not released')
        def worker():
            with psycopg.connect(dsn, autocommit=True) as db:
                return run_once(db, {(token, 'studio'): 'synthetic'}, 'http://unused', send=send)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(worker)
            try:
                self.assertTrue(entered.wait(10))
                second = client.put('/v1/users/u7/access', headers=headers | {'Idempotency-Key': 'second'},
                    json={'expected_profile_version': 1, 'access': access | {'excluded_fields': ['music.instrument']}})
                self.assertEqual(second.status_code, 200, second.text)
            finally:
                release.set()
            self.assertTrue(future.result(timeout=10))
        with psycopg.connect(dsn) as db:
            rows = db.execute('''SELECT profile_version,delivered_at IS NOT NULL FROM user_profile_outbox
                WHERE app_id=%s ORDER BY profile_version''', (token,)).fetchall()
        self.assertEqual(rows, [(1, True), (2, False)])

    def test_scope_cas_replay_and_atomic_outbox(self):
        import psycopg
        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            for app in ('access-a', 'access-b'):
                register(db, {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                                   'permissions': ['profile.manage'], 'tenants': ['studio']}})
                register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            app = create_app()
        client = TestClient(app)
        url = '/v1/users/u7/access'
        def headers(token, key=None):
            result = {'Authorization': 'Bearer ' + token}
            if key is not None:
                result['Idempotency-Key'] = key
            return result
        empty = {'readers': {'mode': 'product_policy'}, 'allow_group': False, 'excluded_fields': []}
        self.assertEqual(client.get(url, headers=headers('access-a')).json(), {'profile_version': 0, 'access': empty})
        self.assertEqual(client.get('/v1/users/unknown/access', headers=headers('access-a')).status_code, 403)
        limited = {'readers': {'mode': 'allowlist', 'personas': ['mira']}, 'allow_group': False,
                   'excluded_fields': ['music.instrument']}
        body = {'expected_profile_version': 0, 'access': limited}
        def put(token, command, key):
            return client.put(url, headers=headers(token, key), json=command)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: put('access-a', body, 'intent'), range(2)))
        self.assertTrue(all(r.status_code == 200 for r in responses), [(r.status_code, r.text) for r in responses])
        self.assertEqual(responses[0].json(), responses[1].json())
        self.assertEqual(responses[0].json(), {'profile_version': 1, 'access': limited})
        conflict = put('access-a', body | {'access': empty}, 'intent')
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json(), {'code': 'idempotency_conflict', 'message': 'Idempotency key conflicts with an earlier request'})
        self.assertEqual(put('access-a', body, 'stale').json()['code'], 'version_conflict')
        self.assertEqual(client.get(url, headers=headers('access-b')).json(), {'profile_version': 0, 'access': empty})
        self.assertEqual(put('access-b', body, 'intent').status_code, 200)
        second = {'expected_profile_version': 1, 'access': empty}
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda key: put('access-a', second, key), ['race-1', 'race-2']))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        malformed = second | {'access': limited | {'excluded_fields': ['x', 'x']}}
        error = put('access-a', malformed, 'bad')
        self.assertEqual(error.status_code, 400)
        self.assertEqual(set(error.json()), {'code', 'message'})
        self.assertEqual(put('access-a', second, '').status_code, 400)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM user_profile_outbox WHERE app_id='access-a'").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM user_profile_intentions WHERE app_id='access-a'").fetchone()[0], 2)
            revoke(db, hashlib.sha256(b'access-a').hexdigest())
        self.assertEqual(put('access-a', body, 'intent').status_code, 401)
