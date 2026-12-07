"""Upgrade an existing Memory installation without changing session receipts."""
import hashlib
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import ROOT, migrate
from services.common.register import register
from services.memory.register_contact import register_contact
from services.memory.sessions import open_session


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class TenantSessionUpgradeTest(unittest.TestCase):
    def test_existing_session_survives_and_new_tenant_can_reuse_local_id(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'services/common').mkdir(parents=True)
            shutil.copy(ROOT/'services/common/registry.sql',root/'services/common/registry.sql')
            target = root/'services/memory/migrations'
            target.mkdir(parents=True)
            for migration in (ROOT/'services/memory/migrations').glob('*.sql'):
                if migration.name < '0066_':
                    shutil.copy(migration,target/migration.name)
            with psycopg.connect(dsn) as db:
                migrate(db,'memory',root)
                for tenant in ('first','second'):
                    token='upgrade-'+tenant
                    register(db,{'app_id':'upgrade-test','config_revision':1,'config':{'memory_mode':'standard'},
                        'tenants':['first','second'],'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                        'principal':'backend','permissions':['session.open','event.write'], 'tenants':[tenant]}})
                    register_contact(db,{'app_id':'upgrade-test','tenant':tenant,'principal':'backend','user':'u',
                        'persona':'p','relation':'r','channel':'web','audience':'private'})
            registry=PostgresCredentialRegistry(lambda:psycopg.connect(dsn))
            first=registry.authenticate('Bearer upgrade-first')
            request={'client_session':'same','select':{'user':'u','persona':'p','channel':'web','audience':'private'}}
            with psycopg.connect(dsn) as db:
                before=open_session(db,first,request,'same-key')
            with psycopg.connect(dsn) as db:
                migrate(db,'memory')
            with psycopg.connect(dsn) as db:
                repeated=open_session(db,first,request,'same-key')
                second=open_session(db,registry.authenticate('Bearer upgrade-second'),request,'same-key')
            self.assertEqual(repeated,before)
            self.assertEqual(second['scope']['tenant'],'second')
            self.assertNotEqual(second['session_id'],before['session_id'])
            def concurrent(tenant):
                identity=registry.authenticate('Bearer upgrade-'+tenant)
                with psycopg.connect(dsn) as db:
                    return open_session(db,identity,request | {'client_session':'race'},'race-key')
            with ThreadPoolExecutor(max_workers=4) as pool:
                results=list(pool.map(concurrent,('first','second','first','second')))
            self.assertEqual(results[0]['session_id'],results[2]['session_id'])
            self.assertEqual(results[1]['session_id'],results[3]['session_id'])
            self.assertNotEqual(results[0]['session_id'],results[1]['session_id'])


if __name__ == '__main__':
    unittest.main()
