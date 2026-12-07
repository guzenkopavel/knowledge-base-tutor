"""Causal version cache must never cross application/configuration scope."""
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.profile_mutation_client import MutationUnavailable
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileBaselineIsolationTest(unittest.TestCase):
    def test_outage_cache_is_scoped_and_cannot_backfill_old_revision(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps=('baseline-isolation-a','baseline-isolation-b')
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
                    'config':{'memory_mode':'standard','profile_integration':True,
                              'profile_extraction':{'enabled':True}},
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                                  'permissions':['session.open','event.write'],'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                    'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        sessions={}
        for app in apps:
            response=client.post('/v1/sessions',headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'},
                json={'client_session':'same','select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
            self.assertEqual(response.status_code,200,response.text)
            sessions[app]=response.json()
        def send(app, name, *, key=None):
            session=sessions[app]
            event={'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':name,'turn_id':name,
                'source_id':name,'source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                'at':'2026-01-01T00:00:00Z','modality':'text'},
                'data':{'kind':'message','stage':'final_input','text':name}}}
            response=client.post('/v1/sessions/'+session['session_id']+'/events',json=event,
                headers={'Authorization':'Bearer '+app,'Idempotency-Key':key or name})
            self.assertEqual(response.status_code,200,response.text)
            return response.json()['source']['id']
        with patch('services.memory.profile_source_baseline.version',side_effect=MutationUnavailable()):
            unpinned=send(apps[1],'unpinned')
        with patch('services.memory.profile_source_baseline.version',side_effect=lambda app,*args,**kwargs: 2 if app==apps[0] else 9):
            first_a=send(apps[0],'same')
            first_b=send(apps[1],'same')
            self.assertEqual(send(apps[1],'unpinned',key='retry-unpinned'),unpinned)
        with patch('services.memory.profile_source_baseline.version',side_effect=MutationUnavailable()):
            offline_a=send(apps[0],'offline')
            offline_b=send(apps[1],'offline')
        with psycopg.connect(dsn) as db:
            rows=dict(db.execute('SELECT source_id,owner_version FROM memory_source_profile_baselines').fetchall())
            self.assertNotIn(unpinned,rows)
            self.assertEqual([rows[x] for x in (first_a,offline_a,first_b,offline_b)],[2,2,9,9])
            db.execute('UPDATE applications SET config_revision=2 WHERE app_id=%s',(apps[0],))
        with patch('services.memory.profile_source_baseline.version',side_effect=MutationUnavailable()):
            after_config=send(apps[0],'after-config')
            b_again=send(apps[1],'still-offline')
        with psycopg.connect(dsn) as db:
            self.assertIsNone(db.execute('SELECT 1 FROM memory_source_profile_baselines WHERE source_id=%s',
                                         (after_config,)).fetchone())
            self.assertEqual(db.execute('SELECT owner_version FROM memory_source_profile_baselines WHERE source_id=%s',
                                        (b_again,)).fetchone(),(9,))
