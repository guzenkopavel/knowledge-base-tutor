"""Authority, live owner and stale destination are separate PostgreSQL stores."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import psycopg

from services.common.migrate import migrate
from services.common.register import register
from services.common.register_subject import register_subject
from services.user_profile.ownership_authority import bind_storage, bootstrap
from services.user_profile.request_gate import close_for_transfer
from services.user_profile.transfer_controller import (commit_closed_copy, copy_reserved_source,
                                                       open_committed_target, reserve_and_close_source)
from services.user_profile.transfer_copy import _storage_identity


@unittest.skipUnless(os.environ.get('TEST_AUTHORITY_PG_PORT'), 'requires three PostgreSQL stores')
class ThreeStoreTransferTest(unittest.TestCase):
    def test_sync_uses_central_registry_and_rolls_back_digest_collision(self):
        def dsn(key):
            return f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ[key]}/companion_user_profile"
        central, source, target = map(dsn, ('TEST_AUTHORITY_PG_PORT','TEST_PG_PORT','TEST_TARGET_PG_PORT'))
        app='three-store'
        old=hashlib.sha256(b'three-store-old').hexdigest()
        new=hashlib.sha256(b'three-store-new').hexdigest()
        def manifest(app_id,digest):
            return {'app_id':app_id,'config_revision':1,'config':{},'tenants':['studio'],
                    'credential':{'sha256':digest,'principal':'backend','permissions':['profile.manage'],'tenants':['studio']}}
        for url in (central,source,target):
            with psycopg.connect(url) as db:
                migrate(db,'user-profile')
                register(db,manifest(app,old))
        with psycopg.connect(target) as db:
            register(db,manifest('neighbour',new))
        with psycopg.connect(source) as db:
            register_subject(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
        with psycopg.connect(source) as db:
            source_id=_storage_identity(db)
        with psycopg.connect(target) as db:
            target_id=_storage_identity(db)
        with psycopg.connect(central) as db:
            bind_storage(db,'left',source_id)
            bind_storage(db,'right',target_id)
            bootstrap(db,app,'left')
        # Update the live owner and authority through the actual operator path.
        with tempfile.TemporaryDirectory() as directory:
            routes=Path(directory)/'routes.json'
            routes.write_text(json.dumps({'$owners':{'left':source,'right':target}}))
            settings=Path(directory)/'manifest.json'
            settings.write_text(json.dumps(manifest(app,new) | {
                'config_revision':2,'config':{'revision':'updated'},'tenants':['studio','lab']}))
            env=os.environ | {'DATABASE_URL':central,'COMPANION_SERVICE':'user-profile',
                'PROFILE_DATABASE_ROUTES_FILE':str(routes),'PROFILE_AUTHORITY_ENFORCED':'1',
                'PROFILE_DEFAULT_OWNER_ID':'left'}
            result=subprocess.run([sys.executable,'-m','services.common.register','register',str(settings)],
                                  env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn('test-user',result.stdout+result.stderr)
            old_digest=Path(directory)/'old-digest.txt'
            old_digest.write_text(old)
            result=subprocess.run([sys.executable,'-m','services.common.register','revoke',str(old_digest)],
                                  env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertNotIn('test-user',result.stdout+result.stderr)
            with psycopg.connect(central) as db:
                revoked_time=db.execute('SELECT revoked_at FROM credentials WHERE credential_digest=%s',
                                        (bytes.fromhex(old),)).fetchone()[0]
            # A previous interrupted or older revocation may have recorded a
            # different timestamp on the owner; retry must align it to authority.
            with psycopg.connect(source) as db:
                db.execute("UPDATE credentials SET revoked_at=revoked_at - interval '1 minute' "
                           "WHERE credential_digest=%s", (bytes.fromhex(old),))
            result=subprocess.run([sys.executable,'-m','services.common.register','revoke',str(old_digest)],
                                  env=env,capture_output=True,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            for url in (central,source):
                with psycopg.connect(url) as db:
                    self.assertEqual(db.execute('SELECT revoked_at FROM credentials WHERE credential_digest=%s',
                                                (bytes.fromhex(old),)).fetchone(),(revoked_time,))
        with psycopg.connect(target,autocommit=True) as db:
            self.assertTrue(close_for_transfer(db,app))
        transition=uuid4()
        reserve_and_close_source(central,source,app,'left','right',0,transition)
        def transfer():
            return copy_reserved_source(central,source,target,app,'left','right',0,transition,replace_existing=True)
        # A stale source must not overwrite even the closed destination.
        with psycopg.connect(source) as db:
            db.execute("UPDATE credentials SET permissions=array_append(permissions,'tampered') WHERE app_id=%s",(app,))
        with self.assertRaisesRegex(ValueError,'source registry differs from authority'):
            transfer()
        with psycopg.connect(source) as db:
            db.execute("UPDATE credentials SET permissions=array_remove(permissions,'tampered') WHERE app_id=%s",(app,))
        for revision, config in ((3, '{}'), (2, '{"unexpected":true}')):
            with psycopg.connect(target) as db:
                db.execute('UPDATE applications SET config_revision=%s,config=%s::jsonb WHERE app_id=%s',
                           (revision,config,app))
            with self.assertRaisesRegex(ValueError,'destination registry conflicts'):
                transfer()
        with psycopg.connect(target) as db:
            db.execute("UPDATE applications SET config_revision=1,config='{}'::jsonb WHERE app_id=%s",(app,))
            db.execute("INSERT INTO application_tenants(app_id,tenant_id) VALUES (%s,'unexpected')",(app,))
        with self.assertRaisesRegex(ValueError,'destination registry conflicts'):
            transfer()
        with psycopg.connect(target) as db:
            db.execute("DELETE FROM application_tenants WHERE app_id=%s AND tenant_id='unexpected'",(app,))
        # A digest owned by another destination application must fail atomically.
        with self.assertRaises(psycopg.errors.UniqueViolation):
            transfer()
        with psycopg.connect(target) as db:
            rows=db.execute('SELECT app_id FROM credentials WHERE credential_digest=%s',(bytes.fromhex(new),)).fetchall()
            self.assertEqual(rows,[('neighbour',)])
            self.assertIsNotNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',(bytes.fromhex(old),)).fetchone())
            self.assertEqual(db.execute('SELECT config_revision FROM applications WHERE app_id=%s',(app,)).fetchone(),(1,))
            self.assertIsNone(db.execute("SELECT 1 FROM application_tenants WHERE app_id=%s AND tenant_id='lab'",(app,)).fetchone())
            self.assertEqual(db.execute('SELECT closed FROM user_profile_transfer_gates WHERE app_id=%s',(app,)).fetchone(),(True,))
            db.execute('DELETE FROM credential_tenants WHERE app_id=%s',('neighbour',))
            db.execute('DELETE FROM credentials WHERE app_id=%s',('neighbour',))
        self.assertFalse(transfer()['authorizes_cutover'])
        with psycopg.connect(target) as db:
            self.assertEqual(db.execute('SELECT app_id FROM credentials WHERE credential_digest=%s',(bytes.fromhex(new),)).fetchone(),(app,))
            self.assertTrue(db.execute('SELECT revoked_at IS NOT NULL FROM credentials WHERE credential_digest=%s',
                                       (bytes.fromhex(old),)).fetchone()[0])
            self.assertEqual(db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',(app,)).fetchone(),
                             (2,{'revision':'updated'}))
            self.assertEqual(db.execute('SELECT tenant_id FROM application_tenants WHERE app_id=%s ORDER BY tenant_id',(app,)).fetchall(),
                             [('lab',),('studio',)])
            self.assertEqual(db.execute('SELECT closed FROM user_profile_transfer_gates WHERE app_id=%s',(app,)).fetchone(),(True,))
        with psycopg.connect(central) as db:
            self.assertEqual(db.execute('SELECT owner_id,epoch FROM user_profile_ownership_authority WHERE app_id=%s',(app,)).fetchone(),('left',0))
        decision=commit_closed_copy(central,source,target,app,'left','right',0,transition)
        self.assertEqual(decision['epoch'],1)
        open_committed_target(central,target,app,'right',0,transition)
        from fastapi.testclient import TestClient
        from services.common.python_app import create_app
        with tempfile.TemporaryDirectory() as directory:
            routes=Path(directory)/'routes.json'
            routes.write_text(json.dumps({'$owners':{'left':source,'right':target}}))
            env=os.environ | {'DATABASE_URL':central,'COMPANION_SERVICE':'user-profile',
                'PROFILE_DATABASE_ROUTES_FILE':str(routes),'PROFILE_AUTHORITY_ENFORCED':'1',
                'PROFILE_DEFAULT_OWNER_ID':'left'}
            with patch.dict(os.environ,env,clear=True):
                client=TestClient(create_app())
                response=client.get('/v1/users/u/claims',headers={'Authorization':'Bearer three-store-new'})
                self.assertEqual(response.status_code,200,response.text)
                revoked=client.get('/v1/users/u/claims',headers={'Authorization':'Bearer three-store-old'})
                self.assertEqual(revoked.status_code,401,revoked.text)
