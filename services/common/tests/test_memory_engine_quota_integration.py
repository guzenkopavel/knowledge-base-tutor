from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.tests.engine_fixtures import pin_published, pin_retain
from services.memory.engine_queue import register_outbox
from services.memory.engine_worker import _claim
from services.memory.engine_windows import capture_window, window_current
from services.memory.engine_window_worker import enqueue_window, run_window_once, schedule_window, recover_window, _finish_cleanup, _claim as claim_window
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class EngineQuotaTest(unittest.TestCase):
    def test_quota_defer_allows_other_app_and_revoked_window_cleanup(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps=('window-fair-a','window-fair-b')
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard','max_jobs':1},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','event.write'], 'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                    'relation':'pair','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        for app in apps:
            headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'}
            response=client.post('/v1/sessions',headers=headers,json={'client_session':'same',
                'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
            self.assertEqual(response.status_code,200,response.text)
            session=response.json()
            event={'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e','turn_id':'t',
                'source_id':'s','source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                'data':{'kind':'message','stage':'final_input','text':'private'}}}
            response=client.post('/v1/sessions/'+session['session_id']+'/events',json=event,
                                 headers=headers | {'Idempotency-Key':'event'})
            self.assertEqual(response.status_code,200,response.text)
        class Engine:
            submitted=[]
            summaries=[]
            cleaned=[]
            def submit_consolidation(self,bank):
                self.submitted.append(bank)
                return 'op'
            def submit_summary(self,bank,items):
                self.summaries.append((bank,items))
                # Revoke on another connection after the worker collected the
                # inputs, while the external generation is being submitted.
                with psycopg.connect(dsn) as concurrent:
                    concurrent.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp()
                      WHERE service_id=(SELECT j.source_id FROM memory_engine_window_members m
                        JOIN memory_engine_jobs j ON j.job_id=m.job_id WHERE m.window_id=%s LIMIT 1)''',
                      (windows[apps[1]],))
                return 'summary-op'
            def operation(self,bank,operation):
                return 'completed'
            def summary_operations(self,bank):
                return [('summary-op','completed')]
            def summary(self,bank):
                return 'summary'
            def delete_bank(self,bank):
                self.cleaned.append(bank)

            def retire_snapshot(self,bank):
                return True
        engine=Engine()
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            # A failing embeddings provider must be observable per app without
            # exposing source text or another application's task counts.
            for app, attempts in ((apps[0], 3), (apps[1], 0)):
                db.execute('''INSERT INTO memory_embedding_tasks(job_id,model_revision,dimensions,attempts)
                  SELECT job_id,'observe-model',3,%s FROM memory_engine_jobs WHERE app_id=%s''', (attempts, app))
            from services.memory.operations_status import observe
            first, second = (observe(db, app) for app in apps)
            self.assertEqual(first['embedding_work'], {'ready_attempted': 1, 'active_leases': 0, 'max_attempts': 3})
            self.assertEqual(second['embedding_work'], {'ready_attempted': 0, 'active_leases': 0, 'max_attempts': 0})
            self.assertTrue(any(row['kind'] == 'embedding' and row['status'] == 'ready' and row['count'] == 1
                                and row['oldest_age_seconds'] >= 0 for row in first['queues']))
            self.assertNotIn('private', str(first))
            db.execute('''UPDATE memory_embedding_tasks SET lease_id=%s,lease_until=clock_timestamp()+interval '1 minute'
              WHERE job_id IN (SELECT job_id FROM memory_engine_jobs WHERE app_id=%s)''', (uuid4(), apps[0]))
            self.assertEqual(observe(db, apps[0])['embedding_work']['active_leases'], 1)
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day'")
            windows={}
            for app in apps:
                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s",(app,))
                pin_published(db)
                bank=db.execute('SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s',(app,)).fetchone()[0]
                with db.transaction():
                    window=capture_window(db,(app,'studio','u','p'),bank)
                    self.assertTrue(enqueue_window(db,window))
                windows[app]=window
                db.execute("UPDATE memory_engine_window_runs SET status='retained',next_attempt=clock_timestamp() WHERE window_id=%s",(window,))
            db.execute("UPDATE applications SET config=jsonb_set(config,'{max_jobs}','0') WHERE app_id=%s",(apps[0],))
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s",(windows[apps[0]],))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(engine.submitted,[])
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(len(engine.submitted),1)
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(windows[apps[1]],)).fetchone()[0], 'consolidation_polling')
            for app in apps:
                db.execute("UPDATE memory_engine_window_runs SET status='consolidated',lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s",(windows[app],))
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s",(windows[apps[0]],))
            self.assertTrue(run_window_once(db,engine))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(len(engine.summaries),1)
            self.assertEqual([item['content'] for item in engine.summaries[0][1]],['private'])
            self.assertEqual(engine.summaries[0][1][0]['speaker'],'u')
            self.assertEqual(engine.summaries[0][1][0]['role'],'user')
            self.assertTrue(engine.summaries[0][1][0]['at'])
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(windows[apps[1]],)).fetchone()[0], 'summary_polling')
            # A quota of zero must never prevent cleanup of revoked data.
            db.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=(
                SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
                WHERE m.window_id=%s LIMIT 1)''',(windows[apps[0]],))
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s",(windows[apps[0]],))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(len(engine.cleaned),1)
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(windows[apps[0]],)).fetchone()[0], 'cleaned')
            from services.memory.operations_status import observe
            observed=observe(db,apps[0])
            self.assertEqual(observed['cleanup']['pending'],0)
            self.assertEqual(observed['cleanup']['completed_samples'],1)
            self.assertGreaterEqual(observed['cleanup']['max_last_duration_seconds'],0)
            self.assertIsNone(observed['cleanup']['oldest_pending_seconds'])
            self.assertEqual(observe(db,apps[1])['cleanup']['completed_samples'],0)
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(windows[apps[1]],))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (windows[apps[1]],)).fetchone()[0], 'cleanup')
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (windows[apps[1]],)).fetchone()[0], 'cleaned')
            self.assertIn(engine.summaries[0][0],engine.cleaned)
            db.execute("UPDATE memory_engine_window_runs SET status='ready' WHERE window_id=%s",(windows[apps[0]],))
            self.assertEqual(observe(db,apps[0])['cleanup']['completed_samples'],1)
            db.execute("UPDATE memory_engine_window_runs SET status='cleanup' WHERE window_id=%s",(windows[apps[0]],))
            self.assertEqual(observe(db,apps[0])['cleanup']['completed_samples'],0)
            db.execute("UPDATE memory_engine_window_runs SET status='retiring' WHERE window_id=%s",(windows[apps[0]],))
            db.execute("UPDATE memory_engine_window_runs SET status='ready' WHERE window_id=%s",(windows[apps[0]],))
            self.assertEqual(observe(db,apps[0])['cleanup']['completed_samples'],1)
            # A retry does not reset the cleanup clock, and a pre-migration
            # in-flight cleanup must remain explicitly unknown.
            db.execute("UPDATE memory_engine_window_runs SET status='cleanup' WHERE window_id=%s",(windows[apps[1]],))
            started=db.execute('SELECT cleanup_started_at FROM memory_engine_window_runs WHERE window_id=%s',(windows[apps[1]],)).fetchone()[0]
            db.execute("UPDATE memory_engine_window_runs SET status='retiring' WHERE window_id=%s",(windows[apps[1]],))
            self.assertEqual(db.execute('SELECT cleanup_started_at FROM memory_engine_window_runs WHERE window_id=%s',(windows[apps[1]],)).fetchone()[0],started)
            self.assertEqual(observe(db,apps[1])['cleanup']['pending'],1)
            db.execute('UPDATE memory_engine_window_runs SET cleanup_started_at=NULL WHERE window_id=%s',(windows[apps[1]],))
            unknown=observe(db,apps[1])['cleanup']
            self.assertEqual((unknown['pending'],unknown['pending_unknown_start']),(1,1))
            self.assertIsNone(unknown['oldest_pending_seconds'])
            with self.assertRaises(ValueError):
                observe(db,'no-such-application')

    def test_window_scans_past_retired_sources_before_applying_limit(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app='window-scan-retired'
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard',
                'consolidation':{'enabled':True,'threshold':2,'window_size':2,'interval_seconds':60}},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                'principal':'backend','permissions':['session.open','event.write'],'tenants':['studio']}})
            register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                'relation':'pair','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'}
        response=client.post('/v1/sessions',headers=headers,json={'client_session':'chat',
            'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
        self.assertEqual(response.status_code,200,response.text)
        session=response.json()
        sources=[]
        for n in range(34):
            name=f'event-{n}'
            event={'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':name,'turn_id':name,
                'source_id':name,'source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                'data':{'kind':'message','stage':'final_input','text':name}}}
            response=client.post('/v1/sessions/'+session['session_id']+'/events',json=event,
                headers=headers | {'Idempotency-Key':name})
            self.assertEqual(response.status_code,200,response.text)
            sources.append(response.json()['source']['id'])
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s",(app,))
            pin_published(db)
            db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=ANY(%s)',
                (sources[:32],))
            bank=db.execute('SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s LIMIT 1',(app,)).fetchone()[0]
            with db.transaction():
                window=capture_window(db,(app,'studio','u','p'),bank,limit=2,minimum=2)
                self.assertIsNotNone(window)
                actual=db.execute('''SELECT j.source_id FROM memory_engine_window_members m
                  JOIN memory_engine_jobs j ON j.job_id=m.job_id WHERE m.window_id=%s''',(window,)).fetchall()
                self.assertEqual({str(row[0]) for row in actual},set(sources[32:]))
                self.assertTrue(window_current(db,window))
                self.assertTrue(enqueue_window(db,window))
            # A recovered manifest may be identical to the original. With no
            # prior extraction or inherited fence it must remain extractable.
            from services.memory.engine_window_worker import _queue_recovery
            db.execute("UPDATE memory_engine_window_recovery SET next_attempt=clock_timestamp()+interval '1 day'")
            db.execute("UPDATE memory_engine_window_runs SET status='skipped' WHERE window_id=%s",(window,))
            db.execute('INSERT INTO memory_profile_recovery_exclusions(window_id) VALUES (%s)',(window,))
            _queue_recovery(db,window)
            self.assertTrue(recover_window(db))
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,)).fetchone())
            db.execute('DELETE FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,))
            db.execute("UPDATE memory_engine_window_runs SET status='skipped' WHERE window_id=%s",(window,))
            _queue_recovery(db,window)
            self.assertTrue(recover_window(db))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone(),('ready',))
            self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,)).fetchone())
            from services.memory.profile_extraction_worker import schedule
            db.execute('''UPDATE applications SET config=config || '{"profile_integration":true,
              "profile_evidence":{"enabled":true},"profile_extraction":{"enabled":true}}'::jsonb WHERE app_id=%s''',(app,))
            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(window,))
            for _ in range(100):
                if db.execute('SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s',(window,)).fetchone():
                    break
                if not schedule(db):
                    break
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s',(window,)).fetchone())
            db.execute('DELETE FROM memory_profile_extraction_jobs WHERE window_id=%s',(window,))
            db.execute("UPDATE memory_engine_window_runs SET status='ready' WHERE window_id=%s",(window,))
            # A revocation before submission skips the old two-source window.
            # Its surviving member is recovered even below the ordinary threshold.
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(window,))
            db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',(sources[32],))
            self.assertIsNone(claim_window(db))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()[0], 'skipped')
            db.execute("UPDATE memory_engine_window_recovery SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(window,))
            with db.transaction():
                self.assertIsNone(capture_window(db,(app,'studio','u','p'),bank,limit=2,minimum=1,unassigned=True))
            self.assertTrue(recover_window(db))
            rows=db.execute('''SELECT r.window_id,j.source_id FROM memory_engine_window_runs r
              JOIN memory_engine_window_members m USING(window_id) JOIN memory_engine_jobs j ON j.job_id=m.job_id
              WHERE r.status='ready' AND j.app_id=%s''',(app,)).fetchall()
            self.assertEqual(len(rows),1)
            recovered,source=rows[0]
            self.assertEqual(source,sources[33])
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',(recovered,)).fetchone())
            self.assertTrue(window_current(db,recovered))
            self.assertEqual(db.execute('SELECT completed_at IS NOT NULL FROM memory_engine_window_recovery WHERE window_id=%s',(window,)).fetchone()[0], True)
            class RecordingEngine:
                items=None
                def submit_snapshot(self,bank,operation,items):
                    self.items=items
            engine=RecordingEngine()
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual([item['content'] for item in engine.items],['event-33'])
            from services.memory.profile_extraction_windows import capture
            from services.memory.scope import ContactNotAuthorized
            # Even after recovery reaches summarized, no old-source profile
            # extraction may adopt a new owner version after profile erasure.
            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(recovered,))
            db.execute('''UPDATE applications SET config=config || '{"profile_integration":true,
              "profile_evidence":{"enabled":true},"profile_extraction":{"enabled":true}}'::jsonb WHERE app_id=%s''',(app,))
            with self.assertRaises(ContactNotAuthorized):
                capture(db,recovered)
            with db.transaction():
                db.execute('DELETE FROM memory_profile_recovery_exclusions WHERE window_id=%s',(recovered,))
                self.assertEqual(len(capture(db,recovered)['sources']),1)
                db.execute('INSERT INTO memory_profile_recovery_exclusions(window_id) VALUES (%s)',(recovered,))
            # An uncommitted retirement must prevent a scheduler from using
            # the previously visible summarized state to create a new job.
            from services.memory.profile_extraction_worker import schedule
            db.execute('''INSERT INTO memory_profile_recovery_baselines
              (window_id,origin_window_id,owner_version,dictionary_revision,config_revision)
              VALUES (%s,%s,0,1,1)''',(recovered,window))
            retiring=psycopg.connect(dsn)
            try:
                retiring.execute("UPDATE memory_engine_window_runs SET status='cleaned' WHERE window_id=%s",(recovered,))
                schedule(db)
                self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                             (recovered,)).fetchone())
                self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',
                                                (recovered,)).fetchone())
            finally:
                retiring.rollback()
                retiring.close()
            db.execute('DELETE FROM memory_profile_recovery_baselines WHERE window_id=%s',(recovered,))
            db.execute('DELETE FROM memory_profile_recovery_exclusions WHERE window_id=%s',(recovered,))
            with psycopg.connect(dsn) as retiring:
                retiring.execute("UPDATE memory_engine_window_runs SET status='cleaned' WHERE window_id=%s",(recovered,))
                schedule(db)
                self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                             (recovered,)).fetchone())
            schedule(db)
            self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                         (recovered,)).fetchone())
            # No origin job and no unresolved ancestry permit a fresh job, but
            # sources without their own admission baseline stay ineligible.
            import services.memory.profile_recovery_reconcile as reconcile
            import services.memory.profile_extraction_worker as extraction
            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(recovered,))
            db.execute('INSERT INTO memory_profile_recovery_exclusions(window_id) VALUES (%s)',(recovered,))
            db.execute('INSERT INTO memory_profile_recovery_exclusions(window_id) VALUES (%s)',(window,))
            from services.memory.operations_status import observe
            other = app + '-other'
            register(db, {'app_id': other, 'config_revision': 1, 'config': {}, 'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(other.encode()).hexdigest(), 'principal': 'backend',
                               'permissions': [], 'tenants': ['studio']}})
            recovery = [item for item in observe(db, app)['queues'] if item['kind'] == 'profile_recovery']
            self.assertEqual([(item['status'], item['count']) for item in recovery], [('pending', 1)])
            self.assertFalse(any(item['kind'] == 'profile_recovery' for item in observe(db, other)['queues']))
            db.execute("UPDATE memory_profile_recovery_pending SET status='blocked',reason='legacy_protocol' WHERE window_id=%s", (recovered,))
            recovery = [item for item in observe(db, app)['queues'] if item['kind'] == 'profile_recovery']
            self.assertEqual([(item['status'], item['count']) for item in recovery], [('blocked:legacy_protocol', 1)])
            db.execute("UPDATE memory_profile_recovery_pending SET status='pending',reason=NULL WHERE window_id=%s", (recovered,))
            self.assertTrue(reconcile.run_once(db))
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_pending WHERE window_id=%s',
                                            (recovered,)).fetchone())
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',
                                            (recovered,)).fetchone())
            db.execute('DELETE FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,))
            db.execute('UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp() WHERE window_id=%s',(recovered,))
            with psycopg.connect(dsn) as origin_lock:
                origin_lock.execute('SELECT 1 FROM memory_engine_window_runs WHERE window_id=%s FOR UPDATE',(window,))
                origin_lock.execute('INSERT INTO memory_profile_extraction_jobs(window_id) VALUES (%s)',(window,))
                self.assertTrue(reconcile.run_once(db))
                self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_pending WHERE window_id=%s',
                                                (recovered,)).fetchone())
                self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',
                                                (recovered,)).fetchone())
            db.execute('UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp() WHERE window_id=%s',(recovered,))
            self.assertTrue(reconcile.run_once(db))
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',
                                            (recovered,)).fetchone())
            # A retired job that pinned a version but never created an intent
            # likewise cannot have submitted a profile mutation.
            db.execute("UPDATE memory_profile_extraction_jobs SET status='retired',owner_version=1 WHERE window_id=%s",(window,))
            db.execute('UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp() WHERE window_id=%s',(recovered,))
            self.assertTrue(reconcile.run_once(db))
            self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_pending WHERE window_id=%s',
                                         (recovered,)).fetchone())
            self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',
                                         (recovered,)).fetchone())
            snapshot=capture(db,recovered)
            self.assertEqual(extraction._sources_at_owner_version(db,snapshot,1),[])
            self.assertTrue(schedule(db))
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                            (recovered,)).fetchone())
            # This suite shares its disposable database across test classes;
            # don't leave an eligible extraction for another test's worker.
            db.execute('DELETE FROM memory_profile_extraction_jobs WHERE window_id=%s',(recovered,))
            db.execute('DELETE FROM memory_profile_extraction_jobs WHERE window_id=%s',(window,))
            db.execute("UPDATE applications SET config=jsonb_set(config,'{profile_extraction,enabled}','false'::jsonb) WHERE app_id=%s",(app,))

    def test_recovered_profile_inherits_owner_version_and_detects_edits(self):
        import psycopg
        from services.memory.engine_window_worker import _queue_recovery
        import services.memory.profile_extraction_worker as worker
        from services.memory.profile_mutation_client import MutationConflict
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps=('profile-recovery-ok','profile-recovery-edited','profile-recovery-partial',
              'profile-recovery-confirmed','profile-recovery-duplicate','profile-recovery-no-survivors')
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
                    'config':{'memory_mode':'standard','profile_integration':True,'max_jobs':1,
                        'profile_evidence':{'enabled':True},'profile_extraction':{'enabled':True},
                        'consolidation':{'enabled':True,'threshold':2,'window_size':2,'interval_seconds':60}},
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                        'permissions':['session.open','event.write'],'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                    'relation':'pair','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        sources={}
        for app in apps:
            headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'}
            response=client.post('/v1/sessions',headers=headers,json={'client_session':'same',
                'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
            self.assertEqual(response.status_code,200,response.text)
            session=response.json(); sources[app]=[]
            for name in ('obsolete','survivor'):
                event={'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                    'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':name,'turn_id':name,
                    'source_id':name,'source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                    'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}}
                with patch('services.memory.profile_source_baseline.version',return_value=7):
                    response=client.post('/v1/sessions/'+session['session_id']+'/events',json=event,
                        headers=headers | {'Idempotency-Key':name})
                self.assertEqual(response.status_code,200,response.text)
                sources[app].append(response.json()['source']['id'])
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db): pass
            db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 day'")
            db.execute("UPDATE memory_engine_window_recovery SET next_attempt=clock_timestamp()+interval '1 day'")
            db.execute("UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp()+interval '1 day'")
            recovered={}
            for app in apps:
                db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s",(app,))
                pin_published(db)
                bank=db.execute('SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s LIMIT 1',(app,)).fetchone()[0]
                with db.transaction():
                    if app in (apps[0],apps[2]):
                        # The old completed job predates the current app revision.
                        db.execute('UPDATE applications SET config_revision=2 WHERE app_id=%s',(app,))
                    old=capture_window(db,(app,'studio','u','p'),bank,limit=2,minimum=2)
                    self.assertTrue(enqueue_window(db,old))
                    db.execute("UPDATE memory_engine_window_runs SET status='skipped' WHERE window_id=%s",(old,))
                    db.execute('''INSERT INTO memory_profile_extraction_jobs
                        (window_id,status,config_revision,snapshot_bank,owner_version,dictionary_revision)
                        SELECT window_id,'retired',1,snapshot_bank,7,3 FROM memory_engine_window_runs WHERE window_id=%s''',(old,))
                    # The synthetic old window stands in for an extraction
                    # which had already admitted both revisions at version 7.
                    for source_id in sources[app]:
                        db.execute('''INSERT INTO memory_profile_window_admissions
                          (window_id,source_id,source_rev,owner_version) VALUES (%s,%s,1,7)''',(old,source_id))
                    if app in apps[2:]:
                        # A prior durable intent may have reached the owner;
                        # inheriting only its original version is unsafe.
                        from services.memory.profile_evidence import issue
                        # For the duplicate case the already-confirmed proof
                        # is from the surviving source; otherwise it belongs
                        # to the source about to be revoked.
                        proof_source=sources[app][1 if app in (apps[2],apps[4]) else 0]
                        proof=issue(db,app,'studio','u',proof_source,1,
                            {'field':'music.instrument','value':'альте','kind':'hypothesis'}, {})
                        db.execute('''INSERT INTO memory_profile_extraction_items(window_id,ordinal,source_id,
                          source_revision,field,start_offset,end_offset,proof_id,owner_key,owner_version,receipt,owner_protocol)
                          VALUES (%s,0,%s,1,'music.instrument',11,16,%s,%s,7,%s,'extract-v1')''',
                          (old,proof_source,proof['proof'],'prior-intent-'+app,
                           Jsonb({'profile_version':8,'claim_id':'previous','revision':1,'state':'candidate'})
                           if app in (apps[3],apps[4]) else None))
                    db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',(sources[app][0],))
                    if app==apps[5]:
                        db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',(sources[app][1],))
                    _queue_recovery(db,old)
                if app==apps[5]:
                    # Upgrade must revisit a formerly completed old window;
                    # the original release had no successor on which to fence.
                    from pathlib import Path
                    db.execute('UPDATE memory_engine_window_recovery SET completed_at=clock_timestamp() WHERE window_id=%s',(old,))
                    migration=Path(__file__).resolve().parents[2]/'memory/migrations/0081_reconcile_retired_extractions.sql'
                    db.execute(migration.read_text())
                    # Replaying the older migration also replaces the guard.
                    # Restore the latest definition so later tests exercise
                    # the schema represented by schema_migrations.
                    latest=migration.with_name('0089_rebased_extractor_switch.sql')
                    db.execute(latest.read_text())
                    self.assertIsNone(db.execute('SELECT completed_at FROM memory_engine_window_recovery WHERE window_id=%s',
                                                 (old,)).fetchone()[0])
                self.assertTrue(recover_window(db))
                if app==apps[5]:
                    self.assertEqual(db.execute('SELECT origin_window_id FROM memory_profile_recovery_pending WHERE window_id=%s',
                                                (old,)).fetchone(),(old,))
                    recovered[app]=old
                    continue
                row=db.execute('''SELECT b.window_id,b.owner_version,b.dictionary_revision,b.config_revision
                    FROM memory_profile_recovery_baselines b WHERE b.origin_window_id=%s''',(old,)).fetchone()
                if app==apps[2]:
                    self.assertIsNone(row)
                    excluded=db.execute('''SELECT e.window_id FROM memory_profile_recovery_exclusions e
                      JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s''',(app,)).fetchone()
                    self.assertIsNotNone(excluded)
                    recovered[app]=excluded[0]
                    continue
                self.assertEqual(row[1:],(8 if app in apps[3:] else 7,3,2 if app==apps[0] else 1))
                recovered[app]=row[0]
                db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(row[0],))
            definition={'field':'music.instrument','value_type':'string','allowed_values':[],
                        'purpose':'fact','action_axis':None,'accept_hypothesis':True}
            class Engine:
                def profile_proposals(self,bank,items,fields):
                    return [{'source':items[0]['id'],'field':'music.instrument','value':'альте'}]
                def verify_profile_hypotheses(self,bank,sources,proposals): return set(range(len(proposals)))
            calls=[]
            def submit(app,tenant,user,command,key,protocol):
                calls.append((app,command['expected_profile_version']))
                if app==apps[1]:
                    raise MutationConflict()
                return {'profile_version':command['expected_profile_version']+1,
                        'claim_id':'claim-ok','revision':1,'state':'candidate'}
            def certify(app,tenant,user,since):
                # A source invalidation advances the owner's version without
                # changing the surviving user assertion.
                return since+1 if app==apps[3] else since
            extraction_errors=[]
            real_extract=worker._extract
            def trace_extract(*args):
                try:
                    return real_extract(*args)
                except Exception as error:
                    extraction_errors.append(type(error).__name__)
                    raise
            with patch.object(worker,'dictionary',return_value=(3,[definition])), \
                 patch.object(worker,'_extract',side_effect=trace_extract), \
                 patch.object(worker,'version',side_effect=AssertionError('must not fetch a fresh version')), \
                 patch.object(worker,'recovery_version',side_effect=certify), \
                 patch.object(worker,'source_admission_version',side_effect=certify), \
                 patch.object(worker,'extraction_proof_present',return_value=True), \
                 patch.object(worker,'fence_extraction',return_value={'state':'fenced','receipt':None}), \
                 patch.object(worker,'submit',side_effect=submit):
                for app in (apps[0],apps[1],apps[3],apps[4]):
                    # Restrict claim order to the recovered job under test.
                    window=recovered[app]
                    if not db.execute('SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s',(window,)).fetchone():
                        self.assertTrue(worker.schedule(db))
                    row=db.execute('''SELECT owner_version,dictionary_revision,config_revision FROM
                        memory_profile_extraction_jobs WHERE window_id=%s''',(window,)).fetchone()
                    expected_version=8 if app in apps[3:] else 7
                    self.assertEqual(row,(expected_version,3,2 if app==apps[0] else 1))
                    db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(window,))
                    db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp() WHERE window_id=%s",(window,))
                    self.assertTrue(worker.run_once(db,Engine()))
                    self.assertEqual(extraction_errors, [])
                    # Both synthetic utterances are verbatim repeats. A
                    # surviving repeat cannot become independent just because
                    # the earlier confirmed source was subsequently revoked.
                    expected_status='done' if app in (apps[3],apps[4]) else 'delivering'
                    self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',(window,)).fetchone()[0],expected_status, app)
                    if app in (apps[3],apps[4]):
                        self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE window_id=%s',(window,)).fetchone()[0],0)
                        continue
                    db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(window,))
                    self.assertTrue(worker.run_once(db,Engine()))
                    if app==apps[1]:
                        # The owner conflict is terminal only after the old
                        # intention is fenced and its version is certified.
                        self.assertTrue(worker.run_once(db,Engine()))
                    status=db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',(window,)).fetchone()[0]
                    self.assertEqual(status,'conflict' if app==apps[1] else 'delivering')
                self.assertEqual(calls,[(apps[0],7),(apps[1],7)])
            from services.memory import profile_recovery_reconcile as reconcile
            # Even without a surviving window, the old request is fenced at
            # its owner before changing extractor or accepting a late retry.
            retired=recovered[apps[5]]
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute('UPDATE applications SET config_revision=2 WHERE app_id=%s',(apps[5],))
            db.execute('UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp() WHERE window_id=%s',(retired,))
            from services.memory.profile_mutation_client import MutationUnavailable
            with patch.object(reconcile,'fence_extraction',side_effect=MutationUnavailable()):
                self.assertTrue(reconcile.run_once(db))
            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                db.execute('UPDATE applications SET config_revision=2 WHERE app_id=%s',(apps[5],))
            db.execute('UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp() WHERE window_id=%s',(retired,))
            # A second worker can replace a lost lease while the first worker
            # waits for the owner. Its late response must not update the item
            # or release the replacement lease.
            from uuid import uuid4
            replacement=uuid4()
            def replace_lease(*_args,**_kwargs):
                with psycopg.connect(dsn,autocommit=True) as other:
                    other.execute('''UPDATE memory_profile_recovery_pending SET lease_id=%s,
                        lease_until=clock_timestamp()+interval '90 seconds' WHERE window_id=%s''',
                        (replacement,retired))
                return {'state':'fenced','receipt':None}
            with patch.object(reconcile,'fence_extraction',side_effect=replace_lease):
                self.assertTrue(reconcile.run_once(db))
            self.assertEqual(db.execute('SELECT fenced FROM memory_profile_extraction_items WHERE window_id=%s',
                                        (retired,)).fetchone(),(False,))
            self.assertEqual(db.execute('SELECT lease_id FROM memory_profile_recovery_pending WHERE window_id=%s',
                                        (retired,)).fetchone(),(replacement,))
            db.execute('''UPDATE memory_profile_recovery_pending SET lease_id=NULL,lease_until=NULL,
              next_attempt=clock_timestamp() WHERE window_id=%s''',(retired,))
            with patch.object(reconcile,'fence_extraction',return_value={'state':'fenced','receipt':None}) as fence:
                self.assertTrue(reconcile.run_once(db))
                self.assertTrue(reconcile.run_once(db))
            self.assertEqual(fence.call_count,1)
            self.assertEqual(db.execute('SELECT fenced FROM memory_profile_extraction_items WHERE window_id=%s',
                                        (retired,)).fetchone(),(True,))
            self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_baselines WHERE window_id=%s',
                                         (retired,)).fetchone())
            db.execute('UPDATE applications SET config_revision=2 WHERE app_id=%s',(apps[5],))
            self.assertEqual(db.execute('SELECT config_revision FROM applications WHERE app_id=%s',(apps[5],)).fetchone(),(2,))
            pending=recovered[apps[2]]
            db.execute('UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp() WHERE window_id=%s',(pending,))
            with patch.object(reconcile,'fence_extraction',side_effect=MutationUnavailable()):
                self.assertTrue(reconcile.run_once(db))
            self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_baselines WHERE window_id=%s',(pending,)).fetchone())
            db.execute('UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp() WHERE window_id=%s',(pending,))
            with patch.object(reconcile,'fence_extraction',return_value={'state':'fenced','receipt':None}) as fence:
                self.assertTrue(reconcile.run_once(db))
                self.assertTrue(reconcile.run_once(db))
            self.assertEqual(fence.call_count,1)
            self.assertEqual(db.execute('''SELECT owner_version FROM memory_profile_recovery_baselines
              WHERE window_id=%s''',(pending,)).fetchone(),(7,))
            self.assertEqual(db.execute('SELECT config_revision FROM memory_profile_recovery_baselines WHERE window_id=%s',
                                        (pending,)).fetchone(),(2,))
            self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_pending WHERE window_id=%s',(pending,)).fetchone())
            # A terminal conflict or absent pinned owner version cannot become
            # safe by polling: keep the exclusion and surface the exact reason.
            origin=db.execute('SELECT origin_window_id FROM memory_profile_recovery_baselines WHERE window_id=%s',
                              (pending,)).fetchone()[0]
            db.execute('DELETE FROM memory_profile_recovery_baselines WHERE window_id=%s',(pending,))
            db.execute("INSERT INTO memory_profile_recovery_pending(window_id,origin_window_id,status,reason) VALUES (%s,%s,'blocked','legacy_protocol')",
                       (pending,origin))
            from pathlib import Path
            migration=Path(__file__).resolve().parents[2]/'memory/migrations/0073_retry_legacy_extraction_recovery.sql'
            db.execute(migration.read_text())
            self.assertEqual(db.execute('SELECT status,reason FROM memory_profile_recovery_pending WHERE window_id=%s',
                                        (pending,)).fetchone(),('pending',None))
            db.execute("UPDATE memory_profile_extraction_items SET fenced=false,owner_protocol='durable-v1' WHERE window_id=%s",(origin,))
            with patch.object(reconcile,'fence_extraction',return_value={'state':'fenced','receipt':None}) as legacy_fence:
                self.assertTrue(reconcile.run_once(db))
                self.assertTrue(reconcile.run_once(db))
            self.assertEqual(legacy_fence.call_args.kwargs['protocol'],'durable-v1')
            self.assertEqual(db.execute('SELECT owner_version FROM memory_profile_recovery_baselines WHERE window_id=%s',
                                        (pending,)).fetchone(),(7,))
            db.execute('DELETE FROM memory_profile_recovery_baselines WHERE window_id=%s',(pending,))
            db.execute('INSERT INTO memory_profile_recovery_pending(window_id,origin_window_id) VALUES (%s,%s)',
                       (pending,origin))
            db.execute("UPDATE memory_profile_extraction_jobs SET status='conflict' WHERE window_id=%s",(origin,))
            with patch.object(reconcile,'fence_extraction',side_effect=AssertionError('owner must not be called')):
                self.assertTrue(reconcile.run_once(db))
            self.assertEqual(db.execute('SELECT status,reason FROM memory_profile_recovery_pending WHERE window_id=%s',
                                        (pending,)).fetchone(),('blocked','owner_conflict'))
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s',
                                            (pending,)).fetchone())
            db.execute("UPDATE memory_profile_extraction_jobs SET status='retired',owner_version=NULL WHERE window_id=%s",(origin,))
            db.execute("UPDATE memory_profile_recovery_pending SET status='pending',reason=NULL WHERE window_id=%s",(pending,))
            with patch.object(reconcile,'fence_extraction',side_effect=AssertionError('owner must not be called')):
                self.assertTrue(reconcile.run_once(db))
            self.assertEqual(db.execute('SELECT status,reason FROM memory_profile_recovery_pending WHERE window_id=%s',
                                        (pending,)).fetchone(),('blocked','missing_baseline'))
            self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_baselines WHERE window_id=%s',
                                         (pending,)).fetchone())

    def test_pre_send_timeout_frees_quota_but_unknown_retry_stays_fenced(self):
        import psycopg
        from services.memory.engine_worker import run_once
        from services.memory.hindsight import SubmissionNotSent
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app='retain-connect-timeout'
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard','max_jobs':1},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                'principal':'backend','permissions':['session.open','event.write','owner.manage'], 'tenants':['studio']}})
            register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                'relation':'pair','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        def post(path,body,key):
            response=client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+app,'Idempotency-Key':key})
            self.assertEqual(response.status_code,200,response.text)
            return response.json()
        session=post('sessions',{'client_session':'chat','select':{'user':'u','persona':'p',
            'channel':'web','audience':'private'}},'open')
        path='sessions/'+session['session_id']
        def event(name):
            return post(path+'/events',{'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':name,'source_id':name,
                'source_rev':1,'turn_id':'t','role':'user','speaker':'u','origin':'conversation',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                'data':{'kind':'message','stage':'final_input','text':name}}},name)
        class NoConnection:
            def submit(self,*args):
                raise SubmissionNotSent()
            def operation(self,*args):
                return 'not_found'
        first=event('first')
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            job=db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',(first['source']['id'],)).fetchone()[0]
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()-interval '1 day' WHERE job_id=%s",(job,))
            with patch('services.memory.engine_worker.register_outbox'):
                self.assertTrue(run_once(db,NoConnection()))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'ready')
            post(path+'/commands',{'op':'forget','area':'relation','if_version':first['stamp']['version'],
                'target':{'source':first['source']}},'forget-first')
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()-interval '1 day' WHERE job_id=%s",(job,))
            with patch('services.memory.engine_worker.register_outbox'):
                run_once(db,NoConnection())
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'skipped')
            second=event('second')
            while register_outbox(db):
                pass
            job=db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',(second['source']['id'],)).fetchone()[0]
            # Simulate a prior POST whose outcome was lost. A failed connection
            # on the retry does not prove that earlier POST was never accepted.
            db.execute("UPDATE memory_engine_jobs SET status='submitting',policy_epoch=%s,next_attempt=clock_timestamp()-interval '1 day' WHERE job_id=%s",(session['stamp']['policy_epoch'],job))
            pin_retain(db,job)
            with patch('services.memory.engine_worker.register_outbox'):
                self.assertTrue(run_once(db,NoConnection()))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'submitting')
            class Recovered(NoConnection):
                sent = []
                def submit(self,bank,document,operation,text):
                    self.sent.append((bank,document,operation,text))
            recovered = Recovered()
            # Acknowledged operations may be removed from Hindsight after
            # their retention window. Retry the same ID while still eligible.
            db.execute("UPDATE memory_engine_jobs SET status='polling',next_attempt=clock_timestamp()-interval '1 day' WHERE job_id=%s",(job,))
            with patch('services.memory.engine_worker.register_outbox'):
                self.assertTrue(run_once(db,recovered))
            self.assertEqual(len(recovered.sent),1)
            self.assertEqual(recovered.sent[0][2],job)
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'polling')
            post(path+'/commands',{'op':'forget','area':'relation','if_version':second['stamp']['version'],
                'target':{'source':second['source']}},'forget-second')
            class Fenced(NoConnection):
                quiet = False
                deleted = []
                def retire_document(self,bank,document,operation):
                    return self.quiet
                def delete(self,bank,document):
                    self.deleted.append((bank,document))
            engine = Fenced()
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(job,))
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(job,))
            with patch('services.memory.engine_worker.register_outbox'):
                self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'retiring')
            self.assertEqual(engine.deleted,[])
            engine.quiet=True
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(job,))
            with patch('services.memory.engine_worker.register_outbox'):
                self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'cleaned')
            self.assertEqual(len(engine.deleted),1)

    def test_embedding_worker_rechecks_revocation_after_provider(self):
        import psycopg
        from services.memory.embedding_worker import run_once
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in ('embedding-a','embedding-b'):
                register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard',
                    'embeddings':{'enabled':app=='embedding-a','model_revision':'model-v1' if app=='embedding-a' else 'model-v2','dimensions':3}},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','event.write','owner.manage','memory.search','memory.context','memory.write_explicit'], 'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                    'relation':'pair','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        def post(app,path,body,key):
            return client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+app,'Idempotency-Key':key})
        opened={}; receipts={}
        for app in ('embedding-a','embedding-b'):
            opened[app]=post(app,'sessions',{'client_session':'same','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}},'open').json()
            session=opened[app]
            response=post(app,'sessions/'+session['session_id']+'/events',{'write_ref':session['write_ref'],
                'policy_epoch':session['stamp']['policy_epoch'],'branch_rev':session['stamp']['branch_rev'],
                'event':{'meta':{'event_id':'same','turn_id':'t','source_id':'same','source_rev':1,
                    'speaker':'u','role':'user','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),
                    'modality':'text'},'data':{'kind':'message','stage':'final_input','text':'Привет'}}},'event')
            self.assertEqual(response.status_code,200,response.text)
            receipts[app]=response.json()
        class DelayedProvider:
            def embed(self,text,model,dimensions):
                self_test.assertEqual((text,model,dimensions),('Привет','model-v1',3))
                receipt=receipts['embedding-a']
                deleted=post('embedding-a','sessions/'+opened['embedding-a']['session_id']+'/commands',
                    {'op':'forget','area':'relation','if_version':receipt['stamp']['version'],
                     'target':{'source':receipt['source']}},'forget')
                self_test.assertEqual(deleted.status_code,200,deleted.text)
                return [1.,0.,0.]
        self_test=self
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            self.assertTrue(run_once(db,DelayedProvider()))
            self.assertEqual(db.execute("SELECT count(*) FROM memory_source_embeddings e JOIN memory_engine_jobs j ON j.job_id=e.job_id WHERE j.app_id='embedding-a'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT t.status FROM memory_embedding_tasks t JOIN memory_engine_jobs j ON j.job_id=t.job_id WHERE j.app_id='embedding-a'").fetchone()[0],'retired')
            self.assertEqual(db.execute("SELECT count(*) FROM memory_embedding_tasks t JOIN memory_engine_jobs j ON j.job_id=t.job_id WHERE j.app_id='embedding-b'").fetchone()[0],0)
        with psycopg.connect(dsn) as db:
            register(db,{'app_id':'embedding-b','config_revision':2,'config':{'memory_mode':'standard',
                'embeddings':{'enabled':True,'model_revision':'model-v2','dimensions':3}},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(b'embedding-b').hexdigest(),
                'principal':'backend','permissions':['session.open','event.write','owner.manage','memory.search','memory.context','memory.write_explicit'],'tenants':['studio']}})
        class Provider:
            def embed(self,text,model,dimensions):
                self_test.assertEqual((text,model,dimensions),('Привет','model-v2',3))
                return [0.,1.,0.]
        class FailingProvider:
            def embed(self, text, model, dimensions):
                raise RuntimeError('private-source-and-credential')
        with psycopg.connect(dsn,autocommit=True) as db:
            with self.assertLogs(level='WARNING') as logs:
                self.assertTrue(run_once(db,FailingProvider()))
            self.assertIn('provider (RuntimeError)', '\n'.join(logs.output))
            self.assertNotIn('private-source-and-credential', '\n'.join(logs.output))
            self.assertEqual(db.execute("SELECT t.status,t.lease_id,t.next_attempt>clock_timestamp() FROM memory_embedding_tasks t JOIN memory_engine_jobs j ON j.job_id=t.job_id WHERE j.app_id='embedding-b'").fetchone(),('ready',None,True))
            from services.memory.operations_status import observe
            failed = observe(db, 'embedding-b')
            self.assertEqual(failed['embedding_work'], {'ready_attempted': 1, 'active_leases': 0, 'max_attempts': 1})
            self.assertNotIn('private-source-and-credential', str(failed))
            self.assertEqual(observe(db, 'embedding-a')['embedding_work']['ready_attempted'], 0)
            db.execute("UPDATE memory_embedding_tasks SET next_attempt=clock_timestamp() WHERE job_id IN (SELECT job_id FROM memory_engine_jobs WHERE app_id='embedding-b')")
            self.assertTrue(run_once(db,Provider()))
            self.assertEqual(db.execute("SELECT e.model_revision,e.dimensions FROM memory_source_embeddings e JOIN memory_engine_jobs j ON j.job_id=e.job_id WHERE j.app_id='embedding-b'").fetchone(),('model-v2',3))
            self.assertEqual(db.execute("SELECT t.status FROM memory_embedding_tasks t JOIN memory_engine_jobs j ON j.job_id=t.job_id WHERE j.app_id='embedding-b'").fetchone()[0],'done')
            self.assertEqual(observe(db, 'embedding-b')['embedding_work']['ready_attempted'], 0)
        fact=post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/commands',
            {'op':'remember','area':'relation','write_ref':opened['embedding-b']['write_ref'],
             'fact':{'field':'greeting','kind':'stated_fact','value':'Привет'},
             'basis':{'refs':[receipts['embedding-b']['source']]}},'typed-fact')
        self.assertEqual(fact.status_code,200,fact.text)
        query={'lookup':{'query':'поздоровался'},'purpose':'direct_answer'}
        # Real HTTP handler, distinct vector spaces, same source and client.
        from services.memory.embedding_cutover import promote
        with psycopg.connect(dsn,autocommit=True) as db:
            db.execute('''UPDATE applications SET config_revision=config_revision+1,
              config=jsonb_set(config,'{embeddings,staged}',%s::jsonb) WHERE app_id='embedding-b' ''',
              ('{"model_revision":"model-v3","dimensions":3}',))
            revision=db.execute("SELECT config_revision FROM applications WHERE app_id='embedding-b'").fetchone()[0]
            class SuccessorProvider:
                def embed(self,text,model,dimensions):
                    self_test.assertEqual((model,dimensions),('model-v3',3))
                    return [0.,1.,0.]
            self.assertTrue(run_once(db,SuccessorProvider()))
            self.assertEqual(db.execute('''SELECT count(*) FROM memory_source_embeddings e
              JOIN memory_engine_jobs j ON j.job_id=e.job_id
              WHERE j.app_id='embedding-b' AND e.model_revision='model-v3' ''').fetchone()[0],1)
            seen=[]
            def query_vector(_provider,text,model,dimensions):
                seen.append(model)
                return [0.,1.,0.]
            with patch.dict(os.environ,{'MEMORY_EMBEDDINGS_URL':'http://localhost/embeddings','MEMORY_EMBEDDINGS_KEY':'fake'}), \
                 patch('services.memory.vector_search.Embeddings.embed',query_vector):
                def recall_version():
                    response=post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/recall',query,'switch-query')
                    self.assertEqual(response.status_code,200,response.text)
                    self.assertEqual([hit['text'] for hit in response.json()['hits']],['Привет'])
                recall_version()
                switched=promote(db,'embedding-b',revision)
                recall_version()
                promote(db,'embedding-b',switched['config_revision'])
                recall_version()
            self.assertEqual(seen,['model-v2','model-v3','model-v2'])
        with patch.dict(os.environ,{'MEMORY_EMBEDDINGS_URL':'http://localhost/embeddings','MEMORY_EMBEDDINGS_KEY':'fake'}), \
             patch('services.memory.vector_search.Embeddings.embed',return_value=[0.,1.,0.]):
            found=post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/recall',query,'query')
            self.assertEqual(found.status_code,200,found.text)
            self.assertEqual([hit['text'] for hit in found.json()['hits']],['Привет'])
            typed=post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/recall',
                       query | {'filters':{'kinds':['stated_fact']}},'typed-query')
            self.assertEqual(typed.status_code,200,typed.text)
            self.assertEqual([(hit['record_id'],hit['text']) for hit in typed.json()['hits']],
                             [(fact.json()['record_id'],'Привет')])
            self.assertEqual(post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/recall',
                query | {'filters':{'kinds':['reported_plan']}},'typed-wrong-kind').json()['hits'],[])
            foreign=post('embedding-a','sessions/'+opened['embedding-a']['session_id']+'/recall',query,'query')
            self.assertEqual(foreign.json()['hits'],[])
            packet=post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/context',
                {'purpose':'direct_answer','query':'поздоровался','budget':{'tokens':512,'encoding':'o200k_base'}},'context')
            self.assertEqual(packet.status_code,200,packet.text)
            self.assertIn('Привет',packet.json()['rendered'])
            second=post('embedding-b','sessions',{'client_session':'other-chat','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}},'other-open').json()['session_id']
            context_body={'purpose':'direct_answer','query':'поздоровался','turn_id':'anchor-turn',
                          'budget':{'tokens':512,'encoding':'o200k_base'}}
            anchor=post('embedding-b','sessions/'+second+'/context',context_body,'anchor')
            self.assertEqual(anchor.status_code,200,anchor.text)
            self.assertIn('Привет',anchor.json()['rendered'])
            with patch('services.memory.vector_search.Embeddings.embed',side_effect=AssertionError('unexpected model call')):
                continued=post('embedding-b','sessions/'+second+'/context',context_body |
                               {'anchor_packet_id':anchor.json()['packet_id']},'continue')
            self.assertEqual(continued.status_code,200,continued.text)
            self.assertIn('Привет',continued.json()['rendered'])
            self.assertEqual(anchor.json()['clock']['as_of'],continued.json()['clock']['as_of'])
            anchored_recall=post('embedding-b','sessions/'+second+'/recall',query |
                {'turn_id':'anchor-turn','anchor_packet_id':anchor.json()['packet_id']},'anchored-recall')
            self.assertEqual(anchored_recall.status_code,200,anchored_recall.text)
            self.assertEqual([hit['text'] for hit in anchored_recall.json()['hits']],['Привет'])
            different=post('embedding-b','sessions/'+second+'/context',context_body |
                {'query':'велосипед','anchor_packet_id':anchor.json()['packet_id']},'different')
            self.assertEqual(different.status_code,200,different.text)
            # The controlled provider returns the same vector for both
            # queries; a new anchored query now searches that model space.
            self.assertIn('Привет',different.json()['rendered'])
            with patch('services.memory.vector_search.Embeddings.embed',return_value=[1.,0.,0.]):
                different_vector=post('embedding-b','sessions/'+second+'/context',context_body |
                    {'query':'велосипед','anchor_packet_id':anchor.json()['packet_id']},'different-vector')
                self.assertEqual(different_vector.status_code,200,different_vector.text)
                self.assertNotIn('Привет',different_vector.json()['rendered'])
            with patch('services.memory.vector_search.Embeddings.embed',return_value=[1.,0.,0.]):
                unrelated=post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/recall',
                               {'lookup':{'query':'велосипед'},'purpose':'direct_answer'},'unrelated')
                self.assertEqual(unrelated.json()['hits'],[])
            with patch('services.memory.vector_search.Embeddings.embed',side_effect=OSError('offline')):
                fallback=post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/recall',
                              {'lookup':{'query':'Привет'},'purpose':'direct_answer'},'fallback')
                self.assertEqual([hit['text'] for hit in fallback.json()['hits']],['Привет'])
            deleted=post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/commands',
                {'op':'forget','area':'relation','if_version':fact.json()['stamp']['version'],
                 'target':{'source':receipts['embedding-b']['source']}},'forget')
            self.assertEqual(deleted.status_code,200,deleted.text)
            stale=post('embedding-b','sessions/'+second+'/context',context_body |
                       {'anchor_packet_id':anchor.json()['packet_id']},'stale')
            self.assertEqual((stale.status_code,stale.json()['code']),(409,'stale_context'))
            self.assertEqual(post('embedding-b','sessions/'+opened['embedding-b']['session_id']+'/recall',query,'after').json()['hits'],[])

    def test_two_apps_quota_and_concurrent_claims(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in ('quota-a','quota-b'):
                register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard','max_jobs':1,
                    'allowed_memory_policies':['standard','off']},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','event.write','product.policy'], 'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                    'relation':'pair','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        def post(app,path,body,key):
            return client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+app,'Idempotency-Key':key})
        opened={}
        for app in ('quota-a','quota-b'):
            response=post(app,'sessions',{'client_session':'same','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}},'open')
            self.assertEqual(response.status_code,200,response.text)
            opened[app]=response.json()
        def event(app,name):
            session=opened[app]
            return post(app,'sessions/'+session['session_id']+'/events',{'write_ref':session['write_ref'],
                'policy_epoch':session['stamp']['policy_epoch'],'branch_rev':1,
                'event':{'meta':{'event_id':name,'turn_id':'t','source_id':name,'source_rev':1,'speaker':'u',
                 'role':'user','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                 'data':{'kind':'message','stage':'final_input','text':'тест '+name}}},name)
        versions={}
        for app,name in [('quota-a','one'),('quota-a','two'),('quota-b','one')]:
            response=event(app,name)
            self.assertEqual(response.status_code,200,response.text)
            versions[app]=response.json()['stamp']['version']
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE app_id NOT LIKE 'quota-%'")
            first=_claim(db)
            second=_claim(db)
            self.assertIsNotNone(first)
            self.assertIsNotNone(second)
            apps=db.execute('SELECT app_id FROM memory_engine_jobs WHERE job_id=ANY(%s)',([first[0],second[0]],)).fetchall()
            self.assertEqual({r[0] for r in apps},{'quota-a','quota-b'})
            self.assertIsNone(_claim(db))
            self.assertEqual(db.execute('SELECT app_id FROM memory_engine_jobs WHERE job_id=%s',(first[0],)).fetchone()[0],'quota-a')
            disabled=post('quota-a','sessions/'+opened['quota-a']['session_id']+'/commands',
                {'op':'set_policy','policy_ref':'off','if_version':versions['quota-a']},'disable')
            self.assertEqual(disabled.status_code,200,disabled.text)
            # Existing operations remain pollable even if the application is disabled.
            db.execute("UPDATE applications SET config=jsonb_set(config,'{max_jobs}','0') WHERE app_id='quota-a'")
            db.execute("UPDATE memory_engine_jobs SET status='polling',lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE job_id=%s",(first[0],))
            resumed=_claim(db)
            self.assertEqual(resumed[0],first[0])
            db.execute("UPDATE memory_engine_jobs SET status='cleaned',lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp()+interval '1 day' WHERE job_id=ANY(%s)",([first[0],second[0]],))
            db.execute("UPDATE applications SET config=jsonb_set(config,'{max_jobs}','1') WHERE app_id='quota-a'")
            # Add another eligible revision and race two independent workers.
        enabled=post('quota-a','sessions/'+opened['quota-a']['session_id']+'/commands',
            {'op':'set_policy','policy_ref':'standard','if_version':disabled.json()['stamp']['version']},'enable')
        self.assertEqual(enabled.status_code,200,enabled.text)
        opened['quota-a']['write_ref']=enabled.json()['write_ref']
        opened['quota-a']['stamp']=enabled.json()['stamp']
        response=event('quota-a','three')
        self.assertEqual(response.status_code,200,response.text)
        with psycopg.connect(dsn,autocommit=True) as db:
            register_outbox(db)
        def claim():
            with psycopg.connect(dsn,autocommit=True) as db:
                return _claim(db)
        with ThreadPoolExecutor(max_workers=2) as executor:
            claims=list(executor.map(lambda _:claim(),range(2)))
        self.assertEqual(sum(item is not None for item in claims),1)
        self.assertEqual(next(item for item in claims if item is not None)[2], 'submit')
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_engine_jobs WHERE app_id='quota-a' AND status IN ('submitting','polling')").fetchone()[0],1)
            # A consolidation manifest is stable on retry, does not include
            # another application's identically named subjects, and is retired
            # as soon as any constituent source is revoked.
            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id IN ('quota-a','quota-b')")
            pin_published(db,rebuilt=True)
            bank_a=db.execute("SELECT bank_id FROM memory_engine_jobs WHERE app_id='quota-a' LIMIT 1").fetchone()[0]
            bank_b=db.execute("SELECT bank_id FROM memory_engine_jobs WHERE app_id='quota-b' LIMIT 1").fetchone()[0]
            scope_a=('quota-a','studio','u','p')
            scope_b=('quota-b','studio','u','p')
            window_a=capture_window(db,scope_a,bank_a)
            self.assertEqual(window_a,capture_window(db,scope_a,bank_a))
            self.assertIsNone(capture_window(db,scope_b,bank_a))
            window_b=capture_window(db,scope_b,bank_b)
            self.assertNotEqual(window_a,window_b)
            self.assertTrue(window_current(db,window_a))
            self.assertTrue(window_current(db,window_b))
            db.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=(
              SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
              WHERE m.window_id=%s LIMIT 1)''',(window_a,))
            self.assertFalse(window_current(db,window_a))
            self.assertTrue(window_current(db,window_b))
            db.execute("UPDATE memory_pair_policies SET policy_epoch=policy_epoch+1 WHERE app_id='quota-b'")
            self.assertFalse(window_current(db,window_b))
            self.assertIsNone(capture_window(db,scope_b,bank_b))
            # Simulate the completed replacement retain after fencing old data.
            for (job,) in db.execute("SELECT job_id FROM memory_engine_jobs WHERE app_id='quota-b' AND status='published'").fetchall():
                db.execute('UPDATE memory_engine_jobs SET operation_id=gen_random_uuid() WHERE job_id=%s',(job,))
                pin_retain(db,job)
            replacement=capture_window(db,scope_b,bank_b)
            self.assertNotEqual(replacement,window_b)
            self.assertTrue(window_current(db,replacement))
            self.assertFalse(window_current(db,'unknown'))
            self.assertTrue(enqueue_window(db,replacement))
            self.assertFalse(enqueue_window(db,replacement))

        class Engine:
            def __init__(self):
                self.submitted = None
                self.cleaned = []
                self.lose_consolidation_receipt = False
                self.operation_result = 'completed'
                self.operation_visible = True
                self.consolidation_submissions = 0
                self.connect_timeout = False
                self.snapshot_timeout = False
                self.fence_quiescent = True
                self.fence_error = False

            def submit_snapshot(self, bank, operation, items):
                if self.snapshot_timeout:
                    from services.memory.hindsight import SubmissionNotSent
                    raise SubmissionNotSent()
                self.submitted=(bank,operation,items)
                # This independent transaction commits before the mock retain
                # returns, proving no database lock spans the engine call.
                with psycopg.connect(dsn) as concurrent:
                    concurrent.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp()
                      WHERE service_id=(SELECT j.source_id FROM memory_engine_window_members m
                        JOIN memory_engine_jobs j ON j.job_id=m.job_id WHERE m.window_id=%s LIMIT 1)''',
                      (replacement,))

            def operation(self,bank,operation):
                self.assertions=(bank,operation)
                return self.operation_result

            def delete_bank(self,bank):
                self.cleaned.append(bank)

            def retire_snapshot(self,bank):
                with psycopg.connect(dsn) as observer:
                    self.fence_status = observer.execute(
                        'SELECT status FROM memory_engine_window_runs WHERE snapshot_bank=%s',(bank,)).fetchone()[0]
                if self.fence_error:
                    raise OSError('engine database unavailable')
                return self.fence_quiescent

            def submit_consolidation(self,bank):
                self.consolidation_submissions += 1
                if self.connect_timeout:
                    from services.memory.hindsight import SubmissionNotSent
                    raise SubmissionNotSent()
                if self.lose_consolidation_receipt:
                    raise TimeoutError('the accepted operation lost its receipt')
                return 'consolidation-operation'

            def consolidation_operations(self,bank):
                return [('consolidation-operation','completed')] if self.operation_visible else []

            def submit_summary(self,bank,items):
                if self.connect_timeout:
                    from services.memory.hindsight import SubmissionNotSent
                    raise SubmissionNotSent()
                return 'summary-operation'

            def summary_operations(self,bank):
                return [('summary-operation','completed')] if self.operation_visible else []

            summary_result = 'summary'
            def summary(self,bank):
                if isinstance(self.summary_result, Exception):
                    raise self.summary_result
                return self.summary_result

        engine=Engine()
        with psycopg.connect(dsn,autocommit=True) as db:
            db.execute('''UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day'
              WHERE window_id IN (SELECT window_id FROM memory_engine_windows WHERE app_id NOT LIKE 'quota-%')''')
            engine.snapshot_timeout=True
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (replacement,)).fetchone()[0],'ready')
            engine.snapshot_timeout=False
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(replacement,))
            self.assertTrue(run_window_once(db,engine))
            self.assertTrue(engine.submitted[0].startswith('snap-'))
            self.assertTrue(engine.submitted[2])
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(replacement,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (replacement,)).fetchone()[0],'cleanup')
            # Even known-outcome cleanup waits until all admitted work ends.
            engine.fence_quiescent=False
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(engine.cleaned,[])
            self.assertEqual(engine.fence_status,'retiring')
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (replacement,)).fetchone()[0],'retiring')
            engine.fence_error=True
            db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',(replacement,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (replacement,)).fetchone()[0],'retiring')
            self.assertEqual(engine.cleaned,[])
            engine.fence_error=False
            engine.fence_quiescent=True
            db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',(replacement,))
            self.assertTrue(run_window_once(db,engine))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(engine.cleaned,[engine.submitted[0]])
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (replacement,)).fetchone()[0],'cleaned')
            db.execute('''UPDATE applications SET config=jsonb_set(config,'{consolidation}',
              '{"enabled":true,"threshold":2,"window_size":10,"interval_seconds":60}'::jsonb)
              WHERE app_id='quota-a' ''')
            db.execute("UPDATE applications SET config=config-'consolidation' WHERE app_id NOT LIKE 'quota-%'")
            # No scan slot consumed for a bank below the publication threshold.
            db.execute("UPDATE applications SET config=jsonb_set(config,'{consolidation,threshold}','10') WHERE app_id='quota-a'")
            self.assertFalse(schedule_window(db))
            db.execute("UPDATE applications SET config=jsonb_set(config,'{consolidation,threshold}','2') WHERE app_id='quota-a'")
            self.assertTrue(schedule_window(db))
            self.assertFalse(schedule_window(db))
            self.assertEqual(db.execute('''SELECT count(*) FROM memory_engine_window_runs r
              JOIN memory_engine_windows w USING(window_id) WHERE w.app_id='quota-a' AND r.status='ready' ''').fetchone()[0],1)
            db.execute("UPDATE applications SET config=jsonb_set(config,'{max_jobs}','0') WHERE app_id='quota-a'")
            self.assertIsNone(claim_window(db))
            db.execute("UPDATE applications SET config=jsonb_set(config,'{max_jobs}','1') WHERE app_id='quota-a'")
            db.execute("UPDATE memory_engine_jobs SET status='submitting' WHERE app_id='quota-a' AND source_id=(SELECT source_id FROM memory_engine_jobs WHERE app_id='quota-a' LIMIT 1)")
            self.assertIsNone(claim_window(db))
            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id='quota-a'")
            pin_published(db)
            claim=claim_window(db)
            self.assertIsNotNone(claim)
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day'")
            db.execute("UPDATE memory_engine_jobs SET status='ready',next_attempt=clock_timestamp() WHERE app_id='quota-a' AND source_id=(SELECT source_id FROM memory_engine_jobs WHERE app_id='quota-a' LIMIT 1)")
            self.assertIsNone(_claim(db))
            # Simulate completion of this window's retain, then revoke one of
            # its members while the real consolidation step is in flight.
            window_a = claim[0]
            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id='quota-a'")
            pin_published(db)
            # Crash after the local stage commits but before the engine call.
            # The restarted worker cannot distinguish this from a delayed
            # request, even after the source has been revoked. It must not
            # resubmit or delete the bank until a fenced protocol exists.
            for stage, expected_action, waiting in (
                    ('retained', 'start_consolidation', 'consolidation_submitting'),
                    ('consolidated', 'start_summary', 'summary_submitting')):
                db.execute("UPDATE memory_engine_window_runs SET status=%s,lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s", (stage,window_a))
                crashed = claim_window(db)
                self.assertEqual((crashed[0],crashed[2]),(window_a,expected_action))
                db.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=(
                  SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
                  WHERE m.window_id=%s LIMIT 1)''',(window_a,))
                db.execute("UPDATE memory_engine_window_runs SET lease_until=clock_timestamp()-interval '1 second',next_attempt=clock_timestamp() WHERE window_id=%s",(window_a,))
                engine.operation_visible=False
                engine.fence_quiescent=False
                before_submissions, before_cleaned = engine.consolidation_submissions, len(engine.cleaned)
                self.assertTrue(run_window_once(db,engine))
                self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                            (window_a,)).fetchone()[0],'retiring')
                self.assertEqual((engine.consolidation_submissions,len(engine.cleaned)),(before_submissions,before_cleaned))
                db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day'")
                db.execute("UPDATE memory_engine_jobs SET status='ready',next_attempt=clock_timestamp() WHERE job_id=(SELECT job_id FROM memory_engine_jobs WHERE app_id='quota-a' LIMIT 1)")
                self.assertIsNone(_claim(db), 'retiring window must keep the application quota')
                db.execute("UPDATE memory_engine_jobs SET status='published',next_attempt=clock_timestamp()+interval '1 day' WHERE app_id='quota-a'")
                pin_published(db)
                # An operation appearing after an uncertain fence response must
                # not switch back to normal polling of this retired bank.
                engine.operation_visible=True
                db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(window_a,))
                self.assertTrue(run_window_once(db,engine))
                self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                            (window_a,)).fetchone()[0],'retiring')
                engine.operation_visible=False
                # Once the engine-side fence says all admitted work has ended,
                # a revoked window can proceed to cleanup without resubmission.
                engine.fence_quiescent=True
                db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(window_a,))
                self.assertTrue(run_window_once(db,engine))
                self.assertEqual(db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',
                                            (window_a,)).fetchone(),('cleanup',False))
                engine.fence_quiescent=False
                # Restore the synthetic fixture only; production must never
                # clear a revocation or reset this uncertain state manually.
                db.execute('''UPDATE memory_event_sources SET revoked_at=NULL WHERE service_id=(
                  SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
                  WHERE m.window_id=%s LIMIT 1)''',(window_a,))
                db.execute("UPDATE memory_engine_window_runs SET status=%s,lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s",(waiting,window_a))
                engine.fence_quiescent=True
                with patch('services.memory.engine_window_worker.window_current',
                           side_effect=[True, psycopg.OperationalError('local check failed')]):
                    self.assertTrue(run_window_once(db,engine))
                self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                            (window_a,)).fetchone()[0],'retiring')
                db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(window_a,))
                self.assertTrue(run_window_once(db,engine))
                self.assertEqual(db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',
                                            (window_a,)).fetchone(),('cleanup',True))
                engine.fence_quiescent=False
            # If the lost receipt cannot be attributed to one operation, a
            # restarted worker must fence the whole bank before any cleanup.
            for waiting, list_method in (('consolidation_submitting', 'consolidation_operations'),
                                         ('summary_submitting', 'summary_operations')):
                db.execute("UPDATE memory_engine_window_runs SET status=%s,lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s", (waiting, window_a))
                engine.fence_quiescent = False
                with patch.object(engine, list_method, return_value=[('old', 'completed'), ('new', 'processing')]):
                    self.assertTrue(run_window_once(db, engine))
                self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                            (window_a,)).fetchone()[0], 'retiring')
                self.assertEqual(engine.fence_status, 'retiring')
                engine.fence_quiescent = True
                db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s", (window_a,))
                self.assertTrue(run_window_once(db, engine))
                self.assertEqual(db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',
                                            (window_a,)).fetchone(), ('cleanup', True))
                # Revocation while admitted work remains prevents a retry.
                db.execute("UPDATE memory_engine_window_runs SET status=%s,lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s", (waiting, window_a))
                engine.fence_quiescent = False
                with patch.object(engine, list_method, return_value=[('old', 'completed'), ('new', 'processing')]):
                    self.assertTrue(run_window_once(db, engine))
                db.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=(
                  SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
                  WHERE m.window_id=%s LIMIT 1)''', (window_a,))
                engine.fence_quiescent = True
                db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s", (window_a,))
                self.assertTrue(run_window_once(db, engine))
                self.assertEqual(db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',
                                            (window_a,)).fetchone(), ('cleanup', False))
                # Only the synthetic fixture restores this source for the next case.
                db.execute('''UPDATE memory_event_sources SET revoked_at=NULL WHERE service_id=(
                  SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
                  WHERE m.window_id=%s LIMIT 1)''', (window_a,))
            engine.operation_visible=True
            db.execute("UPDATE memory_engine_window_runs SET status='retained',lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s",(window_a,))
            engine.connect_timeout=True
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (window_a,)).fetchone()[0],'retained')
            engine.connect_timeout=False
            engine.consolidation_submissions=0
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(window_a,))
            engine.lose_consolidation_receipt=True
            engine.operation_visible=False
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (window_a,)).fetchone()[0],'consolidation_submitting')
            engine.operation_visible=True
            db.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=(
              SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
              WHERE m.window_id=%s LIMIT 1)''',(window_a,))
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(window_a,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (window_a,)).fetchone()[0],'consolidation_polling')
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(window_a,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (window_a,)).fetchone()[0],'cleanup')
            engine.fence_quiescent=True
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (window_a,)).fetchone()[0],'cleaned')
            with db.transaction():
                retry_window=capture_window(db,scope_a,bank_a)
                self.assertTrue(enqueue_window(db,retry_window))
            engine.operation_result='failed'
            self.assertTrue(run_window_once(db,engine))
            old_bank,old_operation=db.execute('''SELECT snapshot_bank,retain_operation FROM memory_engine_window_runs
              WHERE window_id=%s''',(retry_window,)).fetchone()
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(retry_window,))
            self.assertTrue(run_window_once(db,engine))
            self.assertTrue(run_window_once(db,engine))
            status,new_bank,new_operation=db.execute('''SELECT status,snapshot_bank,retain_operation
              FROM memory_engine_window_runs WHERE window_id=%s''',(retry_window,)).fetchone()
            self.assertEqual(status,'ready')
            self.assertNotEqual(old_bank,new_bank)
            self.assertNotEqual(old_operation,new_operation)
            self.assertIn(old_bank,engine.cleaned)
            self.assertTrue(window_current(db,retry_window))
            count,delay=db.execute('''SELECT retry_count,extract(epoch FROM next_attempt-clock_timestamp())
              FROM memory_engine_window_runs WHERE window_id=%s''',(retry_window,)).fetchone()
            self.assertEqual(count,1)
            self.assertTrue(8 < delay <= 10,delay)
            # Each confirmed retirement increases the delay; repeated polling
            # does not. It survives database transactions and is bounded.
            for expected_count,expected_delay in ((2,20),(3,40),(4,80),(5,160),(6,320),(7,600),(7,600)):
                lease=uuid4()
                db.execute("UPDATE memory_engine_window_runs SET status='cleanup',retry_after_cleanup=true,lease_id=%s WHERE window_id=%s",(lease,retry_window))
                self.assertTrue(_finish_cleanup(db,retry_window,lease))
                count,delay=db.execute('''SELECT retry_count,extract(epoch FROM next_attempt-clock_timestamp())
                  FROM memory_engine_window_runs WHERE window_id=%s''',(retry_window,)).fetchone()
                self.assertEqual(count,expected_count)
                self.assertTrue(expected_delay-2 < delay <= expected_delay,(count,delay))
            from services.memory.operations_status import observe
            retries=observe(db,'quota-a')['window_retries']
            self.assertEqual((retries['waiting'],retries['max_retry_count']),(1,7))
            self.assertTrue(598 < retries['max_wait_seconds'] <= 600,retries)
            self.assertEqual(observe(db,'quota-b')['window_retries']['waiting'],0)
            engine.operation_result='completed'
            db.execute("UPDATE memory_engine_window_runs SET status='consolidated',next_attempt=clock_timestamp() WHERE window_id=%s",(retry_window,))
            engine.connect_timeout=True
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (retry_window,)).fetchone()[0],'consolidated')
            engine.connect_timeout=False
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(retry_window,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (retry_window,)).fetchone()[0],'summary_polling')
            # Completion is not sufficient evidence that a usable mental model
            # exists. Network failures retain the operation; an invalid model
            # is fenced and retried instead of becoming a permanent empty window.
            engine.summary_result=TimeoutError('temporary read failure')
            db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',(retry_window,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status,summary_operation FROM memory_engine_window_runs WHERE window_id=%s',
                                        (retry_window,)).fetchone(),('summary_polling','summary-operation'))
            engine.summary_result=ValueError('empty model')
            db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',(retry_window,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',
                                        (retry_window,)).fetchone(),('cleanup',True))
            engine.summary_result='valid summary'
            db.execute("UPDATE memory_engine_window_runs SET status='summary_polling',lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s",(retry_window,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (retry_window,)).fetchone()[0],'summarized')
            self.assertEqual(db.execute('SELECT retry_count FROM memory_engine_window_runs WHERE window_id=%s',
                                        (retry_window,)).fetchone()[0],0)
            # Lost or cooperatively cancelled operations at any polling stage
            # cannot authorize direct deletion or indefinite waiting.
            for stage in ('polling','consolidation_polling','summary_polling'):
                for result in ('not_found','cancelled'):
                    db.execute("UPDATE memory_engine_window_runs SET status=%s,consolidation_operation='probe',summary_operation='probe',lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s",(stage,retry_window))
                    engine.operation_result=result
                    engine.fence_quiescent=False
                    before=len(engine.cleaned)
                    self.assertTrue(run_window_once(db,engine))
                    self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(retry_window,)).fetchone()[0],'retiring')
                    self.assertEqual(len(engine.cleaned),before)
                    engine.fence_quiescent=True
                    db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',(retry_window,))
                    self.assertTrue(run_window_once(db,engine))
                    self.assertEqual(db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',(retry_window,)).fetchone(),('cleanup',True))
            # An unknown retain that was never acknowledged must also fence
            # when its window has since been revoked, rather than waiting forever.
            db.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=(
              SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
              WHERE m.window_id=%s LIMIT 1)''',(retry_window,))
            db.execute("UPDATE memory_engine_window_runs SET status='submitting',lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s",(retry_window,))
            engine.operation_result='not_found'
            engine.fence_quiescent=False
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(retry_window,)).fetchone()[0],'retiring')
            engine.fence_quiescent=True
            db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',(retry_window,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',(retry_window,)).fetchone(),('cleanup',False))
            db.execute('''UPDATE memory_event_sources SET revoked_at=NULL WHERE service_id=(
              SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
              WHERE m.window_id=%s LIMIT 1)''',(retry_window,))
            # Restore only the synthetic fixture to continue the earlier test.
            engine.operation_result='completed'
            engine.fence_quiescent=False
            db.execute("UPDATE memory_engine_window_runs SET status='summary_polling',summary_operation='summary-operation',lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s",(retry_window,))
            db.execute('''UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=(
              SELECT j.source_id FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
              WHERE m.window_id=%s LIMIT 1)''',(retry_window,))
            db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(retry_window,))
            self.assertTrue(run_window_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                        (retry_window,)).fetchone()[0],'cleanup')
