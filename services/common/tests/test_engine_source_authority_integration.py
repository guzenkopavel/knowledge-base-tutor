"""Source authorization for retained jobs and consolidation windows."""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import hashlib
import os
import unittest
from uuid import uuid4
from unittest.mock import patch

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.tests.engine_fixtures import pin_published, pin_retain
from services.memory.engine_queue import register_outbox, source_state
from services.memory.engine_windows import capture_window, window_current
from services.memory.engine_worker import run_once
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class EngineSourceAuthorityTest(unittest.TestCase):
    def test_embedding_binding_migration_preserves_existing_applications(self):
        import psycopg
        from pathlib import Path
        from services.common.migrate import ROOT
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            # Isolated pre-migration registry with independently configured
            # applications; use the actual upgrade SQL without touching the
            # shared test registry and roll the whole fixture back.
            db.execute('CREATE SCHEMA embedding_upgrade_test')
            db.execute('SET LOCAL search_path TO embedding_upgrade_test,public')
            db.execute('CREATE TABLE applications(app_id text PRIMARY KEY,config jsonb NOT NULL)')
            db.execute('''INSERT INTO applications VALUES
              ('a','{"embeddings":{"enabled":true,"model_revision":"old-a","dimensions":384}}'),
              ('b','{"embeddings":{"enabled":false,"model_revision":"old-b","dimensions":3}}'),
              ('c','{}')''')
            migration=(ROOT/'services/memory/migrations/0076_embedding_active_binding.sql').read_text()
            db.execute(migration,prepare=False)
            self.assertEqual(db.execute('''SELECT app_id,model_revision,dimensions
              FROM memory_embedding_active_binding ORDER BY app_id''').fetchall(),
              [('a','old-a',384),('b','old-b',3)])
            with self.assertRaises(psycopg.errors.CheckViolation), db.transaction():
                db.execute('''UPDATE applications SET config=jsonb_set(config,'{embeddings,model_revision}',
                  '"new"'::jsonb) WHERE app_id='a' ''')
            db.execute('''UPDATE applications SET config=jsonb_set(config,'{embeddings,enabled}','true')
              WHERE app_id='b' ''')
            db.execute('''UPDATE applications SET config='{"embeddings":{"enabled":true,
              "model_revision":"first-c","dimensions":7}}' WHERE app_id='c' ''')
            self.assertEqual(db.execute('''SELECT model_revision,dimensions FROM memory_embedding_active_binding
              WHERE app_id='c' ''').fetchone(),('first-c',7))
            db.rollback()

    def test_deferred_jobs_do_not_delay_other_applications(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps=('retain-deferred-a','retain-deferred-b')
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard'},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','event.write'],'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                    'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        for app in apps:
            headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'}
            opened=client.post('/v1/sessions',headers=headers,json={'client_session':'same',
                'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
            self.assertEqual(opened.status_code,200,opened.text)
            session=opened.json()
            inserted=client.post('/v1/sessions/'+session['session_id']+'/events',
                headers=headers | {'Idempotency-Key':'event'},json={'write_ref':session['write_ref'],
                'policy_epoch':session['stamp']['policy_epoch'],'branch_rev':session['stamp']['branch_rev'],
                'event':{'meta':{'event_id':'e','turn_id':'t','source_id':'s','source_rev':1,
                    'speaker':'u','role':'user','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),
                    'modality':'text'},'data':{'kind':'message','stage':'final_input','text':app}}})
            self.assertEqual(inserted.status_code,200,inserted.text)
        class Engine:
            submitted=[]
            def submit(self,bank,document,operation,text):
                self.submitted.append(text)
        engine=Engine()
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE app_id<>ALL(%s)",(list(apps),))
            db.execute('DELETE FROM memory_speaker_grants WHERE app_id=%s',(apps[0],))
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE app_id=%s",(apps[0],))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE app_id=%s',(apps[0],)).fetchone()[0],'skipped')
            self.assertTrue(run_once(db,engine))
            self.assertEqual(engine.submitted,[apps[1]])
            # The closed job is revisited without causing an idle sleep, then
            # moved into the future instead of being selected repeatedly.
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE app_id=%s',(apps[0],))
            self.assertTrue(run_once(db,engine))
            self.assertTrue(db.execute('SELECT next_attempt>clock_timestamp() FROM memory_engine_jobs WHERE app_id=%s',(apps[0],)).fetchone()[0])

    def test_retention_does_not_publish_after_grant_replacement(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app='retention-authority-replacement'
        contact={'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
            'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]}
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard'},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                'principal':'backend','permissions':['session.open','event.write'],'tenants':['studio']}})
            register_contact(db,contact)
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'}
        response=client.post('/v1/sessions',json={'client_session':'same','select':{'user':'u','persona':'p',
            'channel':'web','audience':'private'}},headers=headers)
        self.assertEqual(response.status_code,200,response.text)
        session=response.json()
        response=client.post('/v1/sessions/'+session['session_id']+'/events',headers=headers | {'Idempotency-Key':'event'},
            json={'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e','turn_id':'t',
                'source_id':'s','source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},'data':{'kind':'message',
                'stage':'final_input','text':'private'}}})
        self.assertEqual(response.status_code,200,response.text)
        class Engine:
            operations=[]
            documents=[]
            def submit(self,bank,document,operation,text):
                self.operations.append(operation)
                self.documents.append(document)
                if len(self.operations)==1:
                    with psycopg.connect(dsn) as operator:
                        operator.execute('DELETE FROM memory_speaker_grants WHERE app_id=%s',(app,))
                        register_contact(operator,contact)
            def operation(self,bank,operation):
                return 'completed'
            def retire_document(self,bank,document,operation):
                return True
            def delete(self,bank,document):
                pass
        engine=Engine()
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE app_id<>%s",(app,))
            self.assertTrue(run_once(db,engine))
            job,status=db.execute('SELECT job_id,status FROM memory_engine_jobs WHERE app_id=%s',(app,)).fetchone()
            self.assertEqual(status,'polling')
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(job,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'cleanup')
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'cleaned')
            # Rearm only after the original document has been fenced and deleted.
            run_once(db,engine)
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'ready')
            self.assertTrue(run_once(db,engine))
            self.assertNotEqual(engine.operations[0],engine.operations[1])
            self.assertNotEqual(engine.documents[0],engine.documents[1])
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(job,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0],'published')
            bank=db.execute('SELECT bank_id FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0]
            with db.transaction():
                window=capture_window(db,(app,'studio','u','p'),bank)
                self.assertTrue(window_current(db,window))
                # An older summary must not revive when the same source and
                # grants later point at a different retain incarnation.
                db.execute('UPDATE memory_engine_jobs SET operation_id=%s WHERE job_id=%s',(uuid4(),job))
                self.assertFalse(window_current(db,window))
                replacement=capture_window(db,(app,'studio','u','p'),bank)
                self.assertNotEqual(window,replacement)
                self.assertTrue(window_current(db,replacement))
            # A source skipped before any send becomes eligible again only
            # after the writer's grant is restored.
            response=client.post('/v1/sessions/'+session['session_id']+'/events',headers=headers | {'Idempotency-Key':'event-2'},
                json={'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                    'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e2','turn_id':'t2',
                    'source_id':'s2','source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},'data':{'kind':'message',
                    'stage':'final_input','text':'second private source'}}})
            self.assertEqual(response.status_code,200,response.text)
            while register_outbox(db):
                pass
            second=db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',
                              (response.json()['source']['id'],)).fetchone()[0]
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(second,))
            db.execute('DELETE FROM memory_speaker_grants WHERE app_id=%s',(app,))
            run_once(db,engine)
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(second,)).fetchone()[0],'skipped')
            register_contact(db,contact)
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(second,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(second,)).fetchone()[0],'ready')
            self.assertTrue(run_once(db,engine))
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(second,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(second,)).fetchone()[0],'published')

    def test_embedding_retries_after_grant_is_revoked_and_restored(self):
        import psycopg
        from services.memory.embedding_worker import run_once as run_embedding
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps=('embedding-authority-speaker','embedding-authority-scope','embedding-authority-scope-update')
        manifests={app:{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p',
            'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]} for app in apps}
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard',
                    'embeddings':{'enabled':True,'model_revision':'m','dimensions':3}},'tenants':['studio'],
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                        'permissions':['session.open','event.write'],'tenants':['studio']}})
                register_contact(db,manifests[app])
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        for app in apps:
            headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'}
            response=client.post('/v1/sessions',json={'client_session':'same','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}},headers=headers)
            self.assertEqual(response.status_code,200,response.text)
            session=response.json()
            response=client.post('/v1/sessions/'+session['session_id']+'/events',headers=headers | {'Idempotency-Key':'event'},
                json={'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                    'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e','turn_id':'t',
                    'source_id':'s','source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},'data':{'kind':'message',
                    'stage':'final_input','text':'hello '+app}}})
            self.assertEqual(response.status_code,200,response.text)
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            jobs={app:db.execute('SELECT job_id FROM memory_engine_jobs WHERE app_id=%s',(app,)).fetchone()[0] for app in apps}
            db.execute("UPDATE memory_embedding_tasks SET next_attempt=clock_timestamp()+interval '1 day'")
            for app in apps:
                db.execute("INSERT INTO memory_embedding_tasks(job_id,model_revision,dimensions) VALUES (%s,'m',3)",(jobs[app],))
            for app in apps:
                db.execute("UPDATE memory_embedding_tasks SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(jobs[app],))
                db.execute('UPDATE memory_embedding_tasks SET next_attempt=clock_timestamp() WHERE job_id=%s',(jobs[app],))
                class Provider:
                    calls=0
                    def embed(provider_self,text,model,dimensions):
                        provider_self.calls+=1
                        if provider_self.calls==1:
                            with psycopg.connect(dsn) as operator:
                                if app.endswith('scope-update'):
                                    # Isolate the scope generation: the speaker grant remains unchanged.
                                    operator.execute('UPDATE memory_scope_grants SET grant_generation=gen_random_uuid() WHERE app_id=%s',(app,))
                                else:
                                    table='memory_speaker_grants' if app.endswith('speaker') else 'memory_scope_grants'
                                    operator.execute('DELETE FROM '+table+' WHERE app_id=%s',(app,))
                                    register_contact(operator,manifests[app])
                        return [float(provider_self.calls),1.,0.]
                provider=Provider()
                with patch('services.memory.embedding_worker.register_outbox',return_value=0), \
                     patch('services.memory.embedding_worker.schedule',return_value=0):
                    self.assertTrue(run_embedding(db,provider))
                    self.assertEqual(db.execute('SELECT status FROM memory_embedding_tasks WHERE job_id=%s',(jobs[app],)).fetchone(),('ready',))
                    self.assertEqual(db.execute('SELECT count(*) FROM memory_source_embeddings WHERE job_id=%s',(jobs[app],)).fetchone()[0],0)
                    self.assertTrue(run_embedding(db,provider))
                self.assertEqual(provider.calls,2)
                self.assertEqual(db.execute('SELECT status FROM memory_embedding_tasks WHERE job_id=%s',(jobs[app],)).fetchone(),('done',))
                self.assertEqual(db.execute('SELECT embedding::text FROM memory_source_embeddings WHERE job_id=%s',(jobs[app],)).fetchone()[0],'[2,1,0]')
            # A task first observed while its author grant is absent used to
            # remain retired permanently even after the grant was restored.
            app=apps[0]
            db.execute('DELETE FROM memory_source_embeddings WHERE job_id=%s',(jobs[app],))
            db.execute("UPDATE memory_embedding_tasks SET status='ready',next_attempt=clock_timestamp() WHERE job_id=%s",(jobs[app],))
            db.execute('DELETE FROM memory_speaker_grants WHERE app_id=%s',(app,))
            class CountingProvider:
                calls=0
                def embed(provider_self,text,model,dimensions):
                    provider_self.calls+=1
                    return [1.,1.,0.]
            provider=CountingProvider()
            with patch('services.memory.embedding_worker.register_outbox',return_value=0), \
                 patch('services.memory.embedding_worker.schedule',return_value=0):
                self.assertTrue(run_embedding(db,provider))
                self.assertEqual(provider.calls,0)
                self.assertEqual(db.execute('SELECT status FROM memory_embedding_tasks WHERE job_id=%s',
                                            (jobs[app],)).fetchone(),('retired',))
                register_contact(db,manifests[app])
                db.execute('UPDATE memory_embedding_tasks SET next_attempt=clock_timestamp() WHERE job_id=%s',(jobs[app],))
                self.assertTrue(run_embedding(db,provider))
            self.assertEqual(provider.calls,1)
            self.assertEqual(db.execute('SELECT status FROM memory_embedding_tasks WHERE job_id=%s',
                                        (jobs[app],)).fetchone(),('done',))
            self.assertEqual(db.execute('SELECT embedding::text FROM memory_source_embeddings WHERE job_id=%s',
                                        (jobs[app],)).fetchone(),('[1,1,0]',))
            class OrderProvider:
                calls=[]
                def embed(provider_self,text,model,dimensions):
                    provider_self.calls.append(text)
                    return [1.,1.,0.]
            ordering=OrderProvider()
            db.execute("UPDATE memory_embedding_tasks SET status='retired',next_attempt=clock_timestamp()-interval '5 seconds' WHERE job_id=%s",(jobs[apps[0]],))
            db.execute("UPDATE memory_embedding_tasks SET status='ready',next_attempt=clock_timestamp() WHERE job_id=%s",(jobs[apps[1]],))
            with patch('services.memory.embedding_worker.register_outbox',return_value=0), \
                 patch('services.memory.embedding_worker.schedule',return_value=0):
                self.assertTrue(run_embedding(db,ordering))
                self.assertTrue(run_embedding(db,ordering))
                self.assertEqual(ordering.calls,['hello '+apps[1],'hello '+apps[0]])
                db.execute("UPDATE memory_embedding_tasks SET status='retired',next_attempt=clock_timestamp()-interval '31 seconds' WHERE job_id=%s",(jobs[apps[0]],))
                db.execute("UPDATE memory_embedding_tasks SET status='ready',next_attempt=clock_timestamp() WHERE job_id=%s",(jobs[apps[2]],))
                self.assertTrue(run_embedding(db,ordering))
                self.assertEqual(ordering.calls[-1],'hello '+apps[0])
            db.execute("UPDATE memory_embedding_tasks SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id=ANY(%s)",
                       (list(jobs.values()),))
            # Build a successor without changing the model used by readers.
            from services.memory.embedding_worker import _config, schedule
            from services.memory.embedding_coverage import coverage
            from services.memory.embedding_cutover import IncompleteCoverage, promote
            app=apps[0]
            db.execute('''UPDATE applications SET config_revision=config_revision+1,
              config=jsonb_set(config,'{embeddings,staged}',%s::jsonb) WHERE app_id=%s''',
              ('{"model_revision":"m-next","dimensions":3,"min_similarity":0.7}',app))
            with self.assertRaises(psycopg.errors.CheckViolation):
                db.execute('''UPDATE applications SET config=jsonb_set(config,'{embeddings,model_revision}',
                  '"bypass"'::jsonb) WHERE app_id=%s''',(app,))
            saved=db.execute('SELECT config FROM applications WHERE app_id=%s',(app,)).fetchone()[0]
            db.execute("UPDATE applications SET config=config-'embeddings' WHERE app_id=%s",(app,))
            import json
            bypass=saved | {'embeddings':saved['embeddings'] | {'model_revision':'bypass'}}
            with self.assertRaises(psycopg.errors.CheckViolation):
                db.execute('UPDATE applications SET config=%s::jsonb WHERE app_id=%s',(json.dumps(bypass),app))
            db.execute('UPDATE applications SET config=%s::jsonb WHERE app_id=%s',(json.dumps(saved),app))
            schedule(db,limit=1000)
            self.assertEqual(db.execute('''SELECT status FROM memory_embedding_tasks
              WHERE job_id=%s AND model_revision='m-next' ''',(jobs[app],)).fetchone(),('ready',))
            before = coverage(db,app)
            self.assertEqual((before['eligible'],before['indexed'],before['missing'],before['unresolved']),
                             (1,0,1,0))
            self.assertFalse(before['complete_at_observation'])
            with self.assertRaises(IncompleteCoverage):
                promote(db,app,before['config_revision'])
            config=db.execute('SELECT config FROM applications WHERE app_id=%s',(app,)).fetchone()[0]
            self.assertEqual(_config(config),('m',3))
            db.execute("UPDATE memory_embedding_tasks SET next_attempt=clock_timestamp()+interval '1 day' WHERE model_revision<>'m-next'")
            models=[]
            class StagedProvider:
                def embed(provider_self,text,model,dimensions):
                    models.append(model)
                    return [0.,1.,1.]
            with patch('services.memory.embedding_worker.register_outbox',return_value=0), \
                 patch('services.memory.embedding_worker.schedule',return_value=0):
                self.assertTrue(run_embedding(db,StagedProvider()))
            self.assertEqual(models,['m-next'])
            self.assertEqual(db.execute('''SELECT model_revision FROM memory_source_embeddings
              WHERE job_id=%s ORDER BY model_revision''',(jobs[app],)).fetchall(),[('m',),('m-next',)])
            complete = coverage(db,app)
            self.assertEqual((complete['eligible'],complete['indexed'],complete['missing'],complete['unresolved']),
                             (1,1,0,0))
            self.assertTrue(complete['complete_at_observation'])
            with self.assertRaises(ValueError):
                promote(db,app,complete['config_revision']+1)
            switched=promote(db,app,complete['config_revision'])
            config=db.execute('SELECT config FROM applications WHERE app_id=%s',(app,)).fetchone()[0]
            self.assertEqual((_config(config),config['embeddings']['min_similarity']),(('m-next',3),0.7))
            self.assertEqual(db.execute('SELECT config_revision FROM applications WHERE app_id=%s',(apps[1],)).fetchone()[0],1)
            reverted=promote(db,app,switched['config_revision'])
            config=db.execute('SELECT config FROM applications WHERE app_id=%s',(app,)).fetchone()[0]
            self.assertEqual(_config(config),('m',3))
            self.assertNotIn('min_similarity',config['embeddings'])
            self.assertEqual(config['embeddings']['staged']['min_similarity'],0.7)
            self.assertEqual(reverted['active']['model_revision'],'m')
            with psycopg.connect(dsn) as writer, ThreadPoolExecutor(max_workers=1) as pool:
                writer.execute('SELECT 1 FROM applications WHERE app_id=%s FOR SHARE',(app,))
                writer.execute('DELETE FROM memory_speaker_grants WHERE app_id=%s',(app,))
                def pending_grant_switch():
                    with psycopg.connect(dsn,autocommit=True) as operator:
                        return promote(operator,app,reverted['config_revision'])
                future=pool.submit(pending_grant_switch)
                with self.assertRaises(TimeoutError):
                    future.result(timeout=0.2)
                writer.commit()
                with self.assertRaises(IncompleteCoverage) as rejected:
                    future.result(timeout=5)
                self.assertEqual(rejected.exception.report['unresolved'],1)
            unresolved = coverage(db,app)
            self.assertEqual(unresolved['unresolved'],1)
            self.assertFalse(unresolved['complete_at_observation'])
            register_contact(db,manifests[app])
            headers={'Authorization':'Bearer '+app,'Idempotency-Key':'open'}
            opened=client.post('/v1/sessions',json={'client_session':'same','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}},headers=headers).json()
            from services.common.identity import Identity
            from services.memory.events import append_event
            identity=Identity(app,'backend',frozenset({'studio'}),frozenset({'session.open','event.write'}),
                              reverted['config_revision'],config,hashlib.sha256(app.encode()).digest())
            envelope={'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],
                'branch_rev':opened['stamp']['branch_rev'],'event':{'meta':{'event_id':'e2','turn_id':'t2',
                'source_id':'s2','source_rev':1,'speaker':'u','role':'user','origin':'conversation',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},'data':{'kind':'message',
                'stage':'final_input','text':'new source'}}}
            # Hold an actual append uncommitted while cutover waits for its app
            # lock, then commit and demand that the source is counted.
            with psycopg.connect(dsn) as writer, ThreadPoolExecutor(max_workers=1) as pool:
                writer.execute('SELECT 1 FROM applications WHERE app_id=%s FOR SHARE',(app,))
                append_event(writer,identity,opened['session_id'],envelope,'event-2')
                def pending_switch():
                    with psycopg.connect(dsn,autocommit=True) as operator:
                        return promote(operator,app,reverted['config_revision'])
                future=pool.submit(pending_switch)
                with self.assertRaises(TimeoutError):
                    future.result(timeout=0.2)
                writer.commit()
                with self.assertRaises(IncompleteCoverage) as rejected:
                    future.result(timeout=5)
                self.assertEqual(rejected.exception.report['unresolved'],1)
            unregistered=coverage(db,app)
            self.assertEqual((unregistered['indexed'],unregistered['unresolved']),(1,1))
            self.assertFalse(unregistered['complete_at_observation'])
            while register_outbox(db):
                pass
            missing=coverage(db,app)
            self.assertEqual((missing['indexed'],missing['missing'],missing['unresolved']),(1,1,0))
            # A concurrent app lock prevents switching; after release, the
            # incomplete current index still prevents the switch.
            with psycopg.connect(dsn) as writer, ThreadPoolExecutor(max_workers=1) as pool:
                writer.execute('SELECT 1 FROM applications WHERE app_id=%s FOR SHARE',(app,))
                def switch_while_locked():
                    with psycopg.connect(dsn,autocommit=True) as operator:
                        return promote(operator,app,reverted['config_revision'])
                future=pool.submit(switch_while_locked)
                with self.assertRaises(TimeoutError):
                    future.result(timeout=0.2)
                writer.commit()
                with self.assertRaises(IncompleteCoverage) as rejected:
                    future.result(timeout=5)
                self.assertEqual(rejected.exception.report['missing'],1)
            db.execute("DELETE FROM memory_source_embeddings WHERE job_id=%s AND model_revision='m-next'",(jobs[app],))
            db.execute("UPDATE memory_embedding_tasks SET status='ready' WHERE job_id=%s AND model_revision='m-next'",(jobs[app],))
            class RemovedProvider:
                def embed(provider_self,text,model,dimensions):
                    with psycopg.connect(dsn) as operator:
                        operator.execute('''UPDATE applications SET config_revision=config_revision+1,
                          config=jsonb_set(config,'{embeddings}',(config->'embeddings')-'staged') WHERE app_id=%s''',(app,))
                    return [0.,1.,1.]
            with patch('services.memory.embedding_worker.register_outbox',return_value=0), \
                 patch('services.memory.embedding_worker.schedule',return_value=0):
                self.assertTrue(run_embedding(db,RemovedProvider()))
            self.assertEqual(db.execute('''SELECT count(*) FROM memory_source_embeddings
              WHERE job_id=%s AND model_revision='m-next' ''',(jobs[app],)).fetchone()[0],0)
            # Do not let this fixture's newly registered source compete for
            # unrelated tests' global embedding worker on the shared database.
            db.execute('''UPDATE applications SET config_revision=config_revision+1,
              config=jsonb_set(config,'{embeddings,enabled}','false'::jsonb) WHERE app_id=%s''',(app,))

    def test_speaker_revocation_closes_jobs_and_windows(self):
        import psycopg
        dsn=f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps=('engine-authority-a','engine-authority-b')
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'config':{'memory_mode':'standard'},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','event.write','memory.write_explicit'],
                    'tenants':['studio']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                    'persona':'p','relation':'r','channel':'web','audience':'private',
                    'speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        def post(app,path,body,key):
            result=client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+app,'Idempotency-Key':key})
            self.assertEqual(result.status_code,200,result.text)
            return result.json()
        sources={}
        for app in apps:
            session=post(app,'sessions',{'client_session':'same','select':{'user':'u','persona':'p',
                'channel':'web','audience':'private'}},'open')
            path='sessions/'+session['session_id']
            at=datetime.now(timezone.utc).isoformat()
            event=post(app,path+'/events',{'write_ref':session['write_ref'],
                'policy_epoch':session['stamp']['policy_epoch'],'branch_rev':session['stamp']['branch_rev'],
                'event':{'meta':{'event_id':'same','turn_id':'turn','source_id':'same','source_rev':1,
                    'speaker':'u','role':'user','origin':'conversation','at':at,'modality':'text'},
                    'data':{'kind':'message','stage':'final_input','text':'source '+app}}},'event')
            inline=post(app,path+'/commands',{'op':'remember','area':'relation','write_ref':session['write_ref'],
                'fact':{'field':'symbol','kind':'stated_fact','value':app},'basis':{'inline':{
                    'id':'inline','rev':1,'speaker':'u','origin':'form','at':at,'modality':'text',
                    'text':'inline '+app}}},'remember')
            sources[app]=(event['source']['id'],inline['source']['id'])
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            jobs={app:db.execute('''SELECT job_id,source_id,bank_id FROM memory_engine_jobs
              WHERE app_id=%s ORDER BY created_at,job_id''',(app,)).fetchall() for app in apps}
            self.assertTrue(all(len(items)==2 for items in jobs.values()))
            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=ANY(%s)",(list(apps),))
            pin_published(db)
            windows={}
            with db.transaction():
                for app in apps:
                    windows[app]=capture_window(db,(app,'studio','u','p'),jobs[app][0][2])
                    self.assertTrue(window_current(db,windows[app]))
                # Both the contact scope and the speaker authority remain
                # locked through the source decision, not just checked once.
                with psycopg.connect(dsn) as rival:
                    rival.execute("SET LOCAL lock_timeout='200ms'")
                    with self.assertRaises(psycopg.errors.LockNotAvailable):
                        rival.execute("DELETE FROM memory_speaker_grants WHERE app_id=%s",(apps[0],))
                with psycopg.connect(dsn) as rival:
                    rival.execute("SET LOCAL lock_timeout='200ms'")
                    with self.assertRaises(psycopg.errors.LockNotAvailable):
                        rival.execute("DELETE FROM memory_scope_grants WHERE app_id=%s",(apps[0],))
            db.execute("DELETE FROM memory_speaker_grants WHERE app_id=%s",(apps[0],))
            with db.transaction():
                for job,_,_ in jobs[apps[0]]:
                    self.assertEqual(source_state(db,job)[0],'retired')
                for job,_,_ in jobs[apps[1]]:
                    self.assertEqual(source_state(db,job)[0],'eligible')
                self.assertFalse(window_current(db,windows[apps[0]]))
                self.assertTrue(window_current(db,windows[apps[1]]))
            class Engine:
                cleaned=[]
                polled=[]
                fenced=[]
                def operation(self,bank,operation):
                    self.polled.append(operation)
                    return 'completed'
                def retire_document(self,bank,document,operation):
                    self.fenced.append(operation)
                    return True
                def delete(self,bank,document): self.cleaned.append((bank,document))
            engine=Engine()
            operations=[uuid4(),uuid4()]
            for (job,_,_),operation in zip(jobs[apps[0]],operations):
                db.execute('UPDATE memory_engine_jobs SET operation_id=%s WHERE job_id=%s',(operation,job))
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE app_id<>%s",(apps[0],))
            # One previously started retain completes after the revocation;
            # the other document was already published when it happened.
            db.execute("UPDATE memory_engine_jobs SET status='polling',policy_epoch=1 WHERE job_id=%s",(jobs[apps[0]][0][0],))
            for _ in range(3):
                self.assertTrue(run_once(db,engine))
            self.assertEqual(len(engine.cleaned),2)
            self.assertEqual(engine.polled,[operations[0]])
            self.assertCountEqual(engine.fenced,operations)
            self.assertEqual(db.execute("SELECT count(*) FROM memory_engine_jobs WHERE app_id=%s AND status='cleaned'",(apps[0],)).fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM memory_engine_jobs WHERE app_id=%s AND status='published'",(apps[1],)).fetchone()[0],2)
            # A re-created grant must not make an old immutable window current.
            db.execute('DELETE FROM memory_speaker_grants WHERE app_id=%s',(apps[1],))
            register_contact(db,{'app_id':apps[1],'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'}]})
            with db.transaction():
                self.assertFalse(window_current(db,windows[apps[1]]))
                self.assertIsNone(capture_window(db,(apps[1],'studio','u','p'),jobs[apps[1]][0][2]))
                # Stand in for fenced cleanup and a new, completed retain.
                for job,_,_ in jobs[apps[1]]:
                    db.execute('UPDATE memory_engine_jobs SET operation_id=%s WHERE job_id=%s',(uuid4(),job))
                    pin_retain(db,job)
                replacement=capture_window(db,(apps[1],'studio','u','p'),jobs[apps[1]][0][2])
                self.assertNotEqual(replacement,windows[apps[1]])
                self.assertTrue(window_current(db,replacement))
                # Simulate a pre-0069 manifest, whose authority is unknowable.
                db.execute('UPDATE memory_engine_window_members SET scope_grant_generation=NULL WHERE window_id=%s',(replacement,))
                self.assertFalse(window_current(db,replacement))


if __name__ == '__main__':
    unittest.main()
