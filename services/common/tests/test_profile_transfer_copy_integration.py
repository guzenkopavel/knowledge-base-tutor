import hashlib
import os
import unittest
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app, open_profile_connection
from services.common.register import register
from services.common.register_subject import register_subject
from services.user_profile.request_gate import close_for_transfer
from services.user_profile.transfer_copy import copy_closed_app_to_empty
from services.user_profile import transfer_copy
from services.user_profile.transfer_compare import compare
from services.user_profile.notice_worker import run_once
from services.user_profile.confirmation_recovery import run_once as recover_once
from services.user_profile.confirmation_journal import register as register_decision, canonical_hash


@unittest.skipUnless(os.environ.get('TEST_TARGET_PG_PORT'), 'requires two disposable PostgreSQL servers')
class ProfileTransferCopyTest(unittest.TestCase):
    def test_restriction_and_revoked_snapshot_survive_transfer(self):
        import psycopg
        from services.user_profile.register_projection import register_projection
        def dsn(port):
            return f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        source, target = dsn(os.environ['TEST_PG_PORT']), dsn(os.environ['TEST_TARGET_PG_PORT'])
        app='restricted-transfer'
        for url in (source,target):
            with psycopg.connect(url) as db:
                migrate(db,'user-profile')
        with psycopg.connect(source) as db:
            register(db, {'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                    'permissions':['profile.write','profile.manage','profile.project'],'tenants':['studio']}})
            register_subject(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
            register_projection(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private','scene':None,
                'branch':'main','allow_initiative':False})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'user-profile','DATABASE_URL':source}):
            client=TestClient(create_app())
        auth={'Authorization':'Bearer '+app}
        created=client.post('/v1/users/u/claims',headers=auth | {'Idempotency-Key':'claim'},json={
            'expected_profile_version':0,'input':{'fact':{'field':'human.name','value':'Лина','kind':'stated_fact'},
            'basis':{'type':'setting','form_id':'name'}}})
        self.assertEqual(created.status_code,201,created.text)
        with psycopg.connect(source) as db:
            now=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        view={'read_id':'restricted-before','scope':{'tenant':'studio','user':'u','persona':'p','relation':'r',
            'channel':'web','audience':'private','scene':None,'branch':'main'},'as_of':now,'known_at':now,'mode':'live'}
        original=client.post('/v1/users/u/views',headers=auth,json=view)
        self.assertEqual(original.status_code,200,original.text)
        self.assertEqual([item['value'] for item in original.json()['features']],['Лина'])
        access={'expected_profile_version':1,'access':{'readers':{'mode':'product_policy'},
            'allow_group':False,'excluded_fields':['human.name']}}
        receipt=client.put('/v1/users/u/access',headers=auth | {'Idempotency-Key':'restrict'},json=access)
        self.assertEqual(receipt.status_code,200,receipt.text)
        previous=view | {'profile_snapshot':original.json()['profile_snapshot']}
        self.assertEqual(client.post('/v1/users/u/views',headers=auth,json=previous).status_code,409)
        with psycopg.connect(source) as db:
            db.execute('UPDATE user_profile_outbox SET delivered_at=clock_timestamp() WHERE app_id=%s',(app,))
        with psycopg.connect(source,autocommit=True) as db:
            self.assertTrue(close_for_transfer(db,app))
        with psycopg.connect(source) as src, psycopg.connect(target) as dst, \
             psycopg.connect(target,autocommit=True) as allocator:
            copy_closed_app_to_empty(src,dst,allocator,app)
        with psycopg.connect(target) as db:
            db.execute('UPDATE user_profile_transfer_gates SET closed=false WHERE app_id=%s',(app,))
        client.app.state.profile_connector=lambda selected: lambda: open_profile_connection(target,selected)
        stale=client.post('/v1/users/u/views',headers=auth,json=previous)
        self.assertEqual((stale.status_code,stale.json()['code']),(409,'stale_context'))
        fresh=client.post('/v1/users/u/views',headers=auth,json=view | {'read_id':'restricted-after'})
        self.assertEqual(fresh.status_code,200,fresh.text)
        self.assertEqual(fresh.json()['features'],[])
        replay=client.put('/v1/users/u/access',headers=auth | {'Idempotency-Key':'restrict'},json=access)
        self.assertEqual(replay.status_code,200,replay.text)
        self.assertEqual(replay.json(),receipt.json())
        # Restore the original closed store from the current owner, then
        # reopen it. The old snapshot and access receipt remain authoritative.
        from services.user_profile.transfer_copy import replace_closed_app
        with psycopg.connect(target,autocommit=True) as db:
            self.assertTrue(close_for_transfer(db,app))
        with psycopg.connect(target) as src, psycopg.connect(source) as dst, \
             psycopg.connect(source,autocommit=True) as allocator:
            replace_closed_app(src,dst,allocator,app)
        with psycopg.connect(source) as db:
            db.execute('UPDATE user_profile_transfer_gates SET closed=false WHERE app_id=%s',(app,))
        client.app.state.profile_connector=lambda selected: lambda: open_profile_connection(source,selected)
        stale=client.post('/v1/users/u/views',headers=auth,json=previous)
        self.assertEqual((stale.status_code,stale.json()['code']),(409,'stale_context'))
        restored=client.post('/v1/users/u/views',headers=auth,json=view | {'read_id':'restricted-rollback'})
        self.assertEqual(restored.status_code,200,restored.text)
        self.assertEqual(restored.json()['features'],[])
        replay=client.put('/v1/users/u/access',headers=auth | {'Idempotency-Key':'restrict'},json=access)
        self.assertEqual(replay.status_code,200,replay.text)
        self.assertEqual(replay.json(),receipt.json())

    def test_disabled_authority_workers_skip_transferred_application(self):
        import json
        import psycopg
        import subprocess
        import sys
        import tempfile
        import threading
        import time
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from pathlib import Path
        from uuid import uuid4

        dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        apps = ('guarded-workers', 'independent-workers')
        with psycopg.connect(dsn) as db:
            migrate(db, 'user-profile')
            for app in apps:
                register(db, {'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                                  'permissions':['profile.manage'],'tenants':['studio']}})
                db.execute('INSERT INTO user_profile_state(app_id,tenant_id,user_id) VALUES (%s,%s,%s)',
                           (app,'studio','u'))
                db.execute('''INSERT INTO user_profile_outbox(event_id,app_id,tenant_id,user_id,profile_version,kind)
                    VALUES (%s,%s,'studio','u',1,'changed')''', ('notice-'+app,app))
                register_decision(db,(app,'studio','u'),'backend','recover','claim',
                                  canonical_hash('command'),canonical_hash('evidence'))
            # Put the guarded rows first so both workers have to skip them.
            db.execute("UPDATE user_profile_outbox SET next_attempt=clock_timestamp()-interval '1 minute' WHERE app_id=%s",(apps[0],))
            db.execute("UPDATE user_profile_confirmation_decisions SET next_attempt=clock_timestamp()-interval '1 minute' WHERE app_id=%s",(apps[0],))
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertTrue(close_for_transfer(db,apps[0],uuid4()))
            # Simulate the reopening performed by a successful abort/cutover.
            db.execute('UPDATE user_profile_transfer_gates SET closed=false WHERE app_id=%s',(apps[0],))

        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                seen.append((self.path,self.headers['X-Expected-App']))
                if self.path.endswith('/profile-changes'):
                    reply={'event_id':body['event_id'],'state':'applied','stamp_version':body['profile_version']}
                else:
                    reply={'state':'aborted'}
                payload=json.dumps(reply).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            def log_message(self,*_):
                pass

        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                routes=Path(directory)/'memory-routes.json'
                routes.write_text(json.dumps({app:{'studio':'token'} for app in apps}))
                env=os.environ | {'DATABASE_URL':dsn,'PROFILE_AUTHORITY_ENFORCED':'0',
                    'PROFILE_MEMORY_ROUTES_FILE':str(routes),
                    'MEMORY_API_URL':f'http://127.0.0.1:{server.server_port}'}
                env.pop('PROFILE_DATABASE_ROUTES_FILE',None)
                workers=[subprocess.Popen([sys.executable,'-m',module],env=env,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                         for module in ('services.user_profile.notice_worker','services.user_profile.confirmation_recovery')]
                try:
                    deadline=time.monotonic()+20
                    while time.monotonic()<deadline and len(seen)<2:
                        self.assertTrue(all(worker.poll() is None for worker in workers))
                        time.sleep(.1)
                    self.assertCountEqual(seen,[('/v1/internal/profile-changes',apps[1]),
                                                ('/v1/internal/evidence/resolve-confirmation',apps[1])])
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('SELECT delivered_at IS NULL,attempts FROM user_profile_outbox WHERE app_id=%s',(apps[0],)).fetchone(),(True,0))
                        self.assertEqual(db.execute('SELECT decision,resolved_at IS NULL,attempts FROM user_profile_confirmation_decisions WHERE app_id=%s',(apps[0],)).fetchone(),('pending',True,0))
                finally:
                    for worker in workers:
                        worker.terminate()
                    for worker in workers:
                        worker.wait(timeout=10)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_operator_uses_configured_owner_without_authority(self):
        import json
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        import psycopg

        source = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        target = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_TARGET_PG_PORT']}/companion_user_profile"
        app = 'operator-static-route'
        manifest = {'app_id': app, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                                   'permissions': ['service.diagnostics'], 'tenants': ['studio']}}
        for dsn in (source, target):
            with psycopg.connect(dsn) as db:
                migrate(db, 'user-profile')
                register(db, manifest)
        with tempfile.TemporaryDirectory() as directory:
            routes, subject = Path(directory) / 'routes.json', Path(directory) / 'subject.json'
            credential, digest_file = Path(directory) / 'credential.json', Path(directory) / 'digest.txt'
            routes.write_text(json.dumps({app: target}))
            subject.write_text(json.dumps({'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'chosen'}))
            env = os.environ | {'DATABASE_URL': source, 'PROFILE_DATABASE_ROUTES_FILE': str(routes),
                                'PROFILE_AUTHORITY_ENFORCED': '0', 'COMPANION_SERVICE': 'user-profile'}
            implicit_digest = hashlib.sha256(b'operator-static-implicit').hexdigest()
            credential.write_text(json.dumps(manifest | {'credential': manifest['credential'] | {'sha256': implicit_digest}}))
            command = [sys.executable, '-m', 'services.common.register']
            implicit_env = {key: value for key, value in env.items() if key != 'COMPANION_SERVICE'}
            result = subprocess.run(command + ['register', str(credential)], env=implicit_env,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            for dsn in (source, target):
                with psycopg.connect(dsn) as db:
                    self.assertIsNotNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',
                                                    (bytes.fromhex(implicit_digest),)).fetchone())
            wrong_digest = hashlib.sha256(b'operator-static-wrong-service').hexdigest()
            credential.write_text(json.dumps(manifest | {'credential': manifest['credential'] | {'sha256': wrong_digest}}))
            result = subprocess.run(command + ['register', str(credential)], env=env | {'COMPANION_SERVICE':'memory'},
                                    capture_output=True, text=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            for dsn in (source, target):
                with psycopg.connect(dsn) as db:
                    self.assertIsNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',
                                                 (bytes.fromhex(wrong_digest),)).fetchone())
            added_digest = hashlib.sha256(b'operator-static-new').hexdigest()
            credential.write_text(json.dumps(manifest | {'credential': manifest['credential'] | {'sha256': added_digest}}))
            digest_file.write_text(added_digest)
            result = subprocess.run(command + ['register', str(credential)], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            for dsn in (source, target):
                with psycopg.connect(dsn) as db:
                    self.assertEqual(db.execute('SELECT revoked_at FROM credentials WHERE credential_digest=%s',
                                                (bytes.fromhex(added_digest),)).fetchone(), (None,))
            result = subprocess.run(command + ['revoke', str(digest_file)], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run(command + ['revoke', str(digest_file)], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            for dsn in (source, target):
                with psycopg.connect(dsn) as db:
                    self.assertIsNotNone(db.execute('SELECT revoked_at FROM credentials WHERE credential_digest=%s',
                                                    (bytes.fromhex(added_digest),)).fetchone()[0])
            from services.common import register as registry
            interrupted_digest = hashlib.sha256(b'operator-static-interrupted').hexdigest()
            interrupted = manifest | {'credential': manifest['credential'] | {'sha256': interrupted_digest}}
            with patch.dict(os.environ, env):
                with self.assertRaisesRegex(ValueError, 'configuration revision conflict'):
                    registry._static_profile_operation('register', interrupted | {'config': {'conflict': True}})
            with psycopg.connect(target) as db:
                self.assertIsNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',
                                             (bytes.fromhex(interrupted_digest),)).fetchone())
                self.assertEqual(db.execute('SELECT config FROM applications WHERE app_id=%s', (app,)).fetchone()[0], {})
            real_revoke, real_commit = registry.revoke, registry._commit_profile_owner
            def fail_after_owner_commit(connection):
                real_commit(connection)
                raise psycopg.OperationalError('injected failure after owner commit')
            with patch.dict(os.environ, env), patch.object(registry, '_commit_profile_owner', side_effect=fail_after_owner_commit):
                with self.assertRaises(psycopg.OperationalError):
                    registry._static_profile_operation('register', interrupted)
            for dsn, expected in ((source, False), (target, True)):
                with psycopg.connect(dsn) as db:
                    self.assertEqual(bool(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',
                        (bytes.fromhex(interrupted_digest),)).fetchone()), expected)
            with patch.dict(os.environ, env):
                registry._static_profile_operation('register', interrupted)
            def fail_owner(connection, data, **kwargs):
                if connection.info.port == int(os.environ['TEST_TARGET_PG_PORT']):
                    raise psycopg.OperationalError('injected failure after central commit')
                return real_revoke(connection, data, **kwargs)
            with patch.dict(os.environ, env), patch.object(registry, 'revoke', side_effect=fail_owner):
                with self.assertRaises(psycopg.OperationalError):
                    registry._static_profile_operation('revoke', interrupted_digest)
            for dsn, expected_revoked in ((source, True), (target, False)):
                with psycopg.connect(dsn) as db:
                    revoked = db.execute('SELECT revoked_at FROM credentials WHERE credential_digest=%s',
                                         (bytes.fromhex(interrupted_digest),)).fetchone()[0]
                    self.assertEqual(revoked is not None, expected_revoked)
            with patch.dict(os.environ, env):
                registry._static_profile_operation('revoke', interrupted_digest)
            rotating_old = hashlib.sha256(b'static-rotation-old').hexdigest()
            rotating_new = hashlib.sha256(b'static-rotation-new').hexdigest()
            old_manifest = manifest | {'credential': manifest['credential'] | {'sha256': rotating_old}}
            new_manifest = manifest | {'credential': manifest['credential'] | {'sha256': rotating_new}}
            with patch.dict(os.environ, env):
                registry._static_profile_operation('register', old_manifest)
            credential.write_text(json.dumps(new_manifest))
            digest_file.write_text(rotating_old)
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(subprocess.run, command + args, env=env, capture_output=True,
                                           text=True, timeout=20)
                           for args in (['register', str(credential)], ['revoke', str(digest_file)])]
                for future in futures:
                    concurrent = future.result(timeout=25)
                    self.assertEqual(concurrent.returncode, 0, concurrent.stderr)
            for dsn in (source, target):
                with psycopg.connect(dsn) as db:
                    states = {bytes(digest).hex(): revoked is not None for digest, revoked in db.execute(
                        'SELECT credential_digest, revoked_at FROM credentials WHERE credential_digest=ANY(%s)',
                        ([bytes.fromhex(rotating_old), bytes.fromhex(rotating_new)],)).fetchall()}
                    self.assertEqual(states, {rotating_old: True, rotating_new: False})
            result = subprocess.run([sys.executable, '-m', 'services.common.register_subject', str(subject)],
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            for dsn, expected in ((source, 0), (target, 1)):
                with psycopg.connect(dsn) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM service_subject_grants WHERE app_id=%s AND user_id=%s',
                                                (app, 'chosen')).fetchone()[0], expected)
            with patch.dict(os.environ, env | {'COMPANION_SERVICE': 'user-profile'}):
                client = TestClient(create_app())
                response = client.get('/_internal/scope-check', params={'user': 'chosen'},
                                      headers={'Authorization': 'Bearer ' + app})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['user'], 'chosen')
                self.assertEqual(client.get('/_internal/scope-check', params={'user': 'chosen'},
                    headers={'Authorization': 'Bearer static-rotation-old'}).status_code, 401)
                self.assertEqual(client.get('/_internal/scope-check', params={'user': 'chosen'},
                    headers={'Authorization': 'Bearer static-rotation-new'}).status_code, 200)
                with psycopg.connect(target, autocommit=True) as db:
                    self.assertTrue(close_for_transfer(db, app))
                self.assertEqual(client.get('/_internal/scope-check', params={'user': 'chosen'},
                                            headers={'Authorization': 'Bearer ' + app}).status_code, 503)
            subject.write_text(json.dumps({'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'blocked'}))
            result = subprocess.run([sys.executable, '-m', 'services.common.register_subject', str(subject)],
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            routes.write_text('{')
            result = subprocess.run([sys.executable, '-m', 'services.common.register_subject', str(subject)],
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            for dsn in (source, target):
                with psycopg.connect(dsn) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM service_subject_grants WHERE app_id=%s AND user_id=%s',
                                                (app, 'blocked')).fetchone()[0], 0)

    def test_00_lost_worker_session_cannot_hide_undelivered_notice(self):
        import psycopg
        source_dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        target_dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_TARGET_PG_PORT']}/companion_user_profile"
        for dsn in (source_dsn,target_dsn):
            with psycopg.connect(dsn) as db:
                migrate(db,'user-profile')
        with psycopg.connect(source_dsn) as db:
            for app in ('lost-a','lost-b'):
                register(db,{'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                                  'permissions':['profile.write'],'tenants':['studio']}})
                register_subject(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn}):
            client=TestClient(create_app())
        body={'expected_profile_version':0,'input':{
            'fact':{'field':'human.name','value':'private','kind':'stated_fact'},
            'basis':{'type':'setting','form_id':'f'}}}
        response=client.post('/v1/users/u/claims',headers={'Authorization':'Bearer lost-a',
            'Idempotency-Key':'a'},json=body)
        self.assertEqual(response.status_code,201,response.text)
        started,finish=Event(),Event()
        pid=[]
        def send(*_):
            started.set()
            if not finish.wait(15):
                raise TimeoutError('test did not release worker')
            raise TimeoutError('remote result unknown')
        def worker():
            with psycopg.connect(source_dsn,autocommit=True) as db:
                pid.append(db.execute('SELECT pg_backend_pid()').fetchone()[0])
                return run_once(db,{('lost-a','studio'):'token'},'unused',send)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(worker)
            try:
                self.assertTrue(started.wait(10))
                with psycopg.connect(source_dsn,autocommit=True) as control:
                    self.assertTrue(control.execute('SELECT pg_terminate_backend(%s,5000)',(pid[0],)).fetchone()[0])
                    self.assertTrue(close_for_transfer(control,'lost-a'))
                with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target, \
                     psycopg.connect(target_dsn,autocommit=True) as allocator:
                    with self.assertRaisesRegex(ValueError,'unresolved external work'):
                        copy_closed_app_to_empty(source,target,allocator,'lost-a')
                other=client.post('/v1/users/u/claims',headers={'Authorization':'Bearer lost-b',
                    'Idempotency-Key':'b'},json=body)
                self.assertEqual(other.status_code,201,other.text)
            finally:
                finish.set()
            with self.assertRaises(psycopg.Error):
                pending.result(timeout=15)

    def test_01_lost_confirmation_recovery_session_blocks_copy(self):
        import psycopg
        source_dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        target_dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_TARGET_PG_PORT']}/companion_user_profile"
        with psycopg.connect(source_dsn) as db:
            migrate(db,'user-profile')
            register(db,{'app_id':'lost-confirm','config_revision':1,'config':{},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(b'lost-confirm').hexdigest(),'principal':'backend',
                              'permissions':['profile.write'],'tenants':['studio']}})
            register_subject(db,{'app_id':'lost-confirm','tenant':'studio','principal':'backend','user':'u'})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn}):
            client=TestClient(create_app())
        response=client.post('/v1/users/u/claims',headers={'Authorization':'Bearer lost-confirm',
            'Idempotency-Key':'a'},json={'expected_profile_version':0,'input':{
                'fact':{'field':'human.name','value':'private','kind':'stated_fact'},
                'basis':{'type':'setting','form_id':'f'}}})
        self.assertEqual(response.status_code,201,response.text)
        with psycopg.connect(source_dsn) as db:
            db.execute("UPDATE user_profile_outbox SET delivered_at=clock_timestamp() WHERE app_id='lost-confirm'")
            register_decision(db,('lost-confirm','studio','u'),'backend','key',response.json()['claim_id'],
                              canonical_hash('command'),canonical_hash('evidence'))
        started,finish=Event(),Event()
        pid=[]
        def send(*_):
            started.set()
            if not finish.wait(15):
                raise TimeoutError('test did not release worker')
            raise TimeoutError('remote confirmation outcome unknown')
        def worker():
            with psycopg.connect(source_dsn,autocommit=True) as db:
                pid.append(db.execute('SELECT pg_backend_pid()').fetchone()[0])
                return recover_once(db,{('lost-confirm','studio'):'token'},send)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending=pool.submit(worker)
            try:
                self.assertTrue(started.wait(10))
                with psycopg.connect(source_dsn,autocommit=True) as control:
                    self.assertTrue(control.execute('SELECT pg_terminate_backend(%s,5000)',(pid[0],)).fetchone()[0])
                    self.assertTrue(close_for_transfer(control,'lost-confirm'))
                with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target, \
                     psycopg.connect(target_dsn,autocommit=True) as allocator:
                    with self.assertRaisesRegex(ValueError,'unresolved external work'):
                        copy_closed_app_to_empty(source,target,allocator,'lost-confirm')
            finally:
                finish.set()
            with self.assertRaises(psycopg.Error):
                pending.result(timeout=15)

    def test_02_prepared_transaction_blocks_transfer(self):
        import psycopg
        source_dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        target_dsn = f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_TARGET_PG_PORT']}/companion_user_profile"
        with psycopg.connect(source_dsn) as db:
            migrate(db,'user-profile')
            register(db,{'app_id':'prepared-copy','config_revision':1,'config':{},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(b'prepared-copy').hexdigest(),'principal':'backend',
                              'permissions':['profile.write'],'tenants':['studio']}})
        with psycopg.connect(source_dsn,autocommit=True) as db:
            self.assertTrue(close_for_transfer(db,'prepared-copy'))
            db.execute('BEGIN')
            db.execute('SELECT 1')
            db.execute("PREPARE TRANSACTION 'profile-transfer-check'")
            try:
                with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target, \
                     psycopg.connect(target_dsn,autocommit=True) as allocator:
                    with self.assertRaisesRegex(ValueError,'prepared transactions'):
                        copy_closed_app_to_empty(source,target,allocator,'prepared-copy')
            finally:
                db.execute("ROLLBACK PREPARED 'profile-transfer-check'")

    def test_03_lost_authority_session_still_waits_for_active_local_gate(self):
        import json
        import psycopg
        import subprocess
        import sys
        import tempfile
        import threading
        from pathlib import Path
        from uuid import uuid4
        from services.user_profile.ownership_authority import bootstrap, reserve
        from services.user_profile.cutover_audit import audit
        source_dsn=f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        target_dsn=f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_TARGET_PG_PORT']}/companion_user_profile"
        with psycopg.connect(source_dsn) as db:
            register(db,{'app_id':'loss-http','config_revision':1,'config':{},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(b'loss-http').hexdigest(),'principal':'backend',
                              'permissions':['profile.write'],'tenants':['studio']}})
            register_subject(db,{'app_id':'loss-http','tenant':'studio','principal':'backend','user':'u'})
            bootstrap(db,'loss-http','source')
        with tempfile.TemporaryDirectory() as directory:
            bindings=Path(directory)/'single-owner.json'
            bindings.write_text(json.dumps({'authority_dsn':source_dsn,'owners':{'source':source_dsn}}))
            result=subprocess.run([sys.executable,'-m','services.user_profile.bind_owner_storage',str(bindings),'source'],
                                  capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn('test-user',result.stdout+result.stderr)
        with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn,
                                   'PROFILE_AUTHORITY_ENFORCED':'1','PROFILE_DEFAULT_OWNER_ID':'source'}):
            os.environ.pop('PROFILE_DATABASE_ROUTES_FILE',None)
            client=TestClient(create_app())
            with tempfile.TemporaryDirectory() as directory:
                fresh_manifest=Path(directory)/'new-app.json'
                fresh_manifest.write_text(json.dumps({'app_id':'fresh-authority-app','config_revision':1,'config':{},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(b'fresh-authority-app').hexdigest(),
                    'principal':'backend','permissions':['service.diagnostics'],'tenants':['studio']}}))
                fresh_command=[sys.executable,'-m','services.common.register','register',str(fresh_manifest)]
                def register_fresh(_):
                    return subprocess.run(fresh_command,env=os.environ.copy(),capture_output=True,text=True,timeout=15)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fresh_results=list(pool.map(register_fresh,range(2)))
                for fresh in fresh_results:
                    self.assertEqual(fresh.returncode,0,fresh.stderr)
                self.assertEqual(subprocess.run(fresh_command,env=os.environ.copy(),capture_output=True,text=True,timeout=15).returncode,0)
                self.assertEqual(client.get('/_internal/auth-check',headers={'Authorization':'Bearer fresh-authority-app'}).status_code,200)
                with psycopg.connect(source_dsn) as authority:
                    self.assertEqual(authority.execute("SELECT owner_id,epoch FROM user_profile_ownership_authority WHERE app_id='fresh-authority-app'").fetchone(),('source',0))
                bad_manifest=Path(directory)/'unknown-owner.json'
                bad_manifest.write_text(json.dumps({'app_id':'unknown-owner-app','config_revision':1,'config':{},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(b'unknown-owner-app').hexdigest(),
                    'principal':'backend','permissions':['service.diagnostics'],'tenants':['studio']}}))
                bad_env=os.environ.copy()
                bad_env['PROFILE_DEFAULT_OWNER_ID']='unregistered-owner'
                bad=subprocess.run([sys.executable,'-m','services.common.register','register',str(bad_manifest)],
                                   env=bad_env,capture_output=True,text=True,timeout=15)
                self.assertNotEqual(bad.returncode,0)
                with psycopg.connect(source_dsn) as authority:
                    self.assertIsNone(authority.execute("SELECT 1 FROM applications WHERE app_id='unknown-owner-app'").fetchone())
                manifest=Path(directory)/'credential.json'
                digest=hashlib.sha256(b'rotated-loss-http').hexdigest()
                manifest.write_text(json.dumps({'app_id':'loss-http','config_revision':1,'config':{},
                    'tenants':['studio'],'credential':{'sha256':digest,'principal':'backend',
                    'permissions':['profile.manage'],'tenants':['studio']}}))
                command=[sys.executable,'-m','services.common.register','register',str(manifest)]
                added=subprocess.run(command,env=os.environ.copy(),capture_output=True,text=True,timeout=15)
                self.assertEqual(added.returncode,0,added.stderr)
                self.assertEqual(subprocess.run(command,env=os.environ.copy(),capture_output=True,text=True,timeout=15).returncode,0)
                self.assertEqual(client.get('/v1/users/u/claims',headers={'Authorization':'Bearer rotated-loss-http'}).status_code,200)
                digest_file=Path(directory)/'digest'
                digest_file.write_text(digest)
                revoked=subprocess.run([sys.executable,'-m','services.common.register','revoke',str(digest_file)],
                    env=os.environ.copy(),capture_output=True,text=True,timeout=15)
                self.assertEqual(revoked.returncode,0,revoked.stderr)
                self.assertEqual(client.get('/v1/users/u/claims',headers={'Authorization':'Bearer rotated-loss-http'}).status_code,401)
            import services.common.python_app as application
            real_open=application.open_profile_connection
            entered,release=threading.Event(),threading.Event()
            def pause(dsn, app):
                connection=real_open(dsn,app)
                if app=='loss-http' and not entered.is_set():
                    entered.set()
                    if not release.wait(15):
                        connection.close()
                        raise TimeoutError('request not released')
                return connection
            body={'expected_profile_version':0,'input':{
                'fact':{'field':'human.name','value':'alive','kind':'stated_fact'},
                'basis':{'type':'setting','form_id':'loss'}}}
            with ThreadPoolExecutor(max_workers=1) as pool, patch.object(application,'open_profile_connection',side_effect=pause):
                request=pool.submit(client.post,'/v1/users/u/claims',
                    headers={'Authorization':'Bearer loss-http','Idempotency-Key':'loss'},json=body)
                try:
                    self.assertTrue(entered.wait(10))
                    with psycopg.connect(source_dsn,autocommit=True) as control:
                        control.execute("SET lock_timeout='200ms'")
                        with self.assertRaises(psycopg.errors.LockNotAvailable):
                            control.execute("UPDATE user_profile_owner_storage_bindings SET storage_id=gen_random_uuid() WHERE owner_id='source'")
                        control.execute('RESET lock_timeout')
                        pids=control.execute('''SELECT pid FROM pg_stat_activity WHERE datname=current_database()
                            AND pid<>pg_backend_pid() AND state='idle in transaction'
                            AND query LIKE '%user_profile_owner_storage_bindings%' ''').fetchall()
                        self.assertEqual(len(pids),1)
                        self.assertTrue(control.execute('SELECT pg_terminate_backend(%s,5000)',pids[0]).fetchone()[0])
                        reserved=reserve(control,'loss-http','source','target',0,uuid4())
                        self.assertFalse(reserved['authorizes_cutover'])
                        self.assertFalse(close_for_transfer(control,'loss-http'))
                finally:
                    release.set()
                try:
                    request.result(timeout=15)
                except Exception:
                    # A broken authority session may make the acknowledgement uncertain.
                    pass
        with psycopg.connect(source_dsn,autocommit=True) as control:
            self.assertTrue(close_for_transfer(control,'loss-http'))
        with psycopg.connect(source_dsn) as db:
            self.assertEqual(audit(db,'loss-http')['undelivered_notices'],1)
        with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target, \
             psycopg.connect(target_dsn,autocommit=True) as allocator, self.assertRaisesRegex(ValueError,'unresolved external work'):
            copy_closed_app_to_empty(source,target,allocator,'loss-http')

    def test_04_abort_uncommitted_transfer(self):
        import json
        import psycopg
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from uuid import uuid4
        from services.user_profile.ownership_authority import bind_storage, bootstrap, reserve
        source=f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        target=f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_TARGET_PG_PORT']}/companion_user_profile"
        with psycopg.connect(target) as db:
            target_identity=db.execute('SELECT storage_id FROM user_profile_storage_identity').fetchone()[0]
        with psycopg.connect(source) as db:
            bind_storage(db,'target-one',target_identity)
            register(db,{'app_id':'abort-app','config_revision':1,'config':{},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(b'abort-app').hexdigest(),'principal':'backend',
                              'permissions':['profile.manage'],'tenants':['studio']}})
            register_subject(db,{'app_id':'abort-app','tenant':'studio','principal':'backend','user':'u'})
            register(db,{'app_id':'abort-neighbor','config_revision':1,'config':{},'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(b'abort-neighbor').hexdigest(),'principal':'backend',
                              'permissions':['profile.manage'],'tenants':['studio']}})
            register_subject(db,{'app_id':'abort-neighbor','tenant':'studio','principal':'backend','user':'u'})
            bootstrap(db,'abort-app','source')
        with tempfile.TemporaryDirectory() as directory:
            bindings=Path(directory)/'bindings.json'
            bindings.write_text(json.dumps({'authority_dsn':source,'owners':{'source':source,'target-one':target}}))
            routes=Path(directory)/'routes.json'
            routes.write_text(json.dumps({'$owners':{'source':source,'target-one':target}}))
            env=os.environ.copy()
            env.update({'COMPANION_SERVICE':'user-profile','DATABASE_URL':source,
                        'PROFILE_AUTHORITY_ENFORCED':'1','PROFILE_DEFAULT_OWNER_ID':'source',
                        'PROFILE_DATABASE_ROUTES_FILE':str(routes)})
            def operation(kind, token, success=True):
                result=subprocess.run([sys.executable,'-m','services.user_profile.transfer_operator',kind,str(bindings),
                    'abort-app','source','target-one','0',str(token)],env=env,capture_output=True,text=True,timeout=15)
                self.assertEqual(result.returncode == 0,success,result.stderr)
                self.assertNotIn('test-user',result.stdout+result.stderr)
                return json.loads(result.stdout) if success else None
            # Reservation can be interrupted before the source is closed.
            early=uuid4()
            with psycopg.connect(source) as db:
                reserve(db,'abort-app','source','target-one',0,early)
            self.assertFalse(operation('abort',early)['replayed'])
            self.assertTrue(operation('abort',early)['replayed'])
            operation('reserve',early,False)
            # A closed source is reopened only for its matching reservation.
            token=uuid4()
            operation('reserve',token)
            with patch.dict(os.environ,env):
                client=TestClient(create_app())
                self.assertEqual(client.get('/v1/users/u/claims',headers={'Authorization':'Bearer abort-app'}).status_code,503)
                from services.user_profile.transfer_controller import abort_reserved
                execute=psycopg.Connection.execute
                def fail_authority_commit(connection, query, *args, **kwargs):
                    if 'INSERT INTO user_profile_ownership_aborts' in str(query):
                        raise psycopg.OperationalError('simulated authority interruption')
                    return execute(connection, query, *args, **kwargs)
                with patch.object(psycopg.Connection,'execute',autospec=True,side_effect=fail_authority_commit):
                    with self.assertRaises(psycopg.OperationalError):
                        abort_reserved(source,source,'abort-app','source','target-one',0,token)
                with psycopg.connect(source) as db:
                    self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='abort-app'").fetchone(),(False,))
                    self.assertEqual(db.execute("SELECT transition_id FROM user_profile_ownership_authority WHERE app_id='abort-app'").fetchone(),(token,))
                self.assertEqual(client.get('/v1/users/u/claims',headers={'Authorization':'Bearer abort-app'}).status_code,503)
                self.assertFalse(operation('abort',token)['replayed'])
                self.assertEqual(client.get('/v1/users/u/claims',headers={'Authorization':'Bearer abort-app'}).status_code,200)
            self.assertTrue(operation('abort',token)['replayed'])
            # A process with a stale static route and authority accidentally
            # disabled must not use the reopened owner after a transfer began.
            without_authority=env | {'PROFILE_AUTHORITY_ENFORCED':'0'}
            without_authority.pop('PROFILE_DATABASE_ROUTES_FILE')
            with patch.dict(os.environ,without_authority,clear=True):
                stale_client=TestClient(create_app())
                self.assertEqual(stale_client.get('/v1/users/u/claims',headers={'Authorization':'Bearer abort-app'}).status_code,503)
                self.assertEqual(stale_client.get('/v1/users/u/claims',headers={'Authorization':'Bearer abort-neighbor'}).status_code,200)
                with psycopg.connect(source) as db:
                    with self.assertRaises(ValueError):
                        register_subject(db,{'app_id':'abort-app','tenant':'studio','principal':'backend','user':'new'})
            operation('reserve',token,False)
            # A closure from another operation is never reopened automatically.
            unrelated=uuid4()
            with psycopg.connect(source,autocommit=True) as db:
                reserve(db,'abort-app','source','target-one',0,unrelated)
                self.assertTrue(close_for_transfer(db,'abort-app'))
            operation('abort',unrelated,False)
            with psycopg.connect(source) as db:
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='abort-app'").fetchone(),(True,))

    def test_closed_app_copies_to_empty_store_with_portable_history(self):
        import psycopg
        def dsn(port):
            return f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        source_dsn, target_dsn = dsn(os.environ['TEST_PG_PORT']), dsn(os.environ['TEST_TARGET_PG_PORT'])

        live_container = {}

        def verify_real_container(absent_claim=None, expect_closed=False):
            """Keep the locked HTTP process alive through both ownership transitions."""
            if not os.environ.get('PROFILE_TEST_NETWORK'):
                return
            import json
            import requests
            import shutil
            import subprocess
            import tempfile
            import time
            from pathlib import Path
            if not live_container:
                source_url = 'postgresql://companion_user_profile:test-user@postgres:5432/companion_user_profile'
                target_url = ('postgresql://companion_user_profile:test-user@' +
                              os.environ['PROFILE_TEST_TARGET_CONTAINER'] + ':5432/companion_user_profile')
                if os.environ.get('PROFILE_TEST_COMPOSE_PROJECT'):
                    # Reconfigure the actual Compose API and its always-on workers
                    # together; keep their containers alive through both cutovers.
                    root_dir = Path(os.environ['PROFILE_TEST_COMPOSE_ROOT'])
                    lock_dir = Path(os.environ['PROFILE_TEST_COMPOSE_LOCKDIR'])
                    directory = lock_dir / 'profile-authority-routes'
                    directory.mkdir(exist_ok=True)
                    routes = directory / 'routes.json'
                    routes.write_text(json.dumps({'$owners': {'source': source_url, 'target-one': target_url}}))
                    env = os.environ.copy()
                    env.update(PROFILE_AUTHORITY_ENFORCED='1', PROFILE_DEFAULT_OWNER_ID='source',
                               PROFILE_DATABASE_ROUTES_DIR=str(directory))
                    compose = ['docker', 'compose', '--project-directory', str(root_dir),
                        '-f', str(root_dir / 'compose.yaml'),
                        '-f', str(root_dir / 'deploy/compose.memobase-control.yaml'),
                        '-f', str(lock_dir / 'profile-proxy.yaml'), '-f', str(lock_dir / 'images.json'),
                        '-p', os.environ['PROFILE_TEST_COMPOSE_PROJECT']]
                    subprocess.run(compose + ['up', '--no-build', '--pull', 'never', '-d', '--no-deps',
                        '--wait', '--wait-timeout', '180', 'user-profile', 'user-profile-housekeeping',
                        'profile-confirmation-recovery', 'profile-notice-worker'], env=env, capture_output=True, text=True,
                        check=True, timeout=210)
                    audit = subprocess.run([sys.executable, str(root_dir / 'deploy/check-profile-transfer.py'),
                        '--project', os.environ['PROFILE_TEST_COMPOSE_PROJECT'], '--image-id', os.environ['PROFILE_TEST_IMAGE']],
                        capture_output=True, text=True, timeout=30)
                    self.assertEqual(audit.returncode, 0, audit.stderr)
                    self.assertIn('4 Profile services share', audit.stdout)
                    container = subprocess.run(compose + ['ps', '-q', 'user-profile'], env=env,
                        capture_output=True, text=True, check=True, timeout=15).stdout.strip()
                    live_container.update(id=container, root='http://127.0.0.1:' + os.environ['USER_PROFILE_PORT'])
                else:
                    directory = tempfile.mkdtemp()
                    self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
                    routes = Path(directory) / 'routes.json'
                    routes.write_text(json.dumps({'$owners': {'source': source_url, 'target-one': target_url}}))
                    result = subprocess.run(['docker', 'run', '-d', '--network', os.environ['PROFILE_TEST_NETWORK'],
                        '-p', '127.0.0.1::8000', '-e', 'COMPANION_SERVICE=user-profile',
                        '-e', 'PROFILE_AUTHORITY_ENFORCED=1', '-e', 'PROFILE_DEFAULT_OWNER_ID=source',
                        '-e', 'DATABASE_URL=' + source_url, '-e', 'PROFILE_DATABASE_ROUTES_FILE=/tmp/routes.json',
                        '-v', str(routes) + ':/tmp/routes.json:ro', os.environ['PROFILE_TEST_IMAGE']],
                        capture_output=True, text=True, check=True, timeout=30)
                    container = result.stdout.strip()
                    self.addCleanup(subprocess.run, ['docker', 'rm', '-f', container], capture_output=True, timeout=15)
                    port = subprocess.run(['docker', 'port', container, '8000/tcp'], capture_output=True,
                                          text=True, check=True, timeout=10).stdout.strip().rsplit(':', 1)[1]
                    live_container.update(id=container, root='http://127.0.0.1:' + port)
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    try:
                        if requests.get(live_container['root'] + '/health/ready', timeout=1).status_code == 200:
                            break
                    except requests.RequestException:
                        pass
                    time.sleep(.2)
                else:
                    self.fail('locked profile container did not become ready')
            state = subprocess.run(['docker', 'inspect', '-f', '{{.State.Running}}', live_container['id']],
                                   capture_output=True, text=True, check=True, timeout=10)
            self.assertEqual(state.stdout.strip(), 'true')
            response = requests.get(live_container['root'] + '/v1/users/u/claims',
                                    headers={'Authorization': 'Bearer copy-b'}, timeout=10)
            if expect_closed:
                self.assertEqual(response.status_code, 503, response.text)
                return
            self.assertEqual(response.status_code, 200, response.text)
            claims = response.json()['items']
            self.assertTrue(any(item['fact']['value'] == 'контрабас' for item in claims))
            if absent_claim is not None:
                self.assertFalse(any(item['claim_id'] == absent_claim for item in claims))

        for url in (source_dsn, target_dsn):
            with psycopg.connect(url) as db:
                migrate(db, 'user-profile')
        with psycopg.connect(source_dsn) as db:
            for app in ('copy-a','copy-b','clock-neighbour'):
                register(db, {'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                        'permissions':['profile.write','profile.manage'] + (['profile.project'] if app == 'copy-a' else []),
                        'tenants':['studio']}})
                register_subject(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
            from services.user_profile.register_projection import register_projection
            register_projection(db, {'app_id':'copy-a','tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private','scene':None,
                'branch':'main','allow_initiative':False})
            db.execute('INSERT INTO user_profile_bootstrap_markers(app_id,manifest_hash) VALUES (%s,%s)',
                       ('copy-a',bytes(32)))
        with patch.dict(os.environ, {'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn}):
            client = TestClient(create_app())
        headers={'Authorization':'Bearer copy-a','Idempotency-Key':'same'}
        body={'expected_profile_version':0,'input':{
            'fact':{'field':'music.instrument','value':'альт','kind':'stated_fact'},
            'basis':{'type':'setting','form_id':'form'}}}
        clock_neighbour=client.post('/v1/users/u/claims',
            headers={'Authorization':'Bearer clock-neighbour','Idempotency-Key':'clock'},json=body)
        self.assertEqual(clock_neighbour.status_code,201,clock_neighbour.text)
        original=client.post('/v1/users/u/claims',headers=headers,json=body)
        self.assertEqual(original.status_code,201,original.text)
        claim=original.json()['claim_id']
        corrected=client.post(f'/v1/users/u/claims/{claim}/changes',
            headers={'Authorization':'Bearer copy-a','Idempotency-Key':'correct'},json={
                'action':'replace','expected_profile_version':1,'expected_revision':1,
                'input':{'fact':{'field':'music.instrument','value':'скрипка','kind':'stated_fact'},
                         'basis':{'type':'setting','form_id':'corrected'}}})
        self.assertEqual(corrected.status_code,200,corrected.text)
        forgotten=client.post(f'/v1/users/u/claims/{claim}/changes',
            headers={'Authorization':'Bearer copy-a','Idempotency-Key':'forget'},json={
                'action':'forget','expected_profile_version':2,'expected_revision':2})
        self.assertEqual(forgotten.status_code,200,forgotten.text)
        second_body={'expected_profile_version':3,'input':{
            'fact':{'field':'human.name','value':'Лина','kind':'stated_fact'},
            'basis':{'type':'setting','form_id':'other'}}}
        second_headers={'Authorization':'Bearer copy-a','Idempotency-Key':'other'}
        second=client.post('/v1/users/u/claims',headers=second_headers,json=second_body)
        self.assertEqual(second.status_code,201,second.text)
        with psycopg.connect(source_dsn) as db:
            view_time=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        view_request={'read_id':'transfer-live-snapshot','scope':{'tenant':'studio','user':'u',
            'persona':'p','relation':'r','channel':'web','audience':'private','scene':None,'branch':'main'},
            'as_of':view_time,'known_at':view_time,'mode':'live'}
        original_view=client.post('/v1/users/u/views',headers={'Authorization':'Bearer copy-a'},json=view_request)
        self.assertEqual(original_view.status_code,200,original_view.text)
        self.assertEqual([item['value'] for item in original_view.json()['features']],['Лина'])
        other=client.post('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b','Idempotency-Key':'same'},json=body)
        self.assertEqual(other.status_code,201,other.text)
        def copy():
            with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target, \
                 psycopg.connect(target_dsn,autocommit=True) as allocator:
                return copy_closed_app_to_empty(source,target,allocator,'copy-a')
        with self.assertRaises(ValueError):
            copy()  # A live source cannot be copied.
        with psycopg.connect(source_dsn,autocommit=True) as control:
            self.assertTrue(close_for_transfer(control,'copy-a'))
        with self.assertRaises(ValueError):
            copy()  # A pending outgoing notification is not silently discarded.
        with psycopg.connect(source_dsn) as db:
            db.execute("UPDATE user_profile_outbox SET delivered_at=clock_timestamp() WHERE app_id='copy-a'")
            old=db.execute('''SELECT r.revision,r.state,r.commit_transaction::text,l.committed_at FROM user_profile_claim_revisions r
                JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction WHERE r.claim_id=%s''',
                (claim,)).fetchall()
            old=sorted(old)
        with psycopg.connect(target_dsn) as db:
            db.execute('''INSERT INTO user_profile_import_items
                (app_id,tenant_id,user_id,import_id,item_id,source_revision,principal,value_digest)
                VALUES ('orphan','studio','u','i','item',1,'p',%s)''',(bytes(32),))
        with self.assertRaises(ValueError):
            copy()  # An orphaned row also makes the destination nonempty.
        with psycopg.connect(target_dsn) as db:
            db.execute("DELETE FROM user_profile_import_items WHERE app_id='orphan'")
            original_boundary=db.execute('SELECT migrated_at FROM user_profile_commit_boundary').fetchone()[0]
        original_copy = transfer_copy._binary_copy
        copied=[]
        def fail_mid_copy(*args):
            original_copy(*args)
            copied.append(True)
            if len(copied)==5:
                raise RuntimeError('simulated transfer failure')
        with patch.object(transfer_copy,'_binary_copy',side_effect=fail_mid_copy), self.assertRaises(RuntimeError):
            copy()
        with psycopg.connect(target_dsn) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM applications').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT migrated_at FROM user_profile_commit_boundary').fetchone()[0],original_boundary)
            self.assertEqual(db.execute('''SELECT count(*) FROM pg_trigger WHERE tgname IN
                ('profile_seed_dictionary_on_application','user_profile_application_transfer_gate',
                 'user_profile_revision_commit') AND tgenabled='O' ''').fetchone()[0],3)
        other_changes=[]
        def copy_with_neighbor_write(*args):
            if not other_changes:
                changed=client.post(f"/v1/users/u/claims/{other.json()['claim_id']}/changes",
                    headers={'Authorization':'Bearer copy-b','Idempotency-Key':'neighbor-change'},json={
                        'action':'replace','expected_profile_version':1,'expected_revision':1,
                        'input':{'fact':{'field':'music.instrument','value':'контрабас','kind':'stated_fact'},
                                 'basis':{'type':'setting','form_id':'neighbor'}}})
                self.assertEqual(changed.status_code,200,changed.text)
                other_changes.append(changed.json())
            return original_copy(*args)
        with patch.object(transfer_copy,'_binary_copy',side_effect=copy_with_neighbor_write):
            result=copy()
        self.assertEqual(other_changes[0]['revision'],2)
        self.assertFalse(result['authorizes_cutover'])
        self.assertEqual(result['counts']['user_profile_claims'],2)
        with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target:
            checked=compare(source,target,'copy-a')
            self.assertTrue(checked['commit_boundary_identical'])
            self.assertTrue(checked['portable_revisions_identical'])
            self.assertEqual(source.execute("SELECT legacy_boundary FROM user_profile_transfer_gates WHERE app_id='copy-a'").fetchone(),
                             target.execute("SELECT legacy_boundary FROM user_profile_transfer_gates WHERE app_id='copy-a'").fetchone())
            for table,data in checked['tables'].items():
                if table not in ('user_profile_claim_revisions','user_profile_commit_ledger'):
                    self.assertTrue(data['identical'],table)
                else:
                    self.assertEqual(data['source_count'],data['destination_count'])
        # A neighbour's legacy uncertainty boundary is independent of A.
        with psycopg.connect(source_dsn) as db:
            boundaries=db.execute('''SELECT app_id,legacy_boundary FROM user_profile_transfer_gates
                WHERE app_id IN ('copy-a','copy-b') ORDER BY app_id''').fetchall()
            self.assertEqual(boundaries[0][1],boundaries[1][1])
            cutoff=boundaries[0][1]
            db.execute("UPDATE user_profile_transfer_gates SET legacy_boundary=legacy_boundary + interval '1 second' WHERE app_id='copy-b'")
            self.assertTrue(db.execute('SELECT user_profile_known_by_app(NULL,%s,%s)',(cutoff,'copy-a')).fetchone()[0])
            with self.assertRaises(psycopg.Error), db.transaction():
                db.execute('SELECT user_profile_known_by_app(NULL,%s,%s)',(cutoff,'copy-b'))
            db.execute("UPDATE user_profile_transfer_gates SET legacy_boundary=legacy_boundary - interval '1 second' WHERE app_id='copy-b'")
        # A matching count is insufficient: changed commit times alter past
        # views even if all copied revisions and local XIDs still exist.
        with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target:
            target.execute('''UPDATE user_profile_commit_ledger SET committed_at=committed_at + interval '1 second'
                WHERE transaction_id=(SELECT commit_transaction FROM user_profile_claim_revisions
                    WHERE claim_id=%s AND revision=1)''',(claim,))
            target.commit()
            self.assertFalse(compare(source,target,'copy-a')['portable_revisions_identical'])
            target.execute('''UPDATE user_profile_commit_ledger SET committed_at=committed_at - interval '1 second'
                WHERE transaction_id=(SELECT commit_transaction FROM user_profile_claim_revisions
                    WHERE claim_id=%s AND revision=1)''',(claim,))
            target.commit()
        with psycopg.connect(target_dsn) as db:
            self.assertEqual(db.execute('SELECT app_id FROM applications').fetchall(),[('copy-a',)])
            self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-a'").fetchone(),(True,))
            new=db.execute('''SELECT r.revision,r.state,r.commit_transaction::text,l.committed_at FROM user_profile_claim_revisions r
                JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction WHERE r.claim_id=%s''',
                (claim,)).fetchall()
            new=sorted(new)
            self.assertEqual([(r[0],r[1],r[3]) for r in new],[(r[0],r[1],r[3]) for r in old])
            self.assertEqual([r[1] for r in new],['active','active','forgotten'])
            for _,_,xid,committed in new:
                self.assertEqual(db.execute('SELECT user_profile_known_by(%s::xid8,%s)',(xid,committed)).fetchone(),(True,))
                self.assertEqual(db.execute('SELECT user_profile_known_by(%s::xid8,%s)',
                    (xid,committed-timedelta(microseconds=1))).fetchone(),(False,))
            # Test-only reopening: production routing and fencing are not yet implemented.
            db.execute("UPDATE user_profile_transfer_gates SET closed=false WHERE app_id='copy-a'")
        # One HTTP facade authenticates through the original registry.  The
        # connector itself is injected for this test, not operator-configured.
        routes={'copy-a':target_dsn,'copy-b':source_dsn}
        def select(app):
            selected=routes[app]
            return lambda: open_profile_connection(selected,app)
        client.app.state.profile_connector=select
        migrated=client
        continued=migrated.post('/v1/users/u/views',headers={'Authorization':'Bearer copy-a'},
            json=view_request | {'profile_snapshot':original_view.json()['profile_snapshot']})
        self.assertEqual(continued.status_code,200,continued.text)
        self.assertEqual(continued.json(),original_view.json())
        def flip_after_gate(app):
            selected=routes[app]
            calls=[]
            def connect():
                connection=open_profile_connection(selected,app)
                calls.append(True)
                if app=='copy-a' and len(calls)==1:
                    routes[app]=source_dsn
                return connection
            return connect
        client.app.state.profile_connector=flip_after_gate
        replay=migrated.post('/v1/users/u/claims',headers=second_headers,json=second_body)
        self.assertEqual(replay.status_code,201,replay.text)
        self.assertEqual(replay.json()['claim_id'],second.json()['claim_id'])
        self.assertEqual(routes['copy-a'],source_dsn)
        routes['copy-a']=target_dsn
        client.app.state.profile_connector=select
        visible=migrated.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-a'})
        self.assertEqual(visible.status_code,200,visible.text)
        self.assertFalse(any(item['claim_id']==claim for item in visible.json()['items']))
        neighbor=migrated.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
        self.assertEqual(neighbor.status_code,200,neighbor.text)
        self.assertEqual(neighbor.json()['items'][0]['fact']['value'],'контрабас')
        routes['copy-a']=source_dsn
        blocked=migrated.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-a'})
        self.assertEqual(blocked.status_code,503,blocked.text)
        self.assertEqual(migrated.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'}).status_code,200)
        routes['copy-a']=target_dsn
        # Exercise the real file-configured connector, rather than test injection.
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            route_file=Path(directory)/'routes.json'
            route_file.write_text(json.dumps({'copy-a':target_dsn,'copy-b':source_dsn}))
            with patch.dict(os.environ, {'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn,
                                         'PROFILE_DATABASE_ROUTES_FILE':str(route_file)}):
                configured=TestClient(create_app())
                a=configured.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-a'})
                b=configured.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
                self.assertEqual(a.status_code,200,a.text)
                self.assertEqual(b.status_code,200,b.text)
                self.assertFalse(any(item['claim_id']==claim for item in a.json()['items']))
                self.assertEqual(b.json()['items'][0]['fact']['value'],'контрабас')
                # Replace the real route file after the gate opens but before
                # the handler opens its own connection. The request must keep
                # its captured owner; the next request must see the new file.
                import services.common.python_app as bootstrap
                real_open=bootstrap.open_profile_connection
                opened=[]
                def replace_after_gate(dsn,app):
                    connection=real_open(dsn,app)
                    if app=='copy-a' and not opened:
                        opened.append(True)
                        replacement=route_file.with_suffix('.new')
                        replacement.write_text(json.dumps({'copy-a':source_dsn,'copy-b':source_dsn}))
                        replacement.replace(route_file)
                    return connection
                with patch.object(bootstrap,'open_profile_connection',side_effect=replace_after_gate):
                    pinned=configured.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-a'})
                self.assertEqual(pinned.status_code,200,pinned.text)
                self.assertTrue(opened)
                self.assertEqual(configured.get('/v1/users/u/claims',
                    headers={'Authorization':'Bearer copy-a'}).status_code,503)
                route_file.write_text(json.dumps({'copy-a':target_dsn,'copy-b':source_dsn}))
                from services.user_profile.notice_worker import run_once
                from services.user_profile.storage_routes import load_storage_routes
                with psycopg.connect(source_dsn) as db:
                    db.execute("UPDATE user_profile_outbox SET delivered_at=clock_timestamp() WHERE app_id='copy-b'")
                for app,version in (('copy-a',4),('copy-b',2)):
                    created=configured.post('/v1/users/u/claims',
                        headers={'Authorization':'Bearer '+app,'Idempotency-Key':'route-notice'},json={
                            'expected_profile_version':version,'input':{
                                'fact':{'field':'music.instrument','value':app,'kind':'stated_fact'},
                                'basis':{'type':'setting','form_id':'route'}}})
                    self.assertEqual(created.status_code,201,created.text)
                seen=[]
                snapshot=load_storage_routes(source_dsn,route_file)
                for dsn,selected in snapshot.group({('copy-a','studio'):'a',('copy-b','studio'):'b'}).items():
                    with psycopg.connect(dsn,autocommit=True) as db:
                        self.assertTrue(run_once(db,selected,'http://unused',
                            send=lambda root,token,body,key,app,tenant: seen.append((app,token))))
                self.assertCountEqual(seen,[('copy-a','a'),('copy-b','b')])
                # Exercise the actual long-running worker against both owners.
                import subprocess
                import sys
                import threading
                import time
                from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
                for app,version,instrument in (('copy-a',5,'гитара'),('copy-b',3,'пианино')):
                    created=configured.post('/v1/users/u/claims',
                        headers={'Authorization':'Bearer '+app,'Idempotency-Key':'process-notice'},json={
                            'expected_profile_version':version,'input':{
                                'fact':{'field':'music.instrument','value':instrument,'kind':'stated_fact'},
                                'basis':{'type':'setting','form_id':'route-process'}}})
                    self.assertEqual(created.status_code,201,created.text)
                delivered=[]
                resolved_calls=[]
                class Handler(BaseHTTPRequestHandler):
                    def do_POST(self):
                        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                        if self.path.endswith('/resolve-confirmation'):
                            resolved_calls.append((self.headers['X-Expected-App'],self.headers['Authorization']))
                            payload=json.dumps({'state':'aborted'}).encode()
                        else:
                            delivered.append((self.headers['X-Expected-App'],self.headers['Authorization']))
                            payload=json.dumps({'event_id':body['event_id'],'state':'applied','stamp_version':1}).encode()
                        self.send_response(200)
                        self.send_header('Content-Length',str(len(payload)))
                        self.end_headers()
                        self.wfile.write(payload)
                    def log_message(self, *args):
                        pass
                server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                memory_routes=Path(directory)/'memory.json'
                memory_routes.write_text(json.dumps({'copy-a':{'studio':'a'},'copy-b':{'studio':'b'}}))
                from services.user_profile.ownership_authority import bind_storage, bootstrap
                with psycopg.connect(target_dsn) as target:
                    target_storage=target.execute('SELECT storage_id FROM user_profile_storage_identity').fetchone()[0]
                with psycopg.connect(source_dsn) as authority:
                    source_storage=authority.execute('SELECT storage_id FROM user_profile_storage_identity').fetchone()[0]
                    bind_storage(authority,'source',source_storage)
                    bind_storage(authority,'target-one',target_storage)
                    bootstrap(authority,'copy-a','target-one')
                    bootstrap(authority,'copy-b','source')
                route_file.write_text(json.dumps({'copy-a':{'owner_id':'target-one','dsn':target_dsn},
                                                  'copy-b':{'owner_id':'source','dsn':source_dsn}}))
                env=os.environ.copy()
                env.update({'PROFILE_MEMORY_ROUTES_FILE':str(memory_routes),
                            'MEMORY_API_URL':f'http://127.0.0.1:{server.server_port}',
                            'PROFILE_AUTHORITY_ENFORCED':'1','PROFILE_DEFAULT_OWNER_ID':'source'})
                with psycopg.connect(source_dsn) as db:
                    revision,config=db.execute("SELECT config_revision,config FROM applications WHERE app_id='copy-a'").fetchone()
                remote_digest=hashlib.sha256(b'remote-rotation').hexdigest()
                remote_manifest=Path(directory)/'remote-credential.json'
                remote_manifest.write_text(json.dumps({'app_id':'copy-a','config_revision':revision,'config':config,
                    'tenants':['studio'],'credential':{'sha256':remote_digest,'principal':'backend',
                    'permissions':['profile.manage'],'tenants':['studio']}}))
                remote_result=subprocess.run([sys.executable,'-m','services.common.register','register',str(remote_manifest)],
                                             env=env,capture_output=True,text=True,timeout=15)
                self.assertEqual(remote_result.returncode,0,remote_result.stderr)
                parallel_manifests=[]
                for i in range(2):
                    payload=json.loads(remote_manifest.read_text())
                    payload['credential']['sha256']=hashlib.sha256(f'parallel-remote-{i}'.encode()).hexdigest()
                    path=Path(directory)/f'parallel-{i}.json'
                    path.write_text(json.dumps(payload))
                    parallel_manifests.append(path)
                def rotate_parallel(path):
                    return subprocess.run([sys.executable,'-m','services.common.register','register',str(path)],
                                          env=env,capture_output=True,text=True,timeout=20)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results=list(pool.map(rotate_parallel,parallel_manifests))
                for result in results:
                    self.assertEqual(result.returncode,0,result.stderr)
                for path in parallel_manifests:
                    digest=bytes.fromhex(json.loads(path.read_text())['credential']['sha256'])
                    for endpoint in (source_dsn,target_dsn):
                        with psycopg.connect(endpoint) as db:
                            self.assertIsNotNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',(digest,)).fetchone())
                for endpoint in (source_dsn,target_dsn):
                    with psycopg.connect(endpoint) as db:
                        self.assertIsNotNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',
                                                      (bytes.fromhex(remote_digest),)).fetchone())
                with patch.dict(os.environ,env):
                    rotated_client=TestClient(create_app())
                    rotated=rotated_client.get('/v1/users/u/claims',headers={'Authorization':'Bearer remote-rotation'})
                    self.assertEqual(rotated.status_code,200,rotated.text)
                remote_revocation=Path(directory)/'remote-revoke'
                remote_revocation.write_text(remote_digest)
                revoked=subprocess.run([sys.executable,'-m','services.common.register','revoke',str(remote_revocation)],
                                       env=env,capture_output=True,text=True,timeout=15)
                self.assertEqual(revoked.returncode,0,revoked.stderr)
                with patch.dict(os.environ,env):
                    self.assertEqual(rotated_client.get('/v1/users/u/claims',headers={'Authorization':'Bearer remote-rotation'}).status_code,401)
                for endpoint in (source_dsn,target_dsn):
                    with psycopg.connect(endpoint) as db:
                        self.assertIsNotNone(db.execute('SELECT revoked_at FROM credentials WHERE credential_digest=%s',
                                                        (bytes.fromhex(remote_digest),)).fetchone()[0])
                # Lose the registration result after the owner commits but
                # before the authority commits: the token stays inactive.
                from services.common.register import _authority_operation
                interrupted_manifest=json.loads(remote_manifest.read_text())
                interrupted_manifest['credential']['sha256']=hashlib.sha256(b'interrupted-rotation').hexdigest()
                interrupted_digest=bytes.fromhex(interrupted_manifest['credential']['sha256'])
                commit=psycopg.Connection.commit
                def lose_registration_result(connection):
                    if connection.info.port == int(os.environ['TEST_TARGET_PG_PORT']):
                        commit(connection)
                        raise psycopg.OperationalError('simulated lost owner result')
                    return commit(connection)
                with patch.dict(os.environ,env), patch.object(psycopg.Connection,'commit',autospec=True,side_effect=lose_registration_result):
                    with self.assertRaises(psycopg.OperationalError):
                        _authority_operation('register',interrupted_manifest)
                with psycopg.connect(source_dsn) as db:
                    self.assertIsNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',(interrupted_digest,)).fetchone())
                with psycopg.connect(target_dsn) as db:
                    self.assertIsNotNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',(interrupted_digest,)).fetchone())
                with patch.dict(os.environ,env):
                    self.assertEqual(rotated_client.get('/v1/users/u/claims',headers={'Authorization':'Bearer interrupted-rotation'}).status_code,401)
                    _authority_operation('register',interrupted_manifest)
                    self.assertEqual(rotated_client.get('/v1/users/u/claims',headers={'Authorization':'Bearer interrupted-rotation'}).status_code,200)
                # If the owner commit fails after central revocation, access
                # remains denied and the same operation repairs the owner.
                leaked=[]
                def fail_owner_commit(connection):
                    if connection.info.port == int(os.environ['TEST_TARGET_PG_PORT']):
                        leaked.append(connection)
                        raise psycopg.OperationalError('simulated owner commit failure')
                    return commit(connection)
                try:
                    with patch.dict(os.environ,env), patch.object(psycopg.Connection,'commit',autospec=True,side_effect=fail_owner_commit):
                        with self.assertRaises(psycopg.OperationalError):
                            _authority_operation('revoke',interrupted_manifest['credential']['sha256'])
                finally:
                    for connection in leaked:
                        connection.close()
                with patch.dict(os.environ,env):
                    self.assertEqual(rotated_client.get('/v1/users/u/claims',headers={'Authorization':'Bearer interrupted-rotation'}).status_code,401)
                    _authority_operation('revoke',interrupted_manifest['credential']['sha256'])
                for endpoint in (source_dsn,target_dsn):
                    with psycopg.connect(endpoint) as db:
                        self.assertIsNotNone(db.execute('SELECT revoked_at FROM credentials WHERE credential_digest=%s',
                                                        (interrupted_digest,)).fetchone()[0])
                subject_manifest=Path(directory)/'subject.json'
                for dsn,app in ((target_dsn,'copy-a'),(source_dsn,'copy-b')):
                    subject_manifest.write_text(json.dumps({'app_id':app,'tenant':'studio',
                                                            'principal':'backend','user':'operator-user'}))
                    completed=subprocess.run([sys.executable,'-m','services.common.register_subject',str(subject_manifest)],
                        env=env,capture_output=True,text=True,timeout=15)
                    self.assertEqual(completed.returncode,0,completed.stderr)
                    with psycopg.connect(dsn) as db:
                        self.assertIsNotNone(db.execute('''SELECT 1 FROM service_subject_grants
                            WHERE app_id=%s AND user_id='operator-user' ''',(app,)).fetchone())
                with psycopg.connect(source_dsn) as db:
                    self.assertIsNone(db.execute('''SELECT 1 FROM service_subject_grants
                        WHERE app_id='copy-a' AND user_id='operator-user' ''').fetchone())
                with psycopg.connect(target_dsn) as db:
                    revision,fields=db.execute('''SELECT revision,fields FROM profile_dictionary_revisions
                        WHERE app_id='copy-a' AND is_current''').fetchone()
                dictionary_manifest=Path(directory)/'dictionary.json'
                dictionary_manifest.write_text(json.dumps({'app_id':'copy-a','expected_revision':revision,'fields':fields}))
                dictionary_result=subprocess.run([sys.executable,'-m','services.user_profile.publish_dictionary',str(dictionary_manifest)],
                    env=env,capture_output=True,text=True,timeout=15)
                self.assertEqual(dictionary_result.returncode,0,dictionary_result.stderr)
                projection_manifest=Path(directory)/'projection.json'
                projection_manifest.write_text(json.dumps({'app_id':'copy-a','tenant':'studio','principal':'backend',
                    'user':'operator-user','persona':'p','relation':'r','channel':'web','audience':'private',
                    'scene':None,'branch':'main','allow_initiative':False}))
                projection_result=subprocess.run([sys.executable,'-m','services.user_profile.register_projection',
                    'register',str(projection_manifest)],env=env,capture_output=True,text=True,timeout=15)
                self.assertEqual(projection_result.returncode,0,projection_result.stderr)
                with psycopg.connect(target_dsn) as db:
                    self.assertIsNotNone(db.execute('''SELECT 1 FROM user_profile_projection_grants
                        WHERE app_id='copy-a' AND user_id='operator-user' ''').fetchone())
                # The isolated clock test deliberately clears timestamps; a real
                # Compose worker must be allowed to recover those immediately.
                if not os.environ.get('PROFILE_TEST_SHARED_HOUSEKEEPING'):
                    clock_rows=[]
                    with psycopg.connect(source_dsn) as db:
                        neighbour_xid,neighbour_time=db.execute('''SELECT r.commit_transaction::text,l.committed_at
                            FROM user_profile_claims c JOIN user_profile_claim_revisions r USING (claim_id)
                            JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction
                            WHERE c.app_id='clock-neighbour' LIMIT 1''').fetchone()
                        db.execute('UPDATE user_profile_commit_ledger SET committed_at=NULL WHERE transaction_id=%s::xid8',
                                   (neighbour_xid,))
                    for dsn,app in ((target_dsn,'copy-a'),(source_dsn,'copy-b')):
                        with psycopg.connect(dsn) as db:
                            xid,original_time=db.execute('''SELECT r.commit_transaction::text,l.committed_at
                                FROM user_profile_claims c JOIN user_profile_claim_revisions r
                                  ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
                                JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction
                                WHERE c.app_id=%s ORDER BY c.created_at DESC LIMIT 1''',(app,)).fetchone()
                            self.assertIsNotNone(original_time)
                            db.execute('UPDATE user_profile_commit_ledger SET committed_at=NULL WHERE transaction_id=%s::xid8',(xid,))
                            clock_rows.append((dsn,xid,original_time))
                    route_file.write_text(json.dumps({'copy-a':{'owner_id':'target-one','dsn':source_dsn},
                                                      'copy-b':{'owner_id':'source','dsn':source_dsn}}))
                    clock=subprocess.Popen([sys.executable,'-m','services.user_profile.housekeeping'],
                        env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    try:
                        deadline=time.monotonic()+15
                        values=[]
                        while time.monotonic()<deadline and clock.poll() is None:
                            with psycopg.connect(source_dsn) as db:
                                current_b=db.execute('SELECT committed_at FROM user_profile_commit_ledger WHERE transaction_id=%s::xid8',
                                                     (clock_rows[1][1],)).fetchone()[0]
                            if current_b is not None:
                                break
                            time.sleep(.05)
                        self.assertEqual(current_b,clock_rows[1][2])
                        with psycopg.connect(target_dsn) as db:
                            self.assertIsNone(db.execute('SELECT committed_at FROM user_profile_commit_ledger WHERE transaction_id=%s::xid8',
                                                         (clock_rows[0][1],)).fetchone()[0])
                        route_file.write_text(json.dumps({'$owners':{'source':source_dsn,'target-one':target_dsn}}))
                        while time.monotonic()<deadline and clock.poll() is None:
                            values=[]
                            for dsn,xid,_ in clock_rows:
                                with psycopg.connect(dsn) as db:
                                    values.append(db.execute('SELECT committed_at FROM user_profile_commit_ledger WHERE transaction_id=%s::xid8',
                                                             (xid,)).fetchone()[0])
                            if all(value is not None for value in values):
                                break
                            time.sleep(.05)
                        self.assertEqual(values,[row[2] for row in clock_rows])
                        with psycopg.connect(source_dsn) as db:
                            self.assertIsNone(db.execute('SELECT committed_at FROM user_profile_commit_ledger WHERE transaction_id=%s::xid8',
                                                         (neighbour_xid,)).fetchone()[0])
                            db.execute('UPDATE user_profile_commit_ledger SET committed_at=%s WHERE transaction_id=%s::xid8',
                                       (neighbour_time,neighbour_xid))
                    finally:
                        clock.terminate()
                        clock.wait(timeout=10)
                route_file.write_text(json.dumps({'copy-a':{'owner_id':'target-one','dsn':source_dsn},
                                                  'copy-b':{'owner_id':'source','dsn':source_dsn}}))
                process=subprocess.Popen([sys.executable,'-m','services.user_profile.notice_worker'],
                    env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                try:
                    deadline=time.monotonic()+15
                    while not delivered and time.monotonic()<deadline and process.poll() is None:
                        time.sleep(.05)
                    self.assertEqual(delivered,[('copy-b','Bearer b')])
                    route_file.write_text(json.dumps({'$owners':{'source':source_dsn,'target-one':target_dsn}}))
                    while len(delivered)<2 and time.monotonic()<deadline and process.poll() is None:
                        time.sleep(.05)
                    self.assertCountEqual(delivered,[('copy-a','Bearer a'),('copy-b','Bearer b')])
                    pending=2
                    while pending and time.monotonic()<deadline and process.poll() is None:
                        pending=0
                        for dsn,app in ((target_dsn,'copy-a'),(source_dsn,'copy-b')):
                            with psycopg.connect(dsn) as db:
                                pending+=db.execute('''SELECT count(*) FROM user_profile_outbox
                                    WHERE app_id=%s AND delivered_at IS NULL''',(app,)).fetchone()[0]
                        if pending:
                            time.sleep(.05)
                    self.assertEqual(pending,0)
                    for dsn,app in ((target_dsn,'copy-a'),(source_dsn,'copy-b')):
                        with psycopg.connect(dsn) as db:
                            claim_id=db.execute('SELECT claim_id FROM user_profile_claims WHERE app_id=%s LIMIT 1',
                                                (app,)).fetchone()[0]
                            register_decision(db,(app,'studio','u'),'backend','process-recovery',claim_id,
                                              canonical_hash('command'),canonical_hash('evidence'))
                    route_file.write_text(json.dumps({'copy-a':{'owner_id':'target-one','dsn':source_dsn},
                                                      'copy-b':{'owner_id':'source','dsn':source_dsn}}))
                    recovery=subprocess.Popen([sys.executable,'-m','services.user_profile.confirmation_recovery'],
                        env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                    try:
                        deadline=time.monotonic()+15
                        while not resolved_calls and time.monotonic()<deadline and recovery.poll() is None:
                            time.sleep(.05)
                        self.assertEqual(resolved_calls,[('copy-b','Bearer b')])
                        route_file.write_text(json.dumps({'$owners':{'source':source_dsn,'target-one':target_dsn}}))
                        unresolved=2
                        while unresolved and time.monotonic()<deadline and recovery.poll() is None:
                            unresolved=0
                            for dsn,app in ((target_dsn,'copy-a'),(source_dsn,'copy-b')):
                                with psycopg.connect(dsn) as db:
                                    unresolved+=db.execute('''SELECT count(*) FROM user_profile_confirmation_decisions
                                        WHERE app_id=%s AND resolved_at IS NULL''',(app,)).fetchone()[0]
                            if unresolved:
                                time.sleep(.05)
                        self.assertEqual(unresolved,0)
                        self.assertCountEqual(resolved_calls,[('copy-a','Bearer a'),('copy-b','Bearer b')])
                    finally:
                        recovery.terminate()
                        recovery.wait(timeout=10)
                finally:
                    process.terminate()
                    process.wait(timeout=10)
                    server.shutdown()
                    server.server_close()
                    thread.join(timeout=5)
                route_file.write_text('{')
                self.assertEqual(configured.get('/v1/users/u/claims',
                    headers={'Authorization':'Bearer copy-a'}).status_code,503)
        with self.assertRaises(ValueError):
            copy()  # Never overwrite an existing target application.
        from services.user_profile.transfer_copy import copy_closed_app_to_store
        from services.user_profile.transfer_compare import _fingerprint, _query
        from services.user_profile.transfer_inventory import SCOPED, INDIRECT
        # Start the locked HTTP server while the original owner is still open,
        # and keep this exact process throughout both transfers.
        verify_real_container()
        with psycopg.connect(source_dsn,autocommit=True) as db:
            self.assertTrue(close_for_transfer(db,'copy-b'))
        verify_real_container(expect_closed=True)
        with psycopg.connect(target_dsn) as db:
            db.execute("UPDATE user_profile_commit_boundary SET migrated_at=migrated_at + interval '1 day'")
        def target_snapshot():
            with psycopg.connect(target_dsn) as db:
                db.execute("SET LOCAL TIME ZONE 'UTC'")
                return ({table:_fingerprint(db,_query(table),('copy-a',)) for table in SCOPED | INDIRECT},
                        db.execute('SELECT migrated_at FROM user_profile_commit_boundary').fetchone()[0])
        before=target_snapshot()
        copied_tables=[]
        def fail_shared_copy(*args):
            original_copy(*args)
            copied_tables.append(True)
            if len(copied_tables)==5:
                raise RuntimeError('simulated shared destination failure')
        with patch.object(transfer_copy,'_binary_copy',side_effect=fail_shared_copy), \
             psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target, \
             psycopg.connect(target_dsn,autocommit=True) as allocator, self.assertRaises(RuntimeError):
            copy_closed_app_to_store(source,target,allocator,'copy-b')
        self.assertEqual(target_snapshot(),before)
        with psycopg.connect(target_dsn) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM applications WHERE app_id='copy-b'").fetchone())
        with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target, \
             psycopg.connect(target_dsn,autocommit=True) as allocator:
            copied=copy_closed_app_to_store(source,target,allocator,'copy-b')
        self.assertFalse(copied['authorizes_cutover'])
        self.assertEqual(target_snapshot(),before)
        with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target:
            checked=compare(source,target,'copy-b')
            self.assertFalse(checked['commit_boundary_identical'])
            self.assertTrue(checked['portable_revisions_identical'])
            self.assertTrue(all(row['identical'] for table,row in checked['tables'].items()
                                if table not in ('user_profile_claim_revisions','user_profile_commit_ledger')))
            self.assertEqual(source.execute("SELECT legacy_boundary FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),
                             target.execute("SELECT legacy_boundary FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone())
            self.assertEqual(target.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(True,))
            # The destination has another global migration boundary.  Legacy
            # revisions must nevertheless have the same historical visibility
            # for the transferred application on both owners.
            boundary=source.execute("SELECT legacy_boundary FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone()[0]
            for db in (source,target):
                with self.assertRaises(psycopg.Error), db.transaction():
                    db.execute('SELECT user_profile_known_by_app(NULL,%s,%s)',
                               (boundary-timedelta(microseconds=1),'copy-b')).fetchone()
                for cutoff in (boundary,boundary+timedelta(microseconds=1)):
                    self.assertEqual(db.execute('SELECT user_profile_known_by_app(NULL,%s,%s)',
                                                (cutoff,'copy-b')).fetchone(),(True,))
        with psycopg.connect(source_dsn) as source, psycopg.connect(target_dsn) as target, \
             psycopg.connect(target_dsn,autocommit=True) as allocator, self.assertRaises(ValueError):
            copy_closed_app_to_store(source,target,allocator,'copy-b')
        from services.user_profile.transfer_preflight import preflight
        def check_preflight():
            with psycopg.connect(source_dsn,autocommit=True) as left_guard, \
                 psycopg.connect(target_dsn,autocommit=True) as right_guard, \
                 psycopg.connect(source_dsn) as left, psycopg.connect(target_dsn) as right:
                return preflight(left_guard,right_guard,left,right,'copy-b')
        result=check_preflight()
        self.assertTrue(result['snapshots_match'])
        self.assertFalse(result['authorizes_cutover'])
        with psycopg.connect(target_dsn) as db:
            db.execute("UPDATE user_profile_transfer_gates SET legacy_boundary=legacy_boundary + interval '1 second' WHERE app_id='copy-b'")
        with self.assertRaisesRegex(ValueError,'snapshots differ'):
            check_preflight()
        with psycopg.connect(target_dsn) as db:
            db.execute("UPDATE user_profile_transfer_gates SET legacy_boundary=legacy_boundary - interval '1 second' WHERE app_id='copy-b'")
            self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(True,))
        with psycopg.connect(source_dsn,autocommit=True) as busy:
            from services.user_profile.request_gate import try_exclusive
            self.assertTrue(try_exclusive(busy,'copy-b'))
            with self.assertRaisesRegex(ValueError,'busy'):
                check_preflight()
        # The authority is stored separately from transferred app data.
        from services.user_profile.ownership_authority import bootstrap, lease, reserve
        from uuid import uuid4
        import threading
        with psycopg.connect(source_dsn) as authority:
            self.assertEqual(bootstrap(authority,'copy-b','source'),{'owner_id':'source','epoch':0})
        with psycopg.connect(target_dsn) as target:
            self.assertIsNone(target.execute("SELECT 1 FROM user_profile_ownership_authority WHERE app_id='copy-b'").fetchone())
        barrier=threading.Barrier(2)
        def try_reserve(target):
            token=uuid4()
            with psycopg.connect(source_dsn) as authority:
                barrier.wait(timeout=10)
                try:
                    result=reserve(authority,'copy-b','source',target,0,token)
                    authority.commit()
                    return result
                except ValueError:
                    return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes=list(pool.map(try_reserve,['target-one','target-one']))
        winners=[result for result in outcomes if result is not None]
        self.assertEqual(len(winners),1)
        self.assertFalse(winners[0]['authorizes_cutover'])
        with psycopg.connect(source_dsn) as authority:
            replay=reserve(authority,'copy-b','source',winners[0]['target_id'],0,winners[0]['transition_id'])
            self.assertEqual(replay,winners[0])
            with self.assertRaises(ValueError):
                reserve(authority,'copy-b','source','another',0,uuid4())
        from services.user_profile.transfer_controller import commit_closed_copy
        def commit_copy():
            return commit_closed_copy(source_dsn,source_dsn,target_dsn,'copy-b','source',
                                      winners[0]['target_id'],0,winners[0]['transition_id'])
        with self.assertRaisesRegex(ValueError,'storage binding'):
            commit_closed_copy(source_dsn,source_dsn,target_dsn,'copy-b',winners[0]['target_id'],
                               'source',0,winners[0]['transition_id'])
        with psycopg.connect(target_dsn) as db:
            db.execute("UPDATE user_profile_transfer_gates SET legacy_boundary=legacy_boundary + interval '1 second' WHERE app_id='copy-b'")
        with self.assertRaisesRegex(ValueError,'snapshots differ'):
            commit_copy()
        with psycopg.connect(source_dsn) as db:
            row=db.execute("SELECT owner_id,epoch,transition_id FROM user_profile_ownership_authority WHERE app_id='copy-b'").fetchone()
            self.assertEqual((row[0],row[1],str(row[2])),('source',0,winners[0]['transition_id']))
        with psycopg.connect(target_dsn) as db:
            db.execute("UPDATE user_profile_transfer_gates SET legacy_boundary=legacy_boundary - interval '1 second' WHERE app_id='copy-b'")
        import services.user_profile.transfer_preflight as transfer_preflight
        actual_compare=transfer_preflight.compare
        def kill_guard_after_compare(*args):
            result=actual_compare(*args)
            with psycopg.connect(source_dsn,autocommit=True) as db:
                rows=db.execute('''SELECT pid FROM pg_stat_activity WHERE datname=current_database()
                    AND pid<>pg_backend_pid() AND state='idle'
                    AND query LIKE '%SELECT closed,epoch FROM user_profile_transfer_gates%' ''').fetchall()
                self.assertEqual(len(rows),1)
                self.assertTrue(db.execute('SELECT pg_terminate_backend(%s,5000)',rows[0]).fetchone()[0])
            return result
        with patch.object(transfer_preflight,'compare',side_effect=kill_guard_after_compare), self.assertRaises(psycopg.Error):
            commit_copy()
        with psycopg.connect(source_dsn) as db:
            self.assertEqual(db.execute("SELECT owner_id,epoch FROM user_profile_ownership_authority WHERE app_id='copy-b'").fetchone(),('source',0))
        decision=commit_copy()
        verify_real_container(expect_closed=True)
        self.assertFalse(decision['destination_open'])
        self.assertFalse(decision['replayed'])
        self.assertTrue(commit_copy()['replayed'])
        for dsn in (source_dsn,target_dsn):
            with psycopg.connect(dsn) as db:
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(True,))
        from services.user_profile.transfer_controller import open_committed_target
        def open_target():
            return open_committed_target(source_dsn,target_dsn,'copy-b',winners[0]['target_id'],0,winners[0]['transition_id'])
        # A direct controller call cannot substitute another physical database
        # for the registered target even if it contains the same application.
        with self.assertRaisesRegex(ValueError,'storage binding'):
            open_committed_target(source_dsn,source_dsn,'copy-b',winners[0]['target_id'],0,winners[0]['transition_id'])
        with psycopg.connect(target_dsn) as db:
            db.execute("UPDATE user_profile_transfer_gates SET epoch=epoch+1 WHERE app_id='copy-b'")
        with self.assertRaisesRegex(ValueError,'gate changed'):
            open_target()
        with psycopg.connect(target_dsn) as db:
            db.execute("UPDATE user_profile_transfer_gates SET epoch=epoch-1 WHERE app_id='copy-b'")
        from services.user_profile.transfer_controller import recover_committed
        with tempfile.TemporaryDirectory() as switched_directory:
            switched_file=Path(switched_directory)/'routes.json'
            automatic_file=Path(switched_directory)/'authority-routes.json'
            automatic_content=json.dumps({'$owners':{'source':source_dsn,'target-one':target_dsn}})
            automatic_file.write_text(automatic_content)
            automatic_env={'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn,
                'PROFILE_DATABASE_ROUTES_FILE':str(automatic_file),'PROFILE_AUTHORITY_ENFORCED':'1',
                'PROFILE_DEFAULT_OWNER_ID':'source'}
            with patch.dict(os.environ,automatic_env):
                automatic=TestClient(create_app())
                self.assertEqual(automatic.get('/health/ready').status_code,200)
                automatic_file.write_text('{invalid')
                self.assertEqual(automatic.get('/health/ready').status_code,503)
                automatic_file.write_text(json.dumps({'$owners':{'target-one':target_dsn}}))
                self.assertEqual(automatic.get('/health/ready').status_code,503)
                automatic_file.unlink()
                self.assertEqual(automatic.get('/health/ready').status_code,503)
                automatic_file.write_text(automatic_content)
                self.assertEqual(automatic.get('/health/ready').status_code,200)
                self.assertEqual(automatic.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'}).status_code,503)
            # Opening commits, then a missing route file interrupts publication.
            with self.assertRaises((OSError,ValueError)):
                recover_committed(source_dsn,target_dsn,switched_file,'copy-b',winners[0]['target_id'],
                                  0,winners[0]['transition_id'])
            with psycopg.connect(target_dsn) as db:
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(False,))
            with psycopg.connect(source_dsn) as db:
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(True,))
            with patch.dict(os.environ,automatic_env):
                automatic=TestClient(create_app())
                response=automatic.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
                self.assertEqual(response.status_code,200,response.text)
                self.assertTrue(any(item['fact']['value']=='контрабас' for item in response.json()['items']))
                from services.user_profile.storage_routes import load_storage_routes
                stale_snapshot=load_storage_routes(source_dsn,automatic_file)
            verify_real_container()
            existing={'copy-a':{'owner_id':'target-one','dsn':target_dsn},
                      'copy-b':{'owner_id':'source','dsn':source_dsn}}
            switched_file.write_text(json.dumps(existing))
            from services.user_profile.publish_storage_route import publish
            with self.assertRaisesRegex(ValueError,'storage binding'):
                publish(source_dsn,source_dsn,switched_file,'copy-b',winners[0]['target_id'],
                        0,winners[0]['transition_id'])
            recovered=recover_committed(source_dsn,target_dsn,switched_file,'copy-b',winners[0]['target_id'],
                                        0,winners[0]['transition_id'])
            self.assertTrue(recovered['opening_replayed'])
            self.assertTrue(recovered['route_published'])
            self.assertTrue(open_target()['replayed'])
            published={'owner_id':recovered['owner_id'],'epoch':recovered['epoch']}
            self.assertEqual(published,{'owner_id':winners[0]['target_id'],'epoch':1})
            saved=json.loads(switched_file.read_text())
            self.assertEqual(saved['copy-a'],existing['copy-a'])
            self.assertEqual(saved['copy-b'],{'owner_id':winners[0]['target_id'],'dsn':target_dsn})
            self.assertEqual(publish(source_dsn,target_dsn,switched_file,'copy-b',winners[0]['target_id'],
                                     0,winners[0]['transition_id']),published)
            with self.assertRaises(ValueError):
                publish(source_dsn,target_dsn,switched_file,'copy-b','wrong',0,winners[0]['transition_id'])
            self.assertEqual(json.loads(switched_file.read_text()),saved)
            with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn,
                    'PROFILE_DATABASE_ROUTES_FILE':str(switched_file),'PROFILE_AUTHORITY_ENFORCED':'1',
                    'PROFILE_DEFAULT_OWNER_ID':'source'}):
                switched=TestClient(create_app())
                response=switched.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
                self.assertEqual(response.status_code,200,response.text)
                self.assertTrue(any(item['fact']['value']=='контрабас' for item in response.json()['items']))
                added=switched.post('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b',
                    'Idempotency-Key':'after-switch'},json={'expected_profile_version':4,'input':{
                        'fact':{'field':'human.name','value':'после переноса','kind':'stated_fact'},
                        'basis':{'type':'setting','form_id':'after-switch'}}})
                self.assertEqual(added.status_code,201,added.text)
                added_id=added.json()['claim_id']
                forgotten=switched.post(f'/v1/users/u/claims/{added_id}/changes',
                    headers={'Authorization':'Bearer copy-b','Idempotency-Key':'after-switch-forget'},json={
                        'action':'forget','expected_profile_version':5,'expected_revision':1})
                self.assertEqual(forgotten.status_code,200,forgotten.text)
            # Drain the new owner's outbox through the real Memory HTTP API
            # before reserving the return transition.
            import socket
            import requests
            from services.memory.register_profile_notifier import register_notifier
            memory_dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
            with psycopg.connect(memory_dsn) as db:
                migrate(db,'memory')
                memory_config=db.execute("SELECT config_revision,config FROM applications WHERE app_id='copy-b'").fetchone()
                revision, config = memory_config if memory_config else (1, {})
                register(db,{'app_id':'copy-b','config_revision':revision,'config':config,'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(b'reverse-token').hexdigest(),'principal':'notifier',
                                  'permissions':['profile.invalidate'],'tenants':['studio']}})
                register_notifier(db,{'app_id':'copy-b','tenant':'studio','principal':'notifier','user':'u'})
            compose_mode = bool(os.environ.get('PROFILE_TEST_COMPOSE_PROJECT'))
            memory_process = None
            worker = None
            mounted_routes = None
            original_routes = None
            if compose_mode:
                memory_root = 'http://127.0.0.1:' + os.environ['MEMORY_PORT']
            else:
                with socket.socket() as listener:
                    listener.bind(('127.0.0.1',0))
                    memory_port=listener.getsockname()[1]
                memory_root=f'http://127.0.0.1:{memory_port}'
                memory_env=os.environ.copy()
                memory_env.update({'DATABASE_URL':memory_dsn,'COMPANION_SERVICE':'memory'})
                memory_process=subprocess.Popen([sys.executable,'-m','uvicorn','services.common.python_app:create_app',
                    '--factory','--host','127.0.0.1','--port',str(memory_port)],env=memory_env,
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            reverse_routes=Path(switched_directory)/'notice-routes.json'
            reverse_routes.write_text(json.dumps({'copy-b':{'studio':'reverse-token'}}))
            reverse_env=os.environ.copy()
            reverse_env.update({'DATABASE_URL':source_dsn,'PROFILE_DATABASE_ROUTES_FILE':str(switched_file),
                'PROFILE_MEMORY_ROUTES_FILE':str(reverse_routes),
                'MEMORY_API_URL':memory_root,
                'PROFILE_AUTHORITY_ENFORCED':'1','PROFILE_DEFAULT_OWNER_ID':'source'})
            try:
                deadline=time.monotonic()+15
                while time.monotonic()<deadline and (memory_process is None or memory_process.poll() is None):
                    try:
                        requests.get(memory_root+'/health/ready',timeout=.5).raise_for_status()
                        break
                    except requests.RequestException:
                        time.sleep(.05)
                else:
                    self.fail('Memory HTTP process did not start')
                with psycopg.connect(target_dsn) as db:
                    expected_events={str(row[0]) for row in db.execute("SELECT event_id FROM user_profile_outbox WHERE app_id='copy-b' AND delivered_at IS NULL").fetchall()}
                self.assertEqual(len(expected_events),2)
                with psycopg.connect(memory_dsn) as db:
                    previous_events={str(row[0]) for row in db.execute("SELECT event_id FROM memory_profile_notice_events WHERE app_id='copy-b'").fetchall()}
                if compose_mode:
                    # The live worker reads this mounted file every iteration.
                    # Keep its inode because a Docker file bind would otherwise
                    # continue pointing at the replaced file.
                    mounted_routes=Path(os.environ['PROFILE_MEMORY_ROUTES_FILE'])
                    original_routes=mounted_routes.read_text()
                    routes=json.loads(original_routes)
                    routes['copy-b']={'studio':'reverse-token'}
                    mounted_routes.write_text(json.dumps(routes))
                else:
                    worker=subprocess.Popen([sys.executable,'-m','services.user_profile.notice_worker'],env=reverse_env,
                                            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                deadline=time.monotonic()+20
                pending=1
                while time.monotonic()<deadline and (worker is None or worker.poll() is None):
                    with psycopg.connect(target_dsn) as db:
                        pending=db.execute("SELECT count(*) FROM user_profile_outbox WHERE app_id='copy-b' AND delivered_at IS NULL").fetchone()[0]
                    if not pending:
                        break
                    time.sleep(.05)
                self.assertEqual(pending,0)
                with psycopg.connect(memory_dsn) as db:
                    received={str(row[0]) for row in db.execute("SELECT event_id FROM memory_profile_notice_events WHERE app_id='copy-b'").fetchall()}
                self.assertEqual(received - previous_events,expected_events)
            finally:
                if mounted_routes is not None and original_routes is not None:
                    mounted_routes.write_text(original_routes)
                if worker is not None:
                    worker.terminate()
                    worker.wait(timeout=10)
                if memory_process is not None:
                    memory_process.terminate()
                    memory_process.wait(timeout=10)
            reverse_transition=uuid4()
            from services.user_profile.transfer_bindings import load_bindings
            bindings_file=Path(switched_directory)/'bindings.json'
            bindings_file.write_text(json.dumps({'authority_dsn':source_dsn,
                'owners':{'source':source_dsn,winners[0]['target_id']:target_dsn}}))
            bindings=load_bindings(bindings_file)
            operator_env=os.environ.copy()
            operator_env.update(automatic_env)
            def operate(operation, *options, env=operator_env):
                if compose_mode:
                    directory=Path(os.environ['PROFILE_TEST_COMPOSE_LOCKDIR']) / 'profile-authority-routes'
                    source_url='postgresql://companion_user_profile:test-user@postgres:5432/companion_user_profile'
                    target_url=('postgresql://companion_user_profile:test-user@' +
                                os.environ['PROFILE_TEST_TARGET_CONTAINER'] + ':5432/companion_user_profile')
                    (directory/'bindings.json').write_text(json.dumps({'authority_dsn':source_url,
                        'owners':{'source':source_url,'target-one':target_url}}))
                    command=['docker','exec',live_container['id'],'python','-m',
                        'services.user_profile.transfer_operator',operation,
                        '/run/companion/profile-storage/bindings.json','copy-b',winners[0]['target_id'],
                        'source','1',str(reverse_transition),*options]
                else:
                    command=[sys.executable,'-m','services.user_profile.transfer_operator',operation,str(bindings_file),
                             'copy-b',winners[0]['target_id'],'source','1',str(reverse_transition),*options]
                result=subprocess.run(command,env=env,capture_output=True,text=True,timeout=30)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertNotIn('test-user',result.stdout+result.stderr)
                return json.loads(result.stdout)
            wrong_env=operator_env | {'PROFILE_AUTHORITY_ENFORCED':'0'}
            denied_command=[sys.executable,'-m','services.user_profile.transfer_operator','reserve',str(bindings_file),
                            'copy-b',winners[0]['target_id'],'source','1',str(reverse_transition)]
            denied_operator=subprocess.run(denied_command,env=wrong_env,capture_output=True,text=True,timeout=15)
            self.assertNotEqual(denied_operator.returncode,0)
            self.assertNotIn('test-user',denied_operator.stdout+denied_operator.stderr)
            wrong_routes=Path(switched_directory)/'operator-wrong-routes.json'
            wrong_routes.write_text(json.dumps({'$owners':{'source':target_dsn,'target-one':source_dsn}}))
            wrong_env=operator_env | {'PROFILE_DATABASE_ROUTES_FILE':str(wrong_routes)}
            denied_operator=subprocess.run(denied_command,env=wrong_env,capture_output=True,text=True,timeout=15)
            self.assertNotEqual(denied_operator.returncode,0)
            self.assertNotIn('test-user',denied_operator.stdout+denied_operator.stderr)
            with self.assertRaises(ValueError):
                bindings.reserve_and_close('copy-b','unregistered','source',1,reverse_transition)
            alias_file=Path(switched_directory)/'alias-bindings.json'
            alias_file.write_text(json.dumps({'authority_dsn':source_dsn,
                'owners':{winners[0]['target_id']:target_dsn,
                          'alias':target_dsn.replace('127.0.0.1','localhost')}}))
            with self.assertRaisesRegex(ValueError,'same database'):
                load_bindings(alias_file).reserve_and_close(
                    'copy-b',winners[0]['target_id'],'alias',1,uuid4())
            with psycopg.connect(source_dsn) as authority:
                self.assertEqual(authority.execute("SELECT transition_id FROM user_profile_ownership_authority WHERE app_id='copy-b'").fetchone(),(None,))
            with psycopg.connect(target_dsn) as db:
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(False,))
            # A physical clone can have a different address but retains the
            # same storage identity; do not reserve or close either owner.
            with psycopg.connect(source_dsn,autocommit=True) as db:
                source_identity=db.execute('SELECT storage_id FROM user_profile_storage_identity').fetchone()[0]
                migrate(db,'user-profile')
                self.assertEqual(db.execute('SELECT storage_id FROM user_profile_storage_identity').fetchone()[0],source_identity)
            with psycopg.connect(target_dsn,autocommit=True) as db:
                target_identity=db.execute('SELECT storage_id FROM user_profile_storage_identity').fetchone()[0]
                self.assertNotEqual(source_identity,target_identity)
                from services.user_profile.ownership_authority import bind_storage
                command=[sys.executable,'-m','services.user_profile.bind_owner_storage',str(bindings_file),'source']
                provision=subprocess.run(command,capture_output=True,text=True,check=True)
                self.assertNotIn(source_dsn,provision.stdout+provision.stderr)
                self.assertEqual(json.loads(provision.stdout)['storage_id'],str(source_identity))
                with psycopg.connect(source_dsn,autocommit=True) as authority:
                    self.assertEqual(bind_storage(authority,'source',source_identity),
                        bind_storage(authority,'source',source_identity))
                    bind_storage(authority,winners[0]['target_id'],target_identity)
                    with self.assertRaisesRegex(ValueError,'binding conflict'):
                        bind_storage(authority,'source',target_identity)
                    with self.assertRaisesRegex(ValueError,'binding conflict'):
                        bind_storage(authority,'third-owner',target_identity)
                # Changing both DSNs in the local configuration cannot relabel
                # the two existing owners or reserve the active application.
                swapped_file=Path(switched_directory)/'swapped-bindings.json'
                swapped_file.write_text(json.dumps({'authority_dsn':source_dsn,
                    'owners':{'source':target_dsn,winners[0]['target_id']:source_dsn}}))
                with self.assertRaisesRegex(ValueError,'binding unavailable'):
                    load_bindings(swapped_file).reserve_and_close(
                        'copy-b',winners[0]['target_id'],'source',1,uuid4())
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(False,))
                # A changed endpoint after configuration validation must also
                # be rejected on the actual operation's connections.
                wrong={winners[0]['target_id']:source_identity,'source':target_identity}
                with patch.object(bindings,'_check_storage',return_value=wrong):
                    for action in (
                        lambda: bindings.reserve_and_close('copy-b',winners[0]['target_id'],'source',1,uuid4()),
                        lambda: bindings.copy('copy-b',winners[0]['target_id'],'source',1,uuid4()),
                        lambda: bindings.commit('copy-b',winners[0]['target_id'],'source',1,uuid4()),
                        lambda: bindings.recover(switched_file,'copy-b',winners[0]['target_id'],'source',1,uuid4()),
                    ):
                        with self.assertRaisesRegex(ValueError,'storage identity changed'):
                            action()
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(False,))
                try:
                    db.execute('UPDATE user_profile_storage_identity SET storage_id=%s',(source_identity,))
                    with self.assertRaisesRegex(ValueError,'same database'):
                        bindings.reserve_and_close('copy-b',winners[0]['target_id'],'source',1,uuid4())
                    from services.user_profile.transfer_copy import copy_closed_app_to_store
                    with psycopg.connect(target_dsn) as left, psycopg.connect(source_dsn) as right, \
                         psycopg.connect(source_dsn,autocommit=True) as allocator:
                        with self.assertRaisesRegex(ValueError,'distinct'):
                            copy_closed_app_to_store(left,right,allocator,'copy-b')
                    from services.user_profile.transfer_preflight import preflight
                    with psycopg.connect(target_dsn,autocommit=True) as left_guard, \
                         psycopg.connect(source_dsn,autocommit=True) as right_guard, \
                         psycopg.connect(target_dsn) as left, psycopg.connect(source_dsn) as right:
                        with self.assertRaisesRegex(ValueError,'incompatible owners'):
                            preflight(left_guard,right_guard,left,right,'copy-b')
                    self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(False,))
                    with psycopg.connect(source_dsn) as authority:
                        self.assertEqual(authority.execute("SELECT transition_id FROM user_profile_ownership_authority WHERE app_id='copy-b'").fetchone(),(None,))
                finally:
                    db.execute('UPDATE user_profile_storage_identity SET storage_id=%s',(target_identity,))
            with psycopg.connect(source_dsn,autocommit=True) as authority:
                reserve(authority,'copy-b',winners[0]['target_id'],'source',1,reverse_transition)
            # The old route must stop serving as soon as the global reservation
            # is durable, even before its local gate has been closed.
            with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn,
                    'PROFILE_DATABASE_ROUTES_FILE':str(switched_file),'PROFILE_AUTHORITY_ENFORCED':'1',
                    'PROFILE_DEFAULT_OWNER_ID':'source'}):
                reserved_client=TestClient(create_app())
                denied=reserved_client.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
                self.assertEqual(denied.status_code,503,denied.text)
            with psycopg.connect(target_dsn) as db:
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(False,))
            # The authority reservation also fences operator credentials before
            # the old owner's local gate is closed. Neither an attempted new
            # key nor a revocation may diverge between the two databases.
            with psycopg.connect(target_dsn) as db:
                revision, config = db.execute("SELECT config_revision,config FROM applications WHERE app_id='copy-b'").fetchone()
            during_digest = hashlib.sha256(b'credential-during-reservation').hexdigest()
            during_manifest = Path(switched_directory) / 'during-reservation.json'
            during_manifest.write_text(json.dumps({'app_id':'copy-b','config_revision':revision,'config':config,
                'tenants':['studio'],'credential':{'sha256':during_digest,'principal':'backend',
                'permissions':['profile.manage'],'tenants':['studio']}}))
            old_digest = hashlib.sha256(b'copy-b').hexdigest()
            during_revoke = Path(switched_directory) / 'during-reservation-revoke'
            during_revoke.write_text(old_digest)
            for action, path in (('register',during_manifest),('revoke',during_revoke)):
                result = subprocess.run([sys.executable,'-m','services.common.register',action,str(path)],
                    env=operator_env,capture_output=True,text=True,timeout=20)
                self.assertNotEqual(result.returncode,0)
                self.assertNotIn('test-user',result.stdout+result.stderr)
            for endpoint in (source_dsn,target_dsn):
                with psycopg.connect(endpoint) as db:
                    self.assertIsNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',
                        (bytes.fromhex(during_digest),)).fetchone())
                    row = db.execute('SELECT revoked_at FROM credentials WHERE credential_digest=%s',
                        (bytes.fromhex(old_digest),)).fetchone()
                    self.assertEqual(row,(None,))
            from services.user_profile.transfer_controller import reserve_and_close_source
            from services.user_profile.request_gate import try_shared, release_shared
            with self.assertRaisesRegex(ValueError,'storage binding'):
                reserve_and_close_source(source_dsn,source_dsn,'copy-b',winners[0]['target_id'],
                                         'source',1,reverse_transition)
            with psycopg.connect(target_dsn,autocommit=True) as active:
                self.assertTrue(try_shared(active,'copy-b'))
                try:
                    with self.assertRaisesRegex(ValueError,'owner is busy'):
                        reserve_and_close_source(source_dsn,target_dsn,'copy-b',winners[0]['target_id'],
                                                 'source',1,reverse_transition)
                    self.assertEqual(active.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(False,))
                    with psycopg.connect(source_dsn) as authority:
                        self.assertEqual(authority.execute("SELECT transition_id FROM user_profile_ownership_authority WHERE app_id='copy-b'").fetchone(),(reverse_transition,))
                finally:
                    release_shared(active,'copy-b')
            closed=operate('reserve')
            self.assertTrue(closed['source_closed'])
            self.assertFalse(closed['replayed'])
            self.assertFalse(closed['authorizes_cutover'])
            closed_again=reserve_and_close_source(source_dsn,target_dsn,'copy-b',winners[0]['target_id'],
                                                  'source',1,reverse_transition)
            self.assertTrue(closed_again['replayed'])
            with self.assertRaises(ValueError):
                reserve_and_close_source(source_dsn,target_dsn,'copy-b',winners[0]['target_id'],
                                         'source',1,uuid4())
            from services.user_profile.transfer_copy import replace_closed_app
            def old_snapshot(app):
                with psycopg.connect(source_dsn) as db:
                    db.execute("SET LOCAL TIME ZONE 'UTC'")
                    return {table:_fingerprint(db,_query(table),(app,)) for table in SCOPED | INDIRECT}
            old_b,neighbour=old_snapshot('copy-b'),old_snapshot('copy-a')
            failed=[]
            def fail_reverse_copy(*args):
                original_copy(*args)
                failed.append(True)
                if len(failed)==5:
                    raise RuntimeError('interrupted reverse copy')
            with patch.object(transfer_copy,'_binary_copy',side_effect=fail_reverse_copy), \
                 psycopg.connect(target_dsn) as source, psycopg.connect(source_dsn) as target, \
                 psycopg.connect(source_dsn,autocommit=True) as allocator, self.assertRaises(RuntimeError):
                replace_closed_app(source,target,allocator,'copy-b')
            self.assertEqual(old_snapshot('copy-b'),old_b)
            self.assertEqual(old_snapshot('copy-a'),neighbour)
            with psycopg.connect(source_dsn) as db:
                self.assertEqual(db.execute("""SELECT tgenabled FROM pg_trigger
                    WHERE tgrelid='profile_dictionary_revisions'::regclass
                      AND tgname='profile_dictionary_immutable_revision'""").fetchone(),('O',))
            from services.user_profile.transfer_controller import copy_reserved_source
            with self.assertRaisesRegex(ValueError,'storage binding'):
                copy_reserved_source(source_dsn,source_dsn,target_dsn,'copy-b',winners[0]['target_id'],
                                     'source',1,reverse_transition,replace_existing=True)
            with self.assertRaisesRegex(ValueError,'authority conflict'):
                copy_reserved_source(source_dsn,target_dsn,source_dsn,'copy-b',winners[0]['target_id'],
                                     'source',1,uuid4(),replace_existing=True)
            self.assertEqual(old_snapshot('copy-b'),old_b)
            copy_started,continue_copy=threading.Event(),threading.Event()
            calls=[]
            def pause_reverse_copy(*args):
                calls.append(True)
                if len(calls)==1:
                    copy_started.set()
                    if not continue_copy.wait(15):
                        raise TimeoutError('copy test did not resume')
                return original_copy(*args)
            def reserved_copy():
                return copy_reserved_source(source_dsn,target_dsn,source_dsn,'copy-b',winners[0]['target_id'],
                                            'source',1,reverse_transition,replace_existing=True)
            with ThreadPoolExecutor(max_workers=1) as pool, \
                 patch.object(transfer_copy,'_binary_copy',side_effect=pause_reverse_copy):
                future=pool.submit(reserved_copy)
                try:
                    self.assertTrue(copy_started.wait(10))
                    with psycopg.connect(source_dsn,autocommit=True) as control:
                        pids=control.execute("""SELECT pid FROM pg_stat_activity
                            WHERE datname=current_database() AND pid<>pg_backend_pid()
                            AND state='idle in transaction' AND query LIKE '%user_profile_ownership_authority%'
                            AND query LIKE '%FOR SHARE%'""").fetchall()
                        self.assertEqual(len(pids),1)
                        self.assertTrue(control.execute('SELECT pg_terminate_backend(%s,5000)',pids[0]).fetchone()[0])
                finally:
                    continue_copy.set()
                with self.assertRaises(psycopg.Error):
                    future.result(timeout=20)
            with psycopg.connect(source_dsn) as db:
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(True,))
                self.assertEqual(db.execute("SELECT transition_id FROM user_profile_ownership_authority WHERE app_id='copy-b'").fetchone(),(reverse_transition,))
            self.assertEqual(old_snapshot('copy-a'),neighbour)
            # The destination transaction can already have committed even
            # though the caller cannot confirm authority; it stays closed.
            with psycopg.connect(target_dsn) as source, psycopg.connect(source_dsn) as target:
                uncertain=compare(source,target,'copy-b')
                self.assertTrue(uncertain['portable_revisions_identical'])
                self.assertTrue(all(row['identical'] for table,row in uncertain['tables'].items()
                    if table not in ('user_profile_claim_revisions','user_profile_commit_ledger')))
            reverse=operate('copy','--replace-existing')
            self.assertFalse(reverse['authorizes_cutover'])
            self.assertEqual(old_snapshot('copy-a'),neighbour)
            with psycopg.connect(source_dsn) as db:
                self.assertEqual(db.execute("""SELECT tgenabled FROM pg_trigger
                    WHERE tgrelid='profile_dictionary_revisions'::regclass
                      AND tgname='profile_dictionary_immutable_revision'""").fetchone(),('O',))
            with psycopg.connect(target_dsn) as source, psycopg.connect(source_dsn) as target:
                reverse_check=compare(source,target,'copy-b')
                self.assertTrue(reverse_check['portable_revisions_identical'])
                self.assertTrue(all(row['identical'] for table,row in reverse_check['tables'].items()
                    if table not in ('user_profile_claim_revisions','user_profile_commit_ledger')))
                self.assertEqual(target.execute('SELECT state FROM user_profile_claim_revisions WHERE claim_id=%s ORDER BY revision DESC LIMIT 1',
                                                (added_id,)).fetchone(),('forgotten',))
            committed=operate('commit')
            self.assertEqual(committed['epoch'],2)
            abort_after_commit=denied_command.copy()
            abort_after_commit[3]='abort'
            result=subprocess.run(abort_after_commit,env=operator_env,capture_output=True,text=True,timeout=15)
            self.assertNotEqual(result.returncode,0)
            with patch.dict(os.environ,automatic_env):
                self.assertEqual(automatic.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'}).status_code,503)
            verify_real_container(expect_closed=True)
            opened_back=operate('recover')
            self.assertFalse(opened_back['replayed'])
            # The marker travels with the application on the reverse copy.
            # Even a stale process pointed directly at the now-open owner is
            # unable to acquire a local gate without authority enabled.
            from services.user_profile.request_gate import try_shared
            with patch.dict(os.environ,{'PROFILE_AUTHORITY_ENFORCED':'0'}):
                with psycopg.connect(source_dsn,autocommit=True) as db:
                    self.assertEqual(db.execute("SELECT closed,requires_authority FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(False,True))
                    self.assertFalse(try_shared(db,'copy-b'))
            # The exact registration rejected during reservation can be
            # retried once the new owner is open; its token then works and can
            # be revoked through the same operator path.
            result=subprocess.run([sys.executable,'-m','services.common.register','register',str(during_manifest)],
                env=operator_env,capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            with patch.dict(os.environ,automatic_env):
                response=automatic.get('/v1/users/u/claims',headers={'Authorization':'Bearer credential-during-reservation'})
                self.assertEqual(response.status_code,200,response.text)
            during_revoke.write_text(during_digest)
            result=subprocess.run([sys.executable,'-m','services.common.register','revoke',str(during_revoke)],
                env=operator_env,capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            with patch.dict(os.environ,automatic_env):
                self.assertEqual(automatic.get('/v1/users/u/claims',headers={'Authorization':'Bearer credential-during-reservation'}).status_code,401)
            with patch.dict(os.environ,automatic_env):
                response=automatic.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
                self.assertEqual(response.status_code,200,response.text)
                self.assertFalse(any(item['claim_id']==added_id for item in response.json()['items']))
                from services.user_profile.worker_authority import worker_lease
                with self.assertRaises(ValueError):
                    with worker_lease(source_dsn,'copy-b',stale_snapshot.owner_for_app('copy-b','source')):
                        self.fail('obsolete snapshot obtained a lease')
            self.assertEqual(automatic_file.read_text(),automatic_content)
            recovered_back=bindings.recover(switched_file,'copy-b',winners[0]['target_id'],
                                              'source',1,reverse_transition)
            self.assertTrue(recovered_back['route_published'])
            self.assertEqual(json.loads(switched_file.read_text())['copy-a'],existing['copy-a'])
            with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn,
                    'PROFILE_DATABASE_ROUTES_FILE':str(switched_file),'PROFILE_AUTHORITY_ENFORCED':'1',
                    'PROFILE_DEFAULT_OWNER_ID':'source'}):
                restored=TestClient(create_app())
                response=restored.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
                self.assertEqual(response.status_code,200,response.text)
                self.assertTrue(any(item['fact']['value']=='контрабас' for item in response.json()['items']))
                self.assertFalse(any(item['claim_id']==added_id for item in response.json()['items']))
            verify_real_container(added_id)
            if compose_mode or os.environ.get('PROFILE_TEST_CLI_ROUNDTRIP'):
                # Exercise both directions entirely through the production
                # operator CLI in the same running container. Earlier checks
                # deliberately call internal functions to inject failures.
                updated_manifest=Path(switched_directory)/'updated-config.json'
                updated_config=config | {'transfer_marker':'updated'}
                updated_manifest.write_text(json.dumps({'app_id':'copy-b','config_revision':revision+1,
                    'config':updated_config,'tenants':['studio','lab'],
                    'credential':{'sha256':old_digest,'principal':'backend',
                                  'permissions':['profile.write','profile.manage'],'tenants':['studio']}}))
                result=subprocess.run([sys.executable,'-m','services.common.register','register',str(updated_manifest)],
                    env=operator_env,capture_output=True,text=True,timeout=20)
                self.assertEqual(result.returncode,0,result.stderr)
                network_access=None
                if compose_mode:
                    # Use the live API to restrict a field before the CLI
                    # roundtrip, and check its receipt on each new owner.
                    import requests
                    project_manifest=Path(switched_directory)/'copy-b-project-credential.json'
                    project_manifest.write_text(json.dumps({'app_id':'copy-b','config_revision':revision+1,
                        'config':updated_config,'tenants':['studio','lab'],
                        'credential':{'sha256':hashlib.sha256(b'copy-b-project').hexdigest(),
                            'principal':'backend','permissions':['profile.project'],'tenants':['studio']}}))
                    result=subprocess.run([sys.executable,'-m','services.common.register','register',str(project_manifest)],
                        env=operator_env,capture_output=True,text=True,timeout=20)
                    self.assertEqual(result.returncode,0,result.stderr)
                    projection_manifest=Path(switched_directory)/'copy-b-projection.json'
                    projection_manifest.write_text(json.dumps({'app_id':'copy-b','tenant':'studio',
                        'principal':'backend','user':'u','persona':'p','relation':'r','channel':'web',
                        'audience':'private','scene':None,'branch':'main','allow_initiative':False}))
                    result=subprocess.run([sys.executable,'-m','services.user_profile.register_projection',
                        'register',str(projection_manifest)],env=operator_env,capture_output=True,text=True,timeout=20)
                    self.assertEqual(result.returncode,0,result.stderr)
                    access_url=live_container['root']+'/v1/users/u/access'
                    projection_url=live_container['root']+'/v1/users/u/views'
                    auth={'Authorization':'Bearer copy-b'}
                    projection_auth={'Authorization':'Bearer copy-b-project'}
                    current=requests.get(access_url,headers=auth,timeout=10)
                    self.assertEqual(current.status_code,200,current.text)
                    created=requests.post(live_container['root']+'/v1/users/u/claims',headers=auth | {
                        'Idempotency-Key':'cli-projection-claim'},json={
                            'expected_profile_version':current.json()['profile_version'],
                            'input':{'fact':{'field':'human.name','value':'Лина','kind':'stated_fact'},
                                     'basis':{'type':'setting','form_id':'cli-projection'}}},timeout=10)
                    self.assertEqual(created.status_code,201,created.text)
                    claims_url=live_container['root']+'/v1/users/u/claims'
                    current=requests.get(access_url,headers=auth,timeout=10)
                    self.assertEqual(current.status_code,200,current.text)
                    timeline_input={'expected_profile_version':current.json()['profile_version'],
                        'input':{'fact':{'field':'human.profession','value':'архитектор','kind':'stated_fact'},
                                 'basis':{'type':'setting','form_id':'cli-timeline'}}}
                    timeline_headers=auth | {'Idempotency-Key':'cli-timeline-claim'}
                    with psycopg.connect(source_dsn) as db:
                        timeline_before=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
                    timeline_created=requests.post(claims_url,headers=timeline_headers,json=timeline_input,timeout=10)
                    self.assertEqual(timeline_created.status_code,201,timeline_created.text)
                    timeline_receipt=timeline_created.json()
                    with psycopg.connect(source_dsn) as db:
                        timeline_after=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
                    def verify_timeline():
                        for moment,expected in ((timeline_before,False),(timeline_after,True)):
                            response=requests.get(claims_url,headers=auth,params={'known_at':moment},timeout=10)
                            self.assertEqual(response.status_code,200,response.text)
                            matching=[item for item in response.json()['items']
                                      if item['claim_id']==timeline_receipt['claim_id']]
                            self.assertEqual(bool(matching),expected,response.text)
                            if expected:
                                self.assertEqual(matching[0]['revision'],timeline_receipt['revision'])
                                self.assertEqual(matching[0]['fact']['value'],'архитектор')
                        replay=requests.post(claims_url,headers=timeline_headers,json=timeline_input,timeout=10)
                        self.assertEqual(replay.status_code,201,replay.text)
                        self.assertEqual(replay.json(),timeline_receipt)
                    verify_timeline()
                    with psycopg.connect(source_dsn) as db:
                        view_time=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
                    projection={'read_id':'cli-before-restriction','scope':{'tenant':'studio','user':'u',
                        'persona':'p','relation':'r','channel':'web','audience':'private','scene':None,
                        'branch':'main'},'as_of':view_time,'known_at':view_time,'mode':'live'}
                    before=requests.post(projection_url,headers=projection_auth,json=projection,timeout=10)
                    self.assertEqual(before.status_code,200,before.text)
                    self.assertTrue(any(item['field']=='human.name' and item['value']=='Лина'
                                        for item in before.json()['features']))
                    stale_projection=projection | {'profile_snapshot':before.json()['profile_snapshot']}
                    current=requests.get(access_url,headers=auth,timeout=10)
                    self.assertEqual(current.status_code,200,current.text)
                    network_access={'expected_profile_version':current.json()['profile_version'],
                        'access':{'readers':{'mode':'product_policy'},'allow_group':False,
                                  'excluded_fields':['human.name']}}
                    restricted=requests.put(access_url,headers=auth | {'Idempotency-Key':'cli-restrict'},
                                            json=network_access,timeout=10)
                    self.assertEqual(restricted.status_code,200,restricted.text)
                    access_receipt=restricted.json()
                    stale=requests.post(projection_url,headers=projection_auth,json=stale_projection,timeout=10)
                    self.assertEqual((stale.status_code,stale.json()['code']),(409,'stale_context'))
                    # Drain the restriction through the running production
                    # notifier and the actual Memory HTTP endpoint before the
                    # reservation; never manufacture an acknowledgement.
                    with psycopg.connect(source_dsn) as db:
                        expected_events={str(row[0]) for row in db.execute("""SELECT event_id
                            FROM user_profile_outbox WHERE app_id='copy-b' AND delivered_at IS NULL""").fetchall()}
                    self.assertTrue(expected_events)
                    with psycopg.connect(memory_dsn) as db:
                        previous_events={str(row[0]) for row in db.execute("""SELECT event_id
                            FROM memory_profile_notice_events WHERE app_id='copy-b'""").fetchall()}
                    mounted_routes=Path(os.environ['PROFILE_MEMORY_ROUTES_FILE'])
                    original_routes=mounted_routes.read_text()
                    try:
                        routes=json.loads(original_routes)
                        routes['copy-b']={'studio':'reverse-token'}
                        mounted_routes.write_text(json.dumps(routes))
                        deadline=time.monotonic()+30
                        pending=1
                        while time.monotonic()<deadline:
                            with psycopg.connect(source_dsn) as db:
                                pending=db.execute("""SELECT count(*) FROM user_profile_outbox
                                    WHERE app_id='copy-b' AND delivered_at IS NULL""").fetchone()[0]
                            if not pending:
                                break
                            time.sleep(.1)
                        self.assertEqual(pending,0,'profile restriction notice was not delivered')
                        with psycopg.connect(memory_dsn) as db:
                            received={str(row[0]) for row in db.execute("""SELECT event_id
                                FROM memory_profile_notice_events WHERE app_id='copy-b'""").fetchall()}
                        self.assertEqual(received-previous_events,expected_events)
                    finally:
                        mounted_routes.write_text(original_routes)
                for old_owner, new_owner, epoch in (('source','target-one',2),
                                                     ('target-one','source',3)):
                    transition=uuid4()
                    def cli_step(operation, *options, expect_failure=False):
                        if compose_mode:
                            command=['docker','exec',live_container['id'],'python','-m',
                                'services.user_profile.transfer_operator',operation,
                                '/run/companion/profile-storage/bindings.json','copy-b',
                                old_owner,new_owner,str(epoch),str(transition),*options]
                        else:
                            command=[sys.executable,'-m','services.user_profile.transfer_operator',
                                operation,str(bindings_file),'copy-b',old_owner,new_owner,
                                str(epoch),str(transition),*options]
                        result=subprocess.run(command,env=operator_env,capture_output=True,text=True,timeout=45)
                        if expect_failure:
                            self.assertNotEqual(result.returncode,0)
                            self.assertNotIn('test-user',result.stdout+result.stderr)
                            return None
                        if result.returncode and operation=='copy':
                            from services.user_profile.transfer_copy import REGISTRY
                            with psycopg.connect(source_dsn) as left, psycopg.connect(target_dsn) as right:
                                for db in (left,right):
                                    db.execute("SET LOCAL TIME ZONE 'UTC'")
                                unequal=sorted(table for table in REGISTRY if
                                    _fingerprint(left,_query(table),('copy-b',)) !=
                                    _fingerprint(right,_query(table),('copy-b',)))
                            self.fail(f'operator copy failed; differing registry tables: {unequal}')
                        self.assertEqual(result.returncode,0,result.stderr)
                        self.assertNotIn('test-user',result.stdout+result.stderr)
                        return json.loads(result.stdout)
                    self.assertTrue(cli_step('reserve')['source_closed'])
                    verify_real_container(expect_closed=True)
                    if epoch == 3:
                        # Never overwrite the central registry from a stale or
                        # tampered remote owner, even during a reservation.
                        with psycopg.connect(target_dsn) as remote:
                            remote.execute("UPDATE credentials SET permissions=array_append(permissions,'test.tampered') WHERE app_id='copy-b'")
                        cli_step('copy','--replace-existing',expect_failure=True)
                        with psycopg.connect(source_dsn) as central:
                            self.assertIsNone(central.execute("SELECT 1 FROM credentials WHERE app_id='copy-b' AND 'test.tampered'=ANY(permissions)").fetchone())
                        with psycopg.connect(target_dsn) as remote:
                            remote.execute("UPDATE credentials SET permissions=array_remove(permissions,'test.tampered') WHERE app_id='copy-b'")
                    self.assertFalse(cli_step('copy','--replace-existing')['authorizes_cutover'])
                    self.assertEqual(cli_step('commit')['epoch'],epoch+1)
                    verify_real_container(expect_closed=True)
                    self.assertFalse(cli_step('recover')['replayed'])
                    verify_real_container(added_id)
                    if network_access is not None:
                        current=requests.get(access_url,headers=auth,timeout=10)
                        self.assertEqual(current.status_code,200,current.text)
                        self.assertIn('human.name',current.json()['access']['excluded_fields'])
                        repeated=requests.put(access_url,headers=auth | {'Idempotency-Key':'cli-restrict'},
                                              json=network_access,timeout=10)
                        self.assertEqual(repeated.status_code,200,repeated.text)
                        self.assertEqual(repeated.json(),access_receipt)
                        stale=requests.post(projection_url,headers=projection_auth,json=stale_projection,timeout=10)
                        self.assertEqual((stale.status_code,stale.json()['code']),(409,'stale_context'))
                        fresh=requests.post(projection_url,headers=projection_auth,
                            json=projection | {'read_id':f'cli-after-restriction-{epoch}'},timeout=10)
                        self.assertEqual(fresh.status_code,200,fresh.text)
                        self.assertFalse(any(item['field']=='human.name' for item in fresh.json()['features']))
                        verify_timeline()
                    selected_dsn=target_dsn if new_owner=='target-one' else source_dsn
                    with psycopg.connect(selected_dsn) as db:
                        self.assertEqual(db.execute("SELECT config_revision,config FROM applications WHERE app_id='copy-b'").fetchone(),
                                         (revision+1,updated_config))
                        self.assertEqual(db.execute("SELECT tenant_id FROM application_tenants WHERE app_id='copy-b' ORDER BY tenant_id").fetchall(),
                                         [('lab',),('studio',)])
                    if not compose_mode:
                        with patch.dict(os.environ,automatic_env):
                            response=automatic.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
                        self.assertEqual(response.status_code,200,response.text)
                        self.assertFalse(any(item['claim_id']==added_id for item in response.json()['items']))
            with psycopg.connect(target_dsn) as db:
                self.assertEqual(db.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-b'").fetchone(),(True,))
        with psycopg.connect(source_dsn) as authority:
            bootstrap(authority,'copy-a','target-one')
        with tempfile.TemporaryDirectory() as guarded_directory:
            guarded_file=Path(guarded_directory)/'routes.json'
            guarded_file.write_text(json.dumps({'copy-a':{'owner_id':'target-one','dsn':target_dsn}}))
            with patch.dict(os.environ, {'COMPANION_SERVICE':'user-profile','DATABASE_URL':source_dsn,
                    'PROFILE_DATABASE_ROUTES_FILE':str(guarded_file),'PROFILE_AUTHORITY_ENFORCED':'1',
                    'PROFILE_DEFAULT_OWNER_ID':'source'}):
                guarded=TestClient(create_app())
                allowed=guarded.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-a'})
                self.assertEqual(allowed.status_code,200,allowed.text)
                with psycopg.connect(source_dsn,autocommit=True) as stale:
                    stale_gate=stale.execute("SELECT closed FROM user_profile_transfer_gates WHERE app_id='copy-a'").fetchone()[0]
                    stale.execute("UPDATE user_profile_transfer_gates SET closed=false WHERE app_id='copy-a'")
                    try:
                        guarded_file.write_text(json.dumps({'copy-a':{'owner_id':'target-one','dsn':source_dsn}}))
                        self.assertEqual(guarded.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-a'}).status_code,503)
                        self.assertEqual(guarded.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'}).status_code,200)
                        bad_subject=Path(guarded_directory)/'wrong-storage-subject.json'
                        bad_subject.write_text(json.dumps({'app_id':'copy-a','tenant':'studio','principal':'backend','user':'wrong-store'}))
                        denied=subprocess.run([sys.executable,'-m','services.common.register_subject',str(bad_subject)],
                                              env=os.environ.copy(),capture_output=True,text=True,timeout=15)
                        self.assertNotEqual(denied.returncode,0)
                        self.assertIsNone(stale.execute("SELECT 1 FROM service_subject_grants WHERE app_id='copy-a' AND user_id='wrong-store'").fetchone())
                    finally:
                        stale.execute("UPDATE user_profile_transfer_gates SET closed=%s WHERE app_id='copy-a'",(stale_gate,))
                        guarded_file.write_text(json.dumps({'copy-a':{'owner_id':'target-one','dsn':target_dsn}}))
                # B was transferred back and is available from the default owner.
                restored_b=guarded.get('/v1/users/u/claims',headers={'Authorization':'Bearer copy-b'})
                self.assertEqual(restored_b.status_code,200,restored_b.text)
                gate_open=threading.Event()
                continue_request=threading.Event()
                import services.common.python_app as guarded_bootstrap
                actual_open=guarded_bootstrap.open_profile_connection
                def pause_gate(dsn, app):
                    connection=actual_open(dsn,app)
                    if app=='copy-a' and not gate_open.is_set():
                        gate_open.set()
                        if not continue_request.wait(10):
                            connection.close()
                            raise TimeoutError('test did not release request')
                    return connection
                def reserve_http_owner():
                    with psycopg.connect(source_dsn,autocommit=True) as authority:
                        return reserve(authority,'copy-a','target-one','source',0,uuid4())
                with ThreadPoolExecutor(max_workers=2) as pool, \
                     patch.object(guarded_bootstrap,'open_profile_connection',side_effect=pause_gate):
                    http=pool.submit(guarded.get,'/v1/users/u/claims',headers={'Authorization':'Bearer copy-a'})
                    self.assertTrue(gate_open.wait(5))
                    pending_http_reserve=pool.submit(reserve_http_owner)
                    try:
                        with self.assertRaises(TimeoutError):
                            pending_http_reserve.result(timeout=.5)
                    finally:
                        continue_request.set()
                    self.assertEqual(http.result(timeout=10).status_code,200)
                    self.assertFalse(pending_http_reserve.result(timeout=10)['authorizes_cutover'])
                self.assertEqual(guarded.get('/v1/users/u/claims',
                    headers={'Authorization':'Bearer copy-a'}).status_code,503)
                subject_manifest=Path(guarded_directory)/'subject.json'
                subject_manifest.write_text(json.dumps({'app_id':'copy-a','tenant':'studio',
                                                        'principal':'backend','user':'blocked-operator'}))
                operator=subprocess.run([sys.executable,'-m','services.common.register_subject',str(subject_manifest)],
                    env=os.environ.copy(),capture_output=True,text=True,timeout=15)
                self.assertNotEqual(operator.returncode,0)
                with psycopg.connect(target_dsn) as db:
                    self.assertIsNone(db.execute('''SELECT 1 FROM service_subject_grants
                        WHERE app_id='copy-a' AND user_id='blocked-operator' ''').fetchone())
        with psycopg.connect(source_dsn) as authority:
            bootstrap(authority,'clock-neighbour','source')
        entered=threading.Event()
        def reserve_after_lease():
            with psycopg.connect(source_dsn,autocommit=True) as authority:
                entered.set()
                return reserve(authority,'clock-neighbour','source','target-one',0,uuid4())
        with ThreadPoolExecutor(max_workers=1) as pool, \
             psycopg.connect(source_dsn,autocommit=True) as authority:
            with lease(authority,'clock-neighbour','source'):
                pending=pool.submit(reserve_after_lease)
                self.assertTrue(entered.wait(5))
                with self.assertRaises(TimeoutError):
                    pending.result(timeout=.5)
            reservation=pending.result(timeout=5)
            self.assertFalse(reservation['authorizes_cutover'])
            with self.assertRaisesRegex(ValueError,'authority unavailable'):
                with lease(authority,'clock-neighbour','source'):
                    pass
        from services.user_profile.ownership_authority import _commit_verified
        def decide(db):
            return _commit_verified(db,'clock-neighbour','source','target-one',0,reservation['transition_id'])
        with psycopg.connect(source_dsn,autocommit=True) as authority:
            with self.assertRaises(RuntimeError), authority.transaction():
                self.assertFalse(decide(authority)['replayed'])
                raise RuntimeError('simulated controller crash before commit')
            row=authority.execute('''SELECT owner_id,epoch,transition_id FROM user_profile_ownership_authority
                WHERE app_id='clock-neighbour' ''').fetchone()
            self.assertEqual((row[0],row[1],str(row[2])),('source',0,reservation['transition_id']))
            self.assertEqual(authority.execute('''SELECT count(*) FROM user_profile_ownership_decisions
                WHERE app_id='clock-neighbour' ''').fetchone()[0],0)
            with authority.transaction():
                self.assertFalse(decide(authority)['replayed'])
        # Simulate losing the acknowledgement after commit and reconnecting.
        with psycopg.connect(source_dsn,autocommit=True) as authority:
            with authority.transaction():
                self.assertTrue(decide(authority)['replayed'])
            self.assertEqual(authority.execute('''SELECT owner_id,epoch,transition_id FROM
                user_profile_ownership_authority WHERE app_id='clock-neighbour' ''').fetchone(),('target-one',1,None))
            with lease(authority,'clock-neighbour','target-one') as leased:
                self.assertEqual(leased['epoch'],1)

    def test_remote_bootstrap_is_retryable_and_does_not_adopt_existing_data(self):
        import json
        import psycopg
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from services.common.register import _authority_operation
        source=f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        target=f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_TARGET_PG_PORT']}/companion_user_profile"
        def manifest(app):
            return {'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                                  'permissions':['service.diagnostics'],'tenants':['studio']}}
        with tempfile.TemporaryDirectory() as directory:
            routes=Path(directory)/'routes.json'
            routes.write_text(json.dumps({'$owners':{'source':source,'target-one':target}}))
            env=os.environ.copy()
            env.update({'COMPANION_SERVICE':'user-profile','DATABASE_URL':source,
                        'PROFILE_AUTHORITY_ENFORCED':'1','PROFILE_DEFAULT_OWNER_ID':'target-one',
                        'PROFILE_DATABASE_ROUTES_FILE':str(routes)})
            data=manifest('remote-new')
            commit=psycopg.Connection.commit
            def lose_owner_result(connection):
                if connection.info.port == int(os.environ['TEST_TARGET_PG_PORT']):
                    commit(connection)
                    raise psycopg.OperationalError('simulated lost owner bootstrap result')
                return commit(connection)
            with patch.dict(os.environ,env), patch.object(psycopg.Connection,'commit',autospec=True,side_effect=lose_owner_result):
                with self.assertRaises(psycopg.OperationalError):
                    _authority_operation('register',data)
            with psycopg.connect(source) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM applications WHERE app_id='remote-new'").fetchone())
            with psycopg.connect(target) as db:
                self.assertIsNotNone(db.execute("SELECT 1 FROM user_profile_bootstrap_markers WHERE app_id='remote-new'").fetchone())
            different=manifest('remote-new')
            different['config']={'changed':True}
            with patch.dict(os.environ,env), self.assertRaises(ValueError):
                _authority_operation('register',different)
            path=Path(directory)/'manifest.json'
            path.write_text(json.dumps(data))
            command=[sys.executable,'-m','services.common.register','register',str(path)]
            result=subprocess.run(command,env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            with patch.dict(os.environ,env):
                client=TestClient(create_app())
                response=client.get('/_internal/auth-check',headers={'Authorization':'Bearer remote-new'})
                self.assertEqual(response.status_code,200,response.text)
            with psycopg.connect(source) as db:
                self.assertEqual(db.execute("SELECT owner_id,epoch FROM user_profile_ownership_authority WHERE app_id='remote-new'").fetchone(),('target-one',0))
            # Distinct concurrent attempts on a fresh app share one bootstrap.
            path.write_text(json.dumps(manifest('remote-concurrent')))
            with ThreadPoolExecutor(max_workers=2) as pool:
                results=list(pool.map(lambda _: subprocess.run(command,env=env,capture_output=True,text=True,timeout=20),range(2)))
            for result in results:
                self.assertEqual(result.returncode,0,result.stderr)
            # A pre-existing app without the marker cannot be silently adopted.
            with psycopg.connect(target) as db:
                register(db,manifest('remote-existing'))
            path.write_text(json.dumps(manifest('remote-existing')))
            result=subprocess.run(command,env=env,capture_output=True,text=True,timeout=20)
            self.assertNotEqual(result.returncode,0)
            self.assertNotIn('test-user',result.stderr+result.stdout)
            with psycopg.connect(source) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM applications WHERE app_id='remote-existing'").fetchone())
