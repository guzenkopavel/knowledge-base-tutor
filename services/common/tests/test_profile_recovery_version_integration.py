"""The profile owner certifies only complete invalidation-only version ranges."""
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import psycopg

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileRecoveryVersionTest(unittest.TestCase):
    def test_version_range_is_scoped_complete_and_rejects_user_changes(self):
        dsn=f"postgresql://companion_user_profile:test-user@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_user_profile"
        with psycopg.connect(dsn) as db:
            migrate(db,'user-profile')
            for app in ('rebase-a','rebase-b'):
                register(db,{'app_id':app,'config_revision':1,'config':{},'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                    'permissions':['profile.write','profile.delegate','profile.manage','profile.erase','memory.invalidate'],
                    'tenants':['studio']}})
                register_subject(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        def headers(app):
            return {'Authorization':'Bearer '+app,'X-Expected-App':app,'X-Expected-Tenant':'studio',
                    'X-Profile-Delegation':'durable-v1'}
        url='/v1/internal/users/u/recovery-version'
        admission='/v1/internal/users/u/source-admission-version'
        initial=client.get(url,params={'since':0},headers=headers('rebase-a'))
        self.assertEqual(initial.status_code,200,initial.text)
        self.assertEqual(initial.json()['profile_version'],0)
        notice={'event_id':'evt1','user':'u','source_id':'source1','source_revision':1,
                'source_epoch':1,'action':'forgotten'}
        h=headers('rebase-a') | {'Idempotency-Key':'notice1'}
        sent=client.post('/v1/internal/source-changes',headers=h,json=notice)
        self.assertEqual(sent.status_code,200,sent.text)
        certified=client.get(url,params={'since':0},headers=headers('rebase-a'))
        self.assertEqual(certified.status_code,200,certified.text)
        self.assertEqual(certified.json()['profile_version'],1)
        self.assertEqual(client.get(admission,params={'since':0},headers=headers('rebase-a')).status_code,200)
        wrong=headers('rebase-b') | {'X-Expected-App':'rebase-a'}
        self.assertEqual(client.get(url,params={'since':0},headers=wrong).status_code,403)
        self.assertEqual(client.get(admission,params={'since':0},headers=wrong).status_code,403)
        self.assertEqual(client.get(url,params={'since':1},headers=headers('rebase-b')).status_code,409)
        # An absent journal entry cannot prove that a profile edit did not occur.
        with psycopg.connect(dsn) as db:
            db.execute("DELETE FROM user_profile_outbox WHERE app_id='rebase-a' AND profile_version=1")
        self.assertEqual(client.get(url,params={'since':0},headers=headers('rebase-a')).status_code,409)
        self.assertEqual(client.get(admission,params={'since':0},headers=headers('rebase-a')).status_code,409)
        # Start from version 1, then perform an actual user access edit.
        access={'readers':{'mode':'product_policy'},'allow_group':False,'excluded_fields':[]}
        changed=client.put('/v1/users/u/access',headers=headers('rebase-a') | {'Idempotency-Key':'edit'},
                           json={'expected_profile_version':1,'access':access})
        self.assertEqual(changed.status_code,200,changed.text)
        self.assertEqual(client.get(url,params={'since':1},headers=headers('rebase-a')).status_code,409)
        self.assertEqual(client.get(admission,params={'since':1},headers=headers('rebase-a')).status_code,409)
        # The private membership check never exposes a value and is scoped to
        # the current owner revision. A deliberately staged claim makes the
        # erasure boundary observable without a separate Memory server.
        from psycopg.types.json import Jsonb
        with psycopg.connect(dsn) as db:
            db.execute("INSERT INTO user_profile_claims(claim_id,app_id,tenant_id,user_id,current_revision) VALUES ('proof-claim','rebase-a','studio','u',1)")
            db.execute('''INSERT INTO user_profile_claim_revisions
              (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
              VALUES ('proof-claim',1,2,'active',%s,%s,%s,'deny')''',
              (Jsonb({'field':'music.instrument','kind':'stated_fact','value':'альте'}),
               Jsonb({}),Jsonb({'type':'memory','proofs':['proof-a']})))
        presence='/v1/internal/users/u/extraction-proof-presence'
        before=client.get(presence,params={'proof':'proof-a'},headers=headers('rebase-a'))
        self.assertEqual(before.status_code,200,before.text)
        self.assertEqual((before.json()['present'],before.json()['profile_version']),(True,2))
        self.assertFalse(client.get(presence,params={'proof':'proof-a'},headers=headers('rebase-b')).json()['present'])
        self.assertEqual(client.get(presence,params={'proof':'proof-a'},headers=wrong).status_code,403)
        erased=client.post('/v1/users/u/erasure',headers=headers('rebase-a') | {'Idempotency-Key':'erase'},
                           json={'expected_profile_version':2})
        self.assertEqual(erased.status_code,200,erased.text)
        after=client.get(presence,params={'proof':'proof-a'},headers=headers('rebase-a'))
        self.assertEqual(after.status_code,200,after.text)
        self.assertEqual((after.json()['present'],after.json()['profile_version']),(False,3))
        self.assertEqual(client.get(url,params={'since':2},headers=headers('rebase-a')).status_code,409)
        self.assertEqual(client.get(admission,params={'since':2},headers=headers('rebase-a')).status_code,409)


if __name__=='__main__':
    unittest.main()
