"""Personal Profile provisioning is scoped, retryable and never re-grants."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class PersonalProfileTest(unittest.TestCase):
    def test_allowed_fields_concurrency_and_no_regrant(self):
        import psycopg
        from psycopg.types.json import Jsonb
        app = 'personal-' + uuid4().hex
        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        policy = {'enabled': True, 'tenants': ['studio'], 'personas': ['mira', 'other'],
                  'reader': 'reader', 'writer': 'writer', 'notice': 'notice',
                  'fields': ['human.name'], 'initiative': False}
        config = {'personal_profile_provision': policy}
        tokens = {}
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            for principal, permissions in (
                ('provisioner', ['profile.personal.provision']), ('reader', ['profile.project']),
                ('writer', ['profile.write', 'profile.delegate']), ('notice', ['memory.invalidate']),
            ):
                token = app + '-' + principal
                tokens[principal] = token
                register(db, {'app_id': app, 'config_revision': 1, 'config': config, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(), 'principal': principal,
                                   'permissions': permissions, 'tenants': ['studio']}})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        self.addCleanup(client.close)
        body = {'tenant': 'studio', 'user': 'new-user', 'persona': 'mira', 'relation': 'pair'}

        def provision(value, key, role='provisioner'):
            return client.post('/v1/personal-projections', json=value, headers={
                'Authorization': 'Bearer ' + tokens[role], 'Idempotency-Key': key})

        self.assertEqual(provision(body, 'no-right', 'reader').status_code, 403)
        self.assertEqual(provision(body | {'tenant': 'foreign'}, 'bad-tenant').status_code, 403)
        self.assertEqual(provision(body | {'persona': 'unknown'}, 'bad-persona').status_code, 403)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = [future.result() for future in [pool.submit(provision, body, 'key-a'),
                                                              pool.submit(provision, body, 'key-b')]]
        self.assertEqual((first.status_code, second.status_code), (200, 200), (first.text, second.text))
        self.assertEqual(first.json(), second.json())
        self.assertEqual(provision(body, 'key-a').status_code, 200)
        self.assertEqual(provision(body | {'relation': 'different'}, 'key-a').status_code, 409)
        self.assertEqual(provision(body | {'relation': 'different'}, 'new-key').status_code, 403)
        self.assertEqual(provision(body | {'persona': 'other', 'relation': 'other-pair'}, 'other').status_code, 200)

        # A requested field outside the grant stays private, including on an
        # unfiltered view. The extra memory-backed fact must not trigger an
        # evidence request when its field is outside the grant.
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE user_profile_state SET profile_version=1 WHERE app_id=%s AND user_id='new-user'", (app,))
            for suffix, field, value, basis in (
                ('name', 'human.name', 'Лина', {'type': 'setting', 'form_id': 'name'}),
                ('job', 'human.profession', 'инженер', {'type': 'setting', 'form_id': 'job'}),
                ('memory', 'music.instrument', 'альт', {'type': 'memory', 'proofs': ['private-proof']}),
            ):
                claim = app + suffix
                db.execute("INSERT INTO user_profile_claims(claim_id,app_id,tenant_id,user_id,current_revision) VALUES (%s,%s,'studio','new-user',1)", (claim, app))
                db.execute('''INSERT INTO user_profile_claim_revisions
                  (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
                  VALUES (%s,1,1,'active',%s,%s,%s,'deny')''',
                  (claim, Jsonb({'field': field, 'value': value, 'kind': 'stated_fact'}), Jsonb({}), Jsonb(basis)))
        with psycopg.connect(dsn) as db:
            now = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        view = {'read_id': 'all', 'scope': {'tenant': 'studio', 'user': 'new-user', 'persona': 'mira',
            'relation': 'pair', 'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main'},
            'as_of': now, 'known_at': now, 'mode': 'live'}
        with patch('services.user_profile.memory_admission.check_evidence', side_effect=AssertionError('unexpected evidence read')):
            response = client.post('/v1/users/new-user/views', json=view,
                                   headers={'Authorization': 'Bearer ' + tokens['reader']})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item['field'] for item in response.json()['features']], ['human.name'])

        with psycopg.connect(dsn) as db:
            db.execute("DELETE FROM user_profile_projection_grants WHERE app_id=%s AND user_id='new-user' AND persona='mira'", (app,))
        self.assertEqual(provision(body, 'key-a').status_code, 403)
        self.assertEqual(provision(body, 'late-retry').status_code, 403)

        if os.environ.get('TEST_TARGET_PG_PORT'):
            from services.user_profile.request_gate import close_for_transfer
            from services.user_profile.transfer_copy import copy_closed_app_to_store
            from services.common.python_app import open_profile_connection
            target = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_TARGET_PG_PORT']}/companion_user_profile"
            with psycopg.connect(target) as db:
                migrate(db, 'user-profile')
            with psycopg.connect(dsn, autocommit=True) as db:
                self.assertTrue(close_for_transfer(db, app))
            with psycopg.connect(dsn) as source, psycopg.connect(target) as dest, psycopg.connect(target, autocommit=True) as allocator:
                copy_closed_app_to_store(source, dest, allocator, app)
            with psycopg.connect(target) as db:
                db.execute('UPDATE user_profile_transfer_gates SET closed=false WHERE app_id=%s', (app,))
                self.assertEqual(db.execute('SELECT count(*) FROM user_profile_personal_intentions WHERE app_id=%s', (app,)).fetchone()[0], 3)
                self.assertEqual(db.execute('SELECT allowed_fields FROM user_profile_projection_grants WHERE app_id=%s AND persona=%s',
                                            (app, 'other')).fetchone()[0], ['human.name'])
            client.app.state.profile_connector = lambda selected: lambda: open_profile_connection(target, selected)
            self.assertEqual(provision(body, 'late-after-transfer').status_code, 403)
