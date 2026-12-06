"""Real PostgreSQL checks for the private confirmation recovery journal."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import os
import unittest

import psycopg

from services.common.migrate import migrate
from services.common.identity import PostgresCredentialRegistry
from services.common.register import register as register_app
from services.common.register_subject import register_subject
from services.user_profile.access import IdempotencyConflict
from services.user_profile.confirmation_journal import (canonical_hash, coordinator_guard,
                                                        decide, register, resolved)
from services.user_profile.confirmation_recovery import run_once
from services.user_profile.request_gate import try_exclusive


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ConfirmationJournalTest(unittest.TestCase):
    def test_recovery_passes_blocked_application_across_pages(self):
        dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        first, second = ('gate-page-a','studio','u'), ('gate-page-b','studio','u')
        with psycopg.connect(dsn) as db:
            migrate(db,'user-profile')
            with db.transaction():
                for app in (first[0], second[0]):
                    db.execute("INSERT INTO applications VALUES (%s,1,'{}'::jsonb) ON CONFLICT DO NOTHING", (app,))
                for i in range(70):
                    key = f'blocked-{i:03}'
                    register(db,first,'owner',key,'claim',canonical_hash(key),canonical_hash(key))
                register(db,second,'owner','allowed','claim',canonical_hash('allowed'),canonical_hash('allowed'))
        with psycopg.connect(dsn,autocommit=True) as worker, psycopg.connect(dsn,autocommit=True) as cutover:
            self.assertTrue(try_exclusive(cutover,first[0]))
            sent=[]
            self.assertTrue(run_once(worker,{first[:2]:'a',second[:2]:'b'},
                lambda *args: sent.append(args) or 'aborted'))
            self.assertEqual(sent[0][1],second[0])
            self.assertEqual(worker.execute('''SELECT count(*) FROM user_profile_confirmation_decisions
                WHERE app_id=%s AND resolved_at IS NOT NULL''',(first[0],)).fetchone()[0],0)

    def test_recovery_scans_past_a_page_of_live_coordinators(self):
        dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        scope=('page-recovery','studio','u')
        with psycopg.connect(dsn) as db:
            migrate(db,'user-profile')
            with db.transaction():
                db.execute("INSERT INTO applications VALUES (%s,1,'{}'::jsonb) ON CONFLICT DO NOTHING", (scope[0],))
                for index in range(66):
                    key=f'key-{index:03}'
                    register(db,scope,'owner',key,'claim',canonical_hash(key),canonical_hash(key))
        with psycopg.connect(dsn,autocommit=True) as live, psycopg.connect(dsn,autocommit=True) as worker:
            with ExitStack() as guards:
                for index in range(65):
                    self.assertTrue(guards.enter_context(coordinator_guard(live,scope,'owner',f'key-{index:03}')))
                calls=[]
                with psycopg.connect(dsn,autocommit=True) as cutover:
                    self.assertTrue(try_exclusive(cutover,scope[0]))
                    self.assertFalse(run_once(worker,{scope[:2]:'token'},lambda *args: calls.append(args)))
                def send(*args):
                    with psycopg.connect(dsn,autocommit=True) as cutover:
                        self.assertFalse(try_exclusive(cutover,scope[0]))
                    calls.append(args)
                    return 'aborted'
                self.assertTrue(run_once(worker,{scope[:2]:'token'},send))
                self.assertEqual(len(calls),1)
                self.assertEqual(worker.execute('''SELECT intention_key FROM user_profile_confirmation_decisions
                  WHERE app_id=%s AND resolved_at IS NOT NULL''',(scope[0],)).fetchone()[0],'key-065')

    def test_recovery_skips_live_coordinator_and_retries_uncertain_commit(self):
        dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        scope = ('recover-app','studio','u')
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            with db.transaction():
                db.execute("INSERT INTO applications VALUES (%s,1,'{}'::jsonb) ON CONFLICT DO NOTHING", (scope[0],))
                for key in ('live','commit'):
                    register(db, scope, 'owner', key, 'claim', canonical_hash(key), canonical_hash(key))
                decide(db, scope, 'owner', 'commit', 'commit')
        calls=[]
        def uncertain(*args):
            calls.append(args)
            raise TimeoutError()
        with psycopg.connect(dsn,autocommit=True) as live, psycopg.connect(dsn,autocommit=True) as worker:
            with coordinator_guard(live, scope, 'owner', 'live'):
                self.assertTrue(run_once(worker, {scope[:2]:'token'}, uncertain))
                self.assertEqual(calls[0][-1], 'commit')
                row=worker.execute('''SELECT decision,resolved_at,attempts FROM user_profile_confirmation_decisions
                  WHERE app_id=%s AND intention_key='commit' ''',(scope[0],)).fetchone()
                self.assertEqual(row, ('commit',None,1))
                self.assertFalse(run_once(worker, {scope[:2]:'token'}, uncertain))
            def succeed(*args):
                calls.append(args)
                return 'aborted' if args[-1]=='abort' else 'committed'
            self.assertTrue(run_once(worker, {scope[:2]:'token'}, succeed))
            self.assertEqual(calls[-1][-1], 'abort')
            worker.execute('''UPDATE user_profile_confirmation_decisions SET next_attempt=clock_timestamp()
              WHERE app_id=%s AND intention_key='commit' ''',(scope[0],))
            self.assertFalse(run_once(worker, {('different-app','studio'):'token'}, succeed))
            self.assertTrue(run_once(worker, {scope[:2]:'token'}, lambda *args: 'missing'))
            self.assertIsNone(worker.execute('''SELECT resolved_at FROM user_profile_confirmation_decisions
              WHERE app_id=%s AND intention_key='commit' ''',(scope[0],)).fetchone()[0])
            worker.execute('''UPDATE user_profile_confirmation_decisions SET next_attempt=clock_timestamp()
              WHERE app_id=%s AND intention_key='commit' ''',(scope[0],))
            self.assertTrue(run_once(worker, {scope[:2]:'token'}, succeed))
            self.assertFalse(run_once(worker, {scope[:2]:'token'}, succeed))
            rows=worker.execute('''SELECT intention_key,decision,resolved_at IS NOT NULL
              FROM user_profile_confirmation_decisions WHERE app_id=%s ORDER BY intention_key''',(scope[0],)).fetchall()
            self.assertEqual(rows,[('commit','commit',True),('live','abort',True)])

    def test_erasure_aborts_only_pending_for_subject(self):
        from services.user_profile.erase import erase_profile
        dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        app = 'confirmation-erasure'
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            register_app(db, {'app_id':app, 'config_revision':1, 'config':{}, 'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(), 'principal':'owner',
                              'permissions':['profile.erase'], 'tenants':['studio']}})
            register_subject(db, {'app_id':app, 'tenant':'studio', 'principal':'owner', 'user':'u'})
            scope = (app, 'studio', 'u')
            with db.transaction():
                for key in ('pending', 'committed'):
                    register(db, scope, 'owner', key, 'claim', canonical_hash(key), canonical_hash(key))
                decide(db, scope, 'owner', 'committed', 'commit')
        identity = PostgresCredentialRegistry(lambda: psycopg.connect(dsn)).authenticate('Bearer '+app)
        with psycopg.connect(dsn) as db:
            self.assertEqual(erase_profile(db, identity, 'u', {'expected_profile_version':0}, 'erase')['state'], 'erased')
        with psycopg.connect(dsn) as db:
            rows = dict(db.execute('''SELECT intention_key,decision FROM user_profile_confirmation_decisions
              WHERE app_id=%s''', (app,)).fetchall())
            self.assertEqual(rows, {'pending':'abort', 'committed':'commit'})
            with self.assertRaises(IdempotencyConflict), db.transaction():
                decide(db, scope, 'owner', 'pending', 'commit')

    def test_isolation_atomic_decision_recovery_and_guard(self):
        dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
        a, b = ('a', 'studio', 'user'), ('b', 'studio', 'user')
        command, evidence = canonical_hash({'command': 'confirm'}), canonical_hash({'fact': 'private'})
        def registration(db, scope, payload=evidence):
            return register(db, scope, 'owner', 'same-key', 'claim', command, payload)
        with psycopg.connect(dsn, autocommit=True) as guard, psycopg.connect(dsn) as db:
            with coordinator_guard(guard, a, 'owner', 'same-key') as acquired:
                self.assertTrue(acquired)
                with db.transaction():
                    aid, decision, stamp = registration(db, a)
                    bid, _, _ = registration(db, b)
                self.assertNotEqual(aid, bid)
                self.assertEqual((decision, stamp), ('pending', None))
                def competing():
                    with psycopg.connect(dsn, autocommit=True) as other:
                        with coordinator_guard(other, a, 'owner', 'same-key', wait=False) as got:
                            return got
                with ThreadPoolExecutor(max_workers=1) as pool:
                    self.assertFalse(pool.submit(competing).result(timeout=5))
                with self.assertRaises(IdempotencyConflict), db.transaction():
                    registration(db, a, canonical_hash({'fact': 'changed'}))
                # A failure of the claim write also rolls back its decision.
                with self.assertRaises(RuntimeError), db.transaction():
                    decide(db, a, 'owner', 'same-key', 'commit')
                    raise RuntimeError('simulated claim transaction failure')
                with db.transaction():
                    self.assertEqual(registration(db, a)[1], 'pending')
                    decide(db, a, 'owner', 'same-key', 'abort')
                    self.assertIsNotNone(resolved(db, a, 'owner', 'same-key', 'abort'))
                with self.assertRaises(IdempotencyConflict), db.transaction():
                    decide(db, a, 'owner', 'same-key', 'commit')
                with db.transaction():
                    self.assertEqual(registration(db, b)[1], 'pending')
                    decide(db, b, 'owner', 'same-key', 'commit')
            with coordinator_guard(guard, a, 'owner', 'same-key', wait=False) as acquired:
                self.assertTrue(acquired)
        with psycopg.connect(dsn) as db:
            with db.transaction():
                self.assertEqual(registration(db, b)[1], 'commit')
                self.assertIsNotNone(resolved(db, b, 'owner', 'same-key', 'commit'))
            stored = db.execute('''SELECT command_hash,evidence_hash FROM user_profile_confirmation_decisions
              WHERE app_id IN ('a','b')''').fetchall()
            self.assertEqual(len(stored), 2)
            self.assertTrue(all(b'private' not in bytes(value) for row in stored for value in row))
