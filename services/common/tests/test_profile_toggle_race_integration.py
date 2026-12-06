"""Exercise config toggles against an in-flight worker on separate DB connections."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import os
from threading import Event
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.tests.engine_fixtures import pin_published
from services.memory.engine_queue import register_outbox
from services.memory.engine_windows import capture_window
from services.memory.engine_window_worker import enqueue_window
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'),'requires disposable PostgreSQL')
class ProfileToggleRaceTest(unittest.TestCase):
    def test_toggle_and_revocation_during_inflight_extraction(self):
        import psycopg
        import services.memory.profile_extraction_worker as worker
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        for mode in ('toggle','revoke','partial','disabled'):
            revoked=mode in ('revoke','partial')
            app='toggle-race-'+mode
            with psycopg.connect(dsn) as db:
                register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
                    'config':{'memory_mode':'standard','profile_integration':True,
                              'profile_evidence':{'enabled':True},'profile_extraction':{'enabled':True},
                              'consolidation':{'enabled':True}},
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                                  'permissions':['session.open','event.write','owner.manage'], 'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                    'persona':'p','relation':'r','channel':'web','audience':'private',
                    'speakers':[{'role':'user','id':'u'}]})
            headers={'Authorization':'Bearer '+app}
            opened=client.post('/v1/sessions',headers=headers | {'Idempotency-Key':'open'},json={
                'client_session':'same','select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
            self.assertEqual(opened.status_code,200,opened.text)
            session=opened.json()
            with patch('services.memory.profile_source_baseline.version',return_value=0):
                event=client.post('/v1/sessions/'+session['session_id']+'/events',headers=headers | {'Idempotency-Key':'event'},json={
                'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e','turn_id':'t',
                    'source_id':'s','source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                    'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}})
            self.assertEqual(event.status_code,200,event.text)
            receipt=event.json()
            version=receipt['stamp']['version']
            if mode=='partial':
                with patch('services.memory.profile_source_baseline.version',return_value=0):
                    other_event=client.post('/v1/sessions/'+session['session_id']+'/events',
                    headers=headers | {'Idempotency-Key':'event-survivor'},json={
                    'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                    'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e2','turn_id':'t2',
                        'source_id':'s2','source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                        'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                        'data':{'kind':'message','stage':'final_input','text':'Я люблю длинные прогулки'}}})
                self.assertEqual(other_event.status_code,200,other_event.text)
                version=other_event.json()['stamp']['version']
            with psycopg.connect(dsn,autocommit=True) as db:
                while register_outbox(db): pass
                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s",(app,))
                pin_published(db)
                bank=db.execute('SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s',(app,)).fetchone()[0]
                with db.transaction():
                    window=capture_window(db,(app,'studio','u','p'),bank)
                    enqueue_window(db,window)
                    db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(window,))
            started,release=Event(),Event()
            def blocked(*args):
                started.set()
                if not release.wait(20): raise TimeoutError('test timed out')
                return {}
            def run_worker():
                with psycopg.connect(dsn,autocommit=True) as db:
                    return worker.run_once(db,object())
            with patch.object(worker,'dictionary',return_value=(1,[])), \
                 patch.object(worker,'version',return_value=0), \
                 patch.object(worker,'recovery_version',return_value=0), \
                 patch.object(worker,'_proposals',side_effect=blocked), ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(run_worker)
                try:
                    self.assertTrue(started.wait(20))
                    with psycopg.connect(dsn,autocommit=True) as operator:
                        with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                            operator.execute('''UPDATE applications SET config_revision=2,
                              config=jsonb_set(config,'{max_jobs}','2'::jsonb) WHERE app_id=%s''',(app,))
                        changes=((2,'false'),) if mode=='disabled' else ((2,'false'),(3,'true'))
                        for revision,enabled in changes:
                            operator.execute('''UPDATE applications SET config_revision=%s,
                              config=jsonb_set(config,'{profile_extraction,enabled}',%s::jsonb) WHERE app_id=%s''',
                              (revision,enabled,app))
                            if enabled == 'false':
                                # Disabling extraction must not allow the
                                # pinned in-flight job to change engines.
                                with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                                    operator.execute('''UPDATE applications SET config_revision=%s,
                                      config=jsonb_set(config,'{profile_extraction,extractor}',
                                                       '"memobase"'::jsonb) WHERE app_id=%s''',
                                      (revision+1,app))
                    if revoked:
                        response=client.post('/v1/sessions/'+session['session_id']+'/commands',
                            headers=headers | {'Idempotency-Key':'forget'},json={'op':'forget','area':'relation',
                            'if_version':version,'target':{'source':receipt['source']}})
                        self.assertEqual(response.status_code,200,response.text)
                finally:
                    release.set()
                self.assertTrue(future.result(timeout=20))
            with psycopg.connect(dsn,autocommit=True) as db:
                state=db.execute('SELECT status,config_revision FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                 (window,)).fetchone()
                self.assertEqual(state,('retired' if revoked else 'extracting',1))
                self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE window_id=%s',
                                            (window,)).fetchone()[0],0)
                if revoked:
                    def switch():
                        db.execute('''UPDATE applications SET config_revision=4,
                          config=jsonb_set(config,'{profile_extraction,extractor}','"memobase"'::jsonb)
                          WHERE app_id=%s''',(app,))
                    with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                        switch()
                    # Run the actual cleanup and recovery transitions against
                    # a controlled engine, keeping other test windows idle.
                    from services.memory.engine_window_worker import run_window_once, recover_window
                    db.execute('''UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day'
                      WHERE window_id<>%s''',(window,))
                    db.execute('''UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()
                      WHERE window_id=%s''',(window,))
                    class Engine:
                        def __init__(self): self.retired=[]; self.deleted=[]
                        def retire_snapshot(self, bank): self.retired.append(bank); return True
                        def delete_bank(self, bank): self.deleted.append(bank)
                    engine=Engine()
                    self.assertTrue(run_window_once(db,engine))
                    self.assertEqual(len(engine.retired),1)
                    self.assertEqual(engine.deleted,engine.retired)
                    self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                                (window,)).fetchone()[0],'cleaned')
                    self.assertIsNone(db.execute('''SELECT completed_at FROM memory_engine_window_recovery
                      WHERE window_id=%s''',(window,)).fetchone()[0])
                    with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                        switch()
                    self.assertTrue(recover_window(db))
                    self.assertIsNotNone(db.execute('''SELECT completed_at FROM memory_engine_window_recovery
                      WHERE window_id=%s''',(window,)).fetchone()[0])
                    windows=db.execute('''SELECT window_id FROM memory_engine_windows
                      WHERE app_id=%s ORDER BY created_at''',(app,)).fetchall()
                    self.assertEqual(len(windows),2 if mode=='partial' else 1)
                    self.assertEqual(db.execute('''SELECT status FROM memory_profile_extraction_jobs
                      WHERE window_id=%s''',(window,)).fetchone()[0],'retired')
                    self.assertEqual(db.execute('''SELECT count(*) FROM memory_profile_extraction_items
                      WHERE window_id=%s''',(window,)).fetchone()[0],0)
                    if mode=='partial':
                        recovered=next(row[0] for row in windows if row[0]!=window)
                        self.assertEqual(db.execute('''SELECT j.source_id FROM memory_engine_window_members m
                          JOIN memory_engine_jobs j USING(job_id) WHERE m.window_id=%s''',
                          (recovered,)).fetchall(),[(other_event.json()['source']['id'],)])
                        self.assertEqual(db.execute('''SELECT owner_version,dictionary_revision FROM
                          memory_profile_recovery_baselines WHERE window_id=%s''',(recovered,)).fetchone(),(0,1))
                        with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                            switch()
                        # The previous stage is a fixture; exercise actual
                        # recovery scheduling and extraction of the survivor.
                        db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(recovered,))
                        def inspect_survivor(_engine,snapshot,_fields):
                            self.assertEqual([source['text'] for source in snapshot['sources']],
                                             ['Я люблю длинные прогулки'])
                            return {}
                        with patch.object(worker,'dictionary',return_value=(1,[])), \
                             patch.object(worker,'recovery_version',return_value=0), \
                             patch.object(worker,'_proposals',side_effect=inspect_survivor) as proposals:
                            self.assertTrue(worker.run_once(db,object()))
                            self.assertEqual(proposals.call_count,1)
                        self.assertEqual(db.execute('''SELECT status,owner_version FROM memory_profile_extraction_jobs
                          WHERE window_id=%s''',(recovered,)).fetchone(),('done',0))
                    db.execute('''INSERT INTO memory_profile_recovery_exclusions(window_id) VALUES (%s)
                      ON CONFLICT DO NOTHING''',(window,))
                    with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                        switch()
                    db.execute('DELETE FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,))
                    switch()
                    self.assertEqual(db.execute('''SELECT config->'profile_extraction'->>'extractor'
                      FROM applications WHERE app_id=%s''',(app,)).fetchone()[0],'memobase')
                if not revoked:
                    db.execute('UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp() WHERE window_id=%s',(window,))
                    if mode=='disabled':
                        self.assertIsNone(worker._claim(db))
                        db.execute('''UPDATE applications SET config_revision=3,
                          config=jsonb_set(config,'{profile_extraction,enabled}','true'::jsonb) WHERE app_id=%s''',(app,))
                    with patch.object(worker,'dictionary',return_value=(1,[])), \
                         patch.object(worker,'recovery_version',return_value=0), \
                         patch.object(worker,'source_admission_version',return_value=0), \
                         patch.object(worker,'_proposals',return_value={}):
                        self.assertTrue(worker.run_once(db,object()))
                    self.assertEqual(db.execute('SELECT status,config_revision FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                (window,)).fetchone(),('done',3))
                    db.execute('''UPDATE applications SET config_revision=4,
                      config=jsonb_set(config,'{profile_extraction,extractor}','"memobase"'::jsonb)
                      WHERE app_id=%s''',(app,))
                    self.assertEqual(db.execute('''SELECT config->'profile_extraction'->>'extractor'
                      FROM applications WHERE app_id=%s''',(app,)).fetchone()[0],'memobase')


if __name__=='__main__': unittest.main()
