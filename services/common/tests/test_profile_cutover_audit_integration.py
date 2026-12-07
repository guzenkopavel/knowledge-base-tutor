import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register, revoke
from services.common.register_subject import register_subject
from services.user_profile.cutover_audit import audit
from services.user_profile.transfer_inventory import inventory
from services.user_profile.transfer_compare import compare
from services.user_profile import transfer_compare
from services.user_profile.request_gate import try_exclusive, try_shared, close_for_transfer, guard_operator
from services.user_profile.commit_clock import capture_pending, CommitTimeUnavailable
from services.user_profile.publish_dictionary import publish_dictionary
from services.user_profile.register_projection import register_projection

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class ProfileCutoverAuditTest(unittest.TestCase):
    def test_scoped_hazards_and_no_cutover_authorization(self):
        import psycopg
        dsn = f'postgresql://companion_user_profile:test-user@127.0.0.1:{PORT}/companion_user_profile'
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            for name in ('audit-a', 'audit-b'):
                register(db, {'app_id': name, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(name.encode()).hexdigest(), 'principal': 'backend',
                                   'permissions': ['profile.write'], 'tenants': ['studio']}})
                register_subject(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        with psycopg.connect(dsn, autocommit=True) as live, psycopg.connect(dsn, autocommit=True) as cutover:
            self.assertTrue(try_shared(live, 'audit-a'))
            self.assertFalse(try_exclusive(cutover, 'audit-a'))
            self.assertTrue(try_exclusive(cutover, 'audit-b'))
        # Releasing the in-flight request permits exclusive admission. App B
        # remains usable while A is gated, without creating a claim.
        with psycopg.connect(dsn, autocommit=True) as cutover:
            self.assertTrue(try_exclusive(cutover, 'audit-a'))
            payload = {'expected_profile_version': 99, 'input': {
                'fact': {'field': 'music.instrument', 'value': 'private-value', 'kind': 'stated_fact'},
                'basis': {'type': 'setting', 'form_id': 'form'}}}
            for name, expected in (('audit-a', 503), ('audit-b', 409)):
                gated = client.post('/v1/users/u7/claims', headers={'Authorization': 'Bearer ' + name,
                    'Idempotency-Key': 'gate-check'}, json=payload)
                self.assertEqual(gated.status_code, expected, gated.text)
        entered, release = Event(), Event()
        base_factory = client.app.state.profile_connector
        def pause_request(app_id):
            connect = base_factory(app_id)
            calls = 0
            def paused_connect():
                nonlocal calls
                calls += 1
                if app_id == 'audit-a' and calls == 2:
                    entered.set()
                    if not release.wait(10):
                        raise TimeoutError('test request was not released')
                return connect()
            return paused_connect
        client.app.state.profile_connector = pause_request
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(client.post, '/v1/users/u7/claims', headers={
                    'Authorization': 'Bearer audit-a', 'Idempotency-Key': 'inflight'}, json=payload)
                try:
                    self.assertTrue(entered.wait(10))
                    with psycopg.connect(dsn, autocommit=True) as cutover:
                        self.assertFalse(try_exclusive(cutover, 'audit-a'))
                        self.assertTrue(try_exclusive(cutover, 'audit-b'))
                finally:
                    release.set()
                self.assertEqual(pending.result(timeout=10).status_code, 409)
            with psycopg.connect(dsn, autocommit=True) as cutover:
                self.assertTrue(try_exclusive(cutover, 'audit-a'))
        finally:
            client.app.state.profile_connector = base_factory
        connected_apps = []
        resolved_apps = []
        original_factory = client.app.state.profile_connector
        def record_factory(app_id):
            resolved_apps.append(app_id)
            factory = original_factory(app_id)
            def connect():
                connected_apps.append(app_id)
                # A route update after the first connection must not redirect
                # the remaining connections belonging to this request.
                client.app.state.profile_connector = lambda _app: (_ for _ in ()).throw(ValueError('route changed'))
                return factory()
            return connect
        client.app.state.profile_connector = record_factory
        for name in ('audit-a', 'audit-b'):
            client.app.state.profile_connector = record_factory
            connected_apps.clear()
            resolved_apps.clear()
            response = client.post('/v1/users/u7/claims', headers={'Authorization': 'Bearer ' + name,
                'Idempotency-Key': 'create'}, json={'expected_profile_version': 0, 'input': {
                    'fact': {'field': 'music.instrument', 'value': 'private-value', 'kind': 'stated_fact'},
                    'basis': {'type': 'setting', 'form_id': 'form'}}})
            self.assertEqual(response.status_code, 201, response.text)
            self.assertGreaterEqual(len(connected_apps), 2)
            self.assertEqual(set(connected_apps), {name})
            self.assertEqual(resolved_apps, [name])
        unavailable = client.post('/v1/users/u7/claims', headers={'Authorization': 'Bearer audit-b',
            'Idempotency-Key': 'unavailable'}, json={'expected_profile_version': 1, 'input': {
                'fact': {'field': 'music.instrument', 'value': 'private-value', 'kind': 'stated_fact'},
                'basis': {'type': 'setting', 'form_id': 'form'}}})
        self.assertEqual(unavailable.status_code, 503)
        self.assertNotIn('route changed', unavailable.text)
        with psycopg.connect(dsn, autocommit=True) as cutover:
            self.assertTrue(try_exclusive(cutover, 'audit-b'))
        client.app.state.profile_connector = original_factory
        # Even if a request's separate gate session disappears, a working
        # profile connection keeps closure from passing it.
        with psycopg.connect(dsn,autocommit=True) as gate, original_factory('audit-a')() as active, \
             psycopg.connect(dsn,autocommit=True) as control:
            self.assertTrue(try_shared(gate, 'audit-a'))
            gate.close()  # Simulate losing the separate request gate session.
            self.assertFalse(close_for_transfer(control, 'audit-a'))
        with psycopg.connect(dsn,autocommit=True) as control:
            self.assertTrue(close_for_transfer(control, 'audit-a'))
        # The durable state survives the control connection and does not close B.
        for name, expected in (('audit-a',503), ('audit-b',409)):
            result = client.post('/v1/users/u7/claims', headers={'Authorization':'Bearer '+name,
                'Idempotency-Key':'closed'}, json=payload)
            self.assertEqual(result.status_code, expected, result.text)
        projection = {'app_id':'audit-a', 'tenant':'studio', 'principal':'backend', 'user':'u7',
            'persona':'p', 'relation':'r', 'channel':'web', 'audience':'private', 'scene':None,
            'branch':'main', 'allow_initiative':False}
        manifest = {'app_id':'audit-a', 'config_revision':1, 'config':{}, 'tenants':['studio'],
            'credential': {'sha256':hashlib.sha256(b'audit-a').hexdigest(), 'principal':'backend',
                           'permissions':['profile.write'], 'tenants':['studio']}}
        with psycopg.connect(dsn) as admin:
            fields = admin.execute("SELECT fields FROM profile_dictionary_revisions WHERE app_id='audit-a' AND is_current").fetchone()[0]
        operations = [lambda db: register(db,manifest),
            lambda db: revoke(db,hashlib.sha256(b'audit-a').hexdigest()),
            lambda db: register_subject(db,{'app_id':'audit-a','tenant':'studio','principal':'backend','user':'u8'}),
            lambda db: publish_dictionary(db,{'app_id':'audit-a','expected_revision':1,'fields':fields}),
            lambda db: register_projection(db,projection,revoke=True)]
        for operation in operations:
            with psycopg.connect(dsn) as admin, self.assertRaises(ValueError):
                operation(admin)
        with psycopg.connect(dsn) as admin:
            register_subject(admin,{'app_id':'audit-b','tenant':'studio','principal':'backend','user':'u8'})
            register_projection(admin,projection | {'app_id':'audit-b'},revoke=True)
        with psycopg.connect(dsn,autocommit=True) as admin, psycopg.connect(dsn,autocommit=True) as cutover:
            with admin.transaction():
                register_subject(admin,{'app_id':'audit-b','tenant':'studio','principal':'backend','user':'u8'})
                self.assertFalse(close_for_transfer(cutover,'audit-b'))
            self.assertTrue(try_exclusive(cutover,'audit-b'))
        with psycopg.connect(dsn,autocommit=True) as stale, psycopg.connect(dsn,autocommit=True) as cutover:
            with self.assertRaises(psycopg.errors.SerializationFailure):
                with stale.transaction():
                    stale.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                    stale.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='audit-b'").fetchone()
                    self.assertTrue(close_for_transfer(cutover,'audit-b'))
                    guard_operator(stale,'audit-b')
            cutover.execute("UPDATE user_profile_transfer_gates SET closed=false WHERE app_id='audit-b'")
        with psycopg.connect(dsn,autocommit=True) as control:
            self.assertEqual(control.execute("SELECT epoch FROM user_profile_transfer_gates WHERE app_id='audit-a'").fetchone()[0],1)
            # Test setup only; production reopening requires a cutover protocol.
            control.execute("UPDATE user_profile_transfer_gates SET closed=false WHERE app_id='audit-a'")
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE user_profile_outbox SET delivered_at=clock_timestamp() WHERE app_id='audit-b'")
            db.execute("""UPDATE user_profile_outbox SET lease_id=gen_random_uuid(),
                lease_until=clock_timestamp()+interval '5 minutes' WHERE app_id='audit-a'""")
            db.execute('''UPDATE user_profile_commit_ledger SET committed_at=NULL,capture_error='test'
                WHERE transaction_id IN (SELECT r.commit_transaction FROM user_profile_claim_revisions r
                JOIN user_profile_claims c ON c.claim_id=r.claim_id WHERE c.app_id='audit-a')''')
            db.execute('''INSERT INTO user_profile_confirmation_decisions
                (app_id,tenant_id,user_id,principal,intention_key,claim_id,intent_id,command_hash,evidence_hash)
                VALUES ('audit-a','studio','u7','backend','intent','claim','intent',%s,%s)''', (bytes(32), bytes(32)))
        with psycopg.connect(dsn) as db:
            a = audit(db, 'audit-a')
            self.assertEqual(a, {'unresolved_confirmations': 1, 'undelivered_notices': 1,
                'active_notice_leases': 1, 'database_prepared_transactions': 0,
                'unconfirmed_commit_times': 1, 'commit_time_errors': 1, 'authorizes_cutover': False})
            self.assertNotIn('private-value', str(a))
        with psycopg.connect(dsn) as db:
            self.assertEqual(audit(db, 'audit-b'), {'unresolved_confirmations': 0, 'undelivered_notices': 0,
                'active_notice_leases': 0, 'database_prepared_transactions': 0,
                'unconfirmed_commit_times': 0, 'commit_time_errors': 0, 'authorizes_cutover': False})
        # The count is database-wide, not falsely attributed to app B.
        with psycopg.connect(dsn, autocommit=True) as prepared:
            if int(prepared.execute("SHOW max_prepared_transactions").fetchone()[0]) > 0:
                prepared.execute('BEGIN')
                prepared.execute('SELECT 1')
                prepared.execute("PREPARE TRANSACTION 'cutover-audit-test'")
                try:
                    with psycopg.connect(dsn) as db:
                        result = audit(db, 'audit-b')
                        self.assertEqual(result['database_prepared_transactions'], 1)
                        self.assertEqual(result['active_notice_leases'], 0)
                        self.assertFalse(result['authorizes_cutover'])
                finally:
                    prepared.execute("ROLLBACK PREPARED 'cutover-audit-test'")
        with psycopg.connect(dsn) as db, self.assertRaises(ValueError):
            audit(db, 'missing-app')
        with psycopg.connect(dsn,autocommit=True) as db, psycopg.connect(dsn,autocommit=True) as cutover:
            # Other modules share this disposable database in the full suite.
            capture_pending(db,limit=4096)
            db.execute('''UPDATE user_profile_commit_ledger SET committed_at=NULL,capture_error=NULL
                WHERE transaction_id IN (SELECT r.commit_transaction FROM user_profile_claim_revisions r
                    JOIN user_profile_claims c USING (claim_id) WHERE c.app_id IN ('audit-a','audit-b'))''')
            a_xid = db.execute('''SELECT r.commit_transaction::text FROM user_profile_claim_revisions r
                JOIN user_profile_claims c USING (claim_id) WHERE c.app_id='audit-a' ''').fetchone()[0]
            self.assertTrue(try_exclusive(cutover, 'audit-a'))
            self.assertEqual(capture_pending(db,limit=1), 1)
            self.assertIsNone(db.execute('SELECT committed_at FROM user_profile_commit_ledger WHERE transaction_id=%s::xid8',
                                         (a_xid,)).fetchone()[0])
            self.assertEqual(db.execute('''SELECT count(*) FROM user_profile_commit_ledger l
                JOIN user_profile_claim_revisions r ON r.commit_transaction=l.transaction_id
                JOIN user_profile_claims c USING (claim_id)
                WHERE c.app_id='audit-b' AND l.committed_at IS NOT NULL''').fetchone()[0],1)
            with self.assertRaises(CommitTimeUnavailable):
                capture_pending(db,transaction_id=a_xid)
        added = client.post('/v1/users/u7/claims', headers={'Authorization':'Bearer audit-b',
            'Idempotency-Key':'another'}, json={'expected_profile_version':1, 'input':{
                'fact':{'field':'human.name','value':'different-private-value','kind':'stated_fact'},
                'basis':{'type':'setting','form_id':'another'}}})
        self.assertEqual(added.status_code, 201, added.text)
        with psycopg.connect(dsn) as db:
            result = inventory(db, 'audit-a')
            self.assertEqual(result['counts']['user_profile_claims'], 1)
            self.assertEqual(result['counts']['user_profile_claim_revisions'], 1)
            self.assertEqual(result['counts']['user_profile_commit_ledger'], 1)
            self.assertEqual(result['counts']['credentials'], 1)
            self.assertFalse(result['authorizes_cutover'])
            self.assertNotIn('private-value', str(result))
        with psycopg.connect(dsn) as db:
            counts_b = inventory(db, 'audit-b')['counts']
            self.assertEqual(counts_b['user_profile_claims'], 2)
            self.assertEqual(counts_b['user_profile_claim_revisions'], 2)
            self.assertEqual(counts_b['user_profile_commit_ledger'], 2)
        with psycopg.connect(dsn) as source, psycopg.connect(dsn) as target:
            result = compare(source, target, 'audit-a')
            self.assertTrue(all(table['identical'] for table in result['tables'].values()))
            self.assertTrue(result['commit_boundary_identical'])
            self.assertFalse(result['authorizes_cutover'])
            self.assertNotIn('private-value', str(result))
        original = transfer_compare.inventory_in_snapshot
        calls = 0
        def mutate_between_snapshots(connection, app_id):
            nonlocal calls
            calls += 1
            if calls == 2:
                with psycopg.connect(dsn) as concurrent:
                    concurrent.execute("UPDATE applications SET config_revision=config_revision+1 WHERE app_id='audit-a'")
            return original(connection, app_id)
        with psycopg.connect(dsn) as source, psycopg.connect(dsn) as target, \
             patch.object(transfer_compare, 'inventory_in_snapshot', side_effect=mutate_between_snapshots):
            result = compare(source, target, 'audit-a')
            self.assertEqual(result['tables']['applications'],
                {'source_count': 1, 'destination_count': 1, 'identical': False})
            self.assertFalse(result['authorizes_cutover'])
        with psycopg.connect(dsn) as db:
            db.execute('CREATE TABLE profile_unknown_transfer_test (id integer)')
        try:
            with psycopg.connect(dsn) as db, self.assertRaises(ValueError):
                inventory(db, 'audit-a')
        finally:
            with psycopg.connect(dsn) as db:
                db.execute('DROP TABLE profile_unknown_transfer_test')
