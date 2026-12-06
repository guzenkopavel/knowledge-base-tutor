"""Exercise extraction with separate databases and real Memory/Profile HTTP."""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import requests
import uvicorn

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.tests.engine_fixtures import pin_published
from services.common.register_subject import register_subject
from services.memory.engine_queue import register_outbox
from services.memory.engine_window_worker import enqueue_window
from services.memory.engine_windows import capture_window
from services.memory.profile_mutation_client import MutationUnavailable
from services.memory.register_contact import register_contact
from services.user_profile.publish_dictionary import publish_dictionary


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ExtractionWorkerIntegrationTest(unittest.TestCase):
    def test_all_revoked_window_fences_late_delivery_over_http(self):
        import psycopg
        from services.memory.engine_window_worker import _queue_recovery, recover_window
        from services.memory.profile_evidence import issue
        from services.memory.profile_recovery_reconcile import run_once as reconcile

        port=os.environ['TEST_PG_PORT']
        md=f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        pd=f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        apps=('extract-empty-http-a','extract-empty-http-b')
        definition={'field':'music.instrument','value_type':'string','allowed_values':[],
                    'purpose':'fact','action_axis':None,'accept_hypothesis':True}
        with psycopg.connect(md) as db:
            migrate(db,'memory')
            for app in apps:
                credential={'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                            'tenants':['studio']}
                register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
                    'config':{'memory_mode':'standard','profile_integration':True,
                      'profile_evidence':{'enabled':True},'profile_extraction':{'enabled':True},
                      'consolidation':{'enabled':True,'threshold':1,'window_size':1,'interval_seconds':60}},
                    'credential':credential | {'permissions':['session.open','event.write','owner.manage','profile.evidence']}})
                register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                    'persona':'p','relation':'r','channel':'web','audience':'private',
                    'speakers':[{'role':'user','id':'u'}]})
        with psycopg.connect(pd) as db:
            migrate(db,'user-profile')
            for app in apps:
                register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],'config':{},
                    'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),'principal':'backend',
                      'tenants':['studio'],'permissions':['profile.write','profile.manage','profile.delegate',
                                                         'profile.dictionary','memory.invalidate']}})
                register_subject(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
                publish_dictionary(db,{'app_id':app,'expected_revision':1,'fields':[definition]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':md}):
            memory=create_app()
        with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':pd}):
            profile=create_app()
        servers=[]
        try:
            for application in (memory,profile):
                sock=socket.socket(); sock.bind(('127.0.0.1',0)); sock.listen(10)
                server=uvicorn.Server(uvicorn.Config(application,log_level='error'))
                thread=Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True); thread.start()
                servers.append((server,thread,sock))
            for server,_,_ in servers:
                for _ in range(100):
                    if server.started: break
                    time.sleep(.02)
                self.assertTrue(server.started)
            with tempfile.TemporaryDirectory() as tmp:
                routes=Path(tmp)/'routes.json'; routes.write_text(json.dumps({a:{'studio':a} for a in apps}))
                memory_url=f'http://127.0.0.1:{servers[0][2].getsockname()[1]}'
                profile_url=f'http://127.0.0.1:{servers[1][2].getsockname()[1]}'
                env={'MEMORY_API_URL':memory_url,'USER_PROFILE_API_URL':profile_url,
                     'PROFILE_MEMORY_ROUTES_FILE':str(routes),'MEMORY_PROFILE_ROUTES_FILE':str(routes)}
                with patch.dict(os.environ,env):
                    app=apps[0]; headers={'Authorization':'Bearer '+app}
                    opened=requests.post(memory_url+'/v1/sessions',headers=headers | {'Idempotency-Key':'open'},
                        json={'client_session':'c','select':{'user':'u','persona':'p','channel':'web','audience':'private'}},timeout=10)
                    self.assertEqual(opened.status_code,200,opened.text)
                    session=opened.json()
                    event=requests.post(memory_url+'/v1/sessions/'+session['session_id']+'/events',
                        headers=headers | {'Idempotency-Key':'source'},json={
                        'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                        'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e','turn_id':'t',
                        'source_id':'s','source_rev':1,'role':'user','speaker':'u','origin':'conversation',
                        'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                        'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}},timeout=10)
                    self.assertEqual(event.status_code,200,event.text)
                    source=event.json()['source']; fact={'field':'music.instrument','value':'альте','kind':'hypothesis'}
                    with psycopg.connect(md,autocommit=True) as db:
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s",(app,))
                        pin_published(db)
                        bank=db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s',(source['id'],)).fetchone()[0]
                        with db.transaction():
                            window=capture_window(db,(app,'studio','u','p'),bank,limit=1,minimum=1)
                            self.assertTrue(enqueue_window(db,window))
                            db.execute("UPDATE memory_engine_window_runs SET status='skipped' WHERE window_id=%s",(window,))
                            db.execute('''INSERT INTO memory_profile_extraction_jobs
                              (window_id,status,owner_version,dictionary_revision,config_revision,snapshot_bank)
                              SELECT window_id,'retired',0,2,1,snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s''',(window,))
                            proof=issue(db,app,'studio','u',source['id'],1,fact,{})['proof']
                            db.execute('''INSERT INTO memory_profile_extraction_items
                              (window_id,ordinal,source_id,source_revision,field,start_offset,end_offset,proof_id,
                               owner_key,owner_version,owner_protocol) VALUES
                              (%s,0,%s,1,'music.instrument',11,16,%s,'empty-delayed-intent',0,'extract-v1')''',
                              (window,source['id'],proof))
                        forgotten=requests.post(memory_url+'/v1/sessions/'+session['session_id']+'/commands',
                            headers=headers | {'Idempotency-Key':'forget'},json={'op':'forget','area':'relation',
                            'if_version':event.json()['stamp']['version'],'target':{'source':source}},timeout=10)
                        self.assertEqual(forgotten.status_code,200,forgotten.text)
                        db.execute("UPDATE memory_engine_window_recovery SET next_attempt=clock_timestamp()+interval '1 day'")
                        db.execute("UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp()+interval '1 day'")
                        _queue_recovery(db,window)
                        self.assertTrue(recover_window(db))
                        self.assertEqual(db.execute('SELECT origin_window_id FROM memory_profile_recovery_pending WHERE window_id=%s',
                                                    (window,)).fetchone(),(window,))
                        with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                            db.execute('UPDATE applications SET config_revision=2 WHERE app_id=%s',(app,))
                        self.assertTrue(reconcile(db)); self.assertTrue(reconcile(db))
                        self.assertEqual(db.execute('SELECT fenced FROM memory_profile_extraction_items WHERE window_id=%s',
                                                    (window,)).fetchone(),(True,))
                        with psycopg.connect(pd) as owner:
                            fences=owner.execute('''SELECT app_id FROM user_profile_extraction_fences
                              WHERE intention_key='empty-delayed-intent' ORDER BY app_id''').fetchall()
                            self.assertEqual(fences,[(app,)])
                        self.assertIsNone(db.execute('SELECT 1 FROM memory_profile_recovery_pending WHERE window_id=%s',
                                                     (window,)).fetchone())
                        db.execute('''UPDATE applications SET config_revision=2,
                          config=jsonb_set(config,'{profile_extraction,extractor}','"memobase"') WHERE app_id=%s''',(app,))
                        self.assertEqual(db.execute('SELECT config_revision FROM applications WHERE app_id=%s',(apps[1],)).fetchone(),(1,))
                        internal=profile_url+'/v1/internal/users/u/extracted-claims'
                        internal_headers=headers | {'Idempotency-Key':'empty-delayed-intent','X-Expected-App':app,
                          'X-Expected-Tenant':'studio','X-Profile-Delegation':'extract-v1'}
                        delayed=requests.post(internal,headers=internal_headers,json={'expected_profile_version':0,
                          'input':{'fact':fact,'basis':{'type':'memory','proofs':[proof]}}},timeout=10)
                        self.assertEqual(delayed.status_code,422,delayed.text)
                        db.execute('''UPDATE applications SET config_revision=3,
                          config=jsonb_set(config,'{profile_extraction,extractor}','"hindsight"') WHERE app_id=%s''',(app,))
                        delayed_again=requests.post(internal,headers=internal_headers,json={'expected_profile_version':0,
                          'input':{'fact':fact,'basis':{'type':'memory','proofs':[proof]}}},timeout=10)
                        self.assertEqual(delayed_again.status_code,422,delayed_again.text)
                        self.assertEqual(db.execute('SELECT config_revision FROM applications WHERE app_id=%s',(apps[1],)).fetchone(),(1,))
                        for candidate in apps:
                            claims=requests.get(profile_url+'/v1/users/u/claims',
                                headers={'Authorization':'Bearer '+candidate},timeout=10)
                            self.assertEqual(claims.status_code,200,claims.text)
                            self.assertEqual(claims.json()['items'],[])
                            self.assertEqual(claims.json()['profile_version'],0)
        finally:
            for server,thread,sock in servers:
                server.should_exit=True; thread.join(timeout=5); sock.close()

    def test_durable_delivery_and_correction_barrier(self):
        import psycopg
        import services.memory.profile_extraction_worker as worker
        port = os.environ['TEST_PG_PORT']
        md = f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        pd = f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        apps = ('extract-worker-a', 'extract-worker-b')
        real_control = os.environ.get('TEST_PROFILE_CONTROL_REAL') == '1'
        use_control = os.environ.get('TEST_PROFILE_CONTROL') == '1' or real_control
        if use_control:
            if real_control:
                from services.memory.memobase_bridge import extract as real_extract
                provision=subprocess.run(['docker','exec','-e','MEMOBASE_CONTROL_DB_PASSWORD=test-control',
                    os.environ['TEST_PG_CONTAINER'],'sh','/tmp/provision-memobase-control.sh'],
                    capture_output=True,text=True)
                self.assertEqual(provision.returncode,0,provision.stderr)
                calls=[]
                class Handler(BaseHTTPRequestHandler):
                    def do_POST(self):
                        calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                        content='User plays viola.' if len(calls)%2 else '- hobby::music::plays viola'
                        body=json.dumps({'id':'test','object':'chat.completion','created':1,'model':'test',
                            'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':content}}],
                            'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15,
                                     'prompt_tokens_details':{'cached_tokens':0}}}).encode()
                        self.send_response(200)
                        self.send_header('Content-Type','application/json')
                        self.send_header('Content-Length',str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    def log_message(self,*args): pass
                model=ThreadingHTTPServer(('127.0.0.1',0),Handler)
                model_thread=Thread(target=model.serve_forever,daemon=True)
                model_thread.start()
                self.addCleanup(model.server_close)
                self.addCleanup(model_thread.join,5)
                self.addCleanup(model.shutdown)
                control_env=patch.dict(os.environ,{
                    'MEMOBASE_CONTROL_PYTHON':os.environ['TEST_MEMOBASE_PYTHON'],
                    'MEMOBASE_CONTROL_PYTHONPATH':os.environ['TEST_MEMOBASE_PYTHONPATH'],
                    'MEMOBASE_CONTROL_DATABASE_URL':f'postgresql://companion_memobase_control:test-control@127.0.0.1:{port}/companion_memobase_control',
                    'MEMOBASE_CONTROL_REDIS_URL':'redis://127.0.0.1:6379',
                    'MEMOBASE_LLM_API_KEY':'test-key',
                    'MEMOBASE_LLM_BASE_URL':f'http://127.0.0.1:{model.server_port}/v1',
                    'MEMOBASE_BEST_LLM_MODEL':'test','MEMOBASE_SUMMARY_LLM_MODEL':'test'})
                control_env.start()
                self.addCleanup(control_env.stop)
            used_real=[]
            def hints(sources, **kwargs):
                if real_control and not used_real:
                    used_real.append(True)
                    return real_extract(sources,**kwargs)
                return [{'source':s['id'],'memo':'plays viola','topic':'hobby','sub_topic':'music'} for s in sources]
            control=patch('services.memory.memobase_bridge.extract',side_effect=hints)
            control_mock=control.start()
            self.addCleanup(control.stop)
        definition = {'field': 'music.instrument', 'value_type': 'string', 'allowed_values': [],
                      'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': True}
        with psycopg.connect(md) as db:
            migrate(db, 'memory')
            # Other integration fixtures share the disposable database.
            db.execute("UPDATE applications SET config=jsonb_set(config,'{profile_extraction,enabled}','false') "
                       "WHERE app_id IN ('extraction-window-a','extraction-window-b')")
            for app in apps:
                cred = {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                        'tenants': ['studio']}
                register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
                    'config': {'memory_mode': 'standard', 'profile_integration': True, 'max_jobs': 1,
                               'profile_evidence': {'enabled': True}, 'profile_extraction': {'enabled': True,
                                   'extractor': 'memobase' if use_control and app==apps[0] else 'hindsight'}},
                    'credential': cred | {'permissions': ['session.open', 'event.write', 'owner.manage', 'profile.evidence']}})
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                    'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': 'u'}]})
        with psycopg.connect(pd) as db:
            migrate(db, 'user-profile')
            for app in apps:
                register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'], 'config': {},
                    'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(), 'principal': 'backend',
                        'tenants': ['studio'], 'permissions': ['profile.write', 'profile.manage', 'profile.delegate',
                                                              'profile.dictionary', 'profile.erase', 'memory.invalidate']}})
                register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u'})
                publish_dictionary(db, {'app_id': app, 'expected_revision': 1, 'fields': [definition]})
            register(db, {'app_id':apps[0], 'config_revision':1, 'tenants':['studio'], 'config':{},
                'credential':{'sha256':hashlib.sha256(b'extract-rotated-principal').hexdigest(),
                    'principal':'alternate','tenants':['studio'],'permissions':['profile.write','profile.delegate']}})
            register_subject(db, {'app_id':apps[0], 'tenant':'studio','principal':'alternate','user':'u'})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': md}):
            memory = create_app()
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'user-profile', 'DATABASE_URL': pd}):
            profile = create_app()
        client = TestClient(memory)
        servers = []
        try:
            for application in (memory, profile):
                sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(10)
                server = uvicorn.Server(uvicorn.Config(application, log_level='error'))
                thread = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True); thread.start()
                servers.append((server, thread, sock))
            for server, _, _ in servers:
                for _ in range(100):
                    if server.started: break
                    time.sleep(.02)
                self.assertTrue(server.started)
            with tempfile.TemporaryDirectory() as tmp:
                routes = Path(tmp) / 'routes.json'; routes.write_text(json.dumps({a: {'studio': a} for a in apps}))
                env = {'MEMORY_API_URL': f'http://127.0.0.1:{servers[0][2].getsockname()[1]}',
                       'USER_PROFILE_API_URL': f'http://127.0.0.1:{servers[1][2].getsockname()[1]}',
                       'PROFILE_MEMORY_ROUTES_FILE': str(routes), 'MEMORY_PROFILE_ROUTES_FILE': str(routes)}
                with patch.dict(os.environ, env):
                    sessions, initial_sources = {}, {}
                    for app in apps:
                        h = {'Authorization': 'Bearer ' + app}
                        opened = client.post('/v1/sessions', headers=h | {'Idempotency-Key': 'open'}, json={
                            'client_session': 'c', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}})
                        self.assertEqual(opened.status_code, 200, opened.text)
                        session = opened.json()
                        sessions[app] = session
                        event = client.post('/v1/sessions/' + session['session_id'] + '/events',
                            headers=h | {'Idempotency-Key': 'event'}, json={
                            'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e',
                            'turn_id': 't', 'source_id': 's', 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                            'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}})
                        self.assertEqual(event.status_code, 200, event.text)
                        initial_sources[app] = [event.json()['source']]
                        if app == apps[0]:
                            duplicate = client.post('/v1/sessions/' + session['session_id'] + '/events',
                                headers=h | {'Idempotency-Key': 'event-independent'}, json={
                                'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                                'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'independent',
                                'turn_id': 't-independent', 'source_id': 's-independent', 'source_rev': 1,
                                'role': 'user', 'speaker': 'u', 'origin': 'conversation',
                                'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                                'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}})
                            self.assertEqual(duplicate.status_code,200,duplicate.text)
                            initial_sources[app].append(duplicate.json()['source'])
                    class Engine:
                        def profile_proposals(self, bank, sources, fields, *, hints=None):
                            return [{'source': source['id'], 'field': 'music.instrument', 'value': 'альте'}
                                    for source in sources]
                        def verify_profile_hint_alignment(self,bank,sources,proposals,hints):
                            return set(range(len(proposals)))
                        def verify_profile_hypotheses(self,bank,sources,proposals): return set(range(len(proposals)))
                    with psycopg.connect(md, autocommit=True) as db:
                        while register_outbox(db): pass
                        windows = {}
                        for app in apps:
                            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s", (app,))
                            pin_published(db)
                            bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE app_id=%s', (app,)).fetchone()[0]
                            with db.transaction():
                                window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
                                enqueue_window(db, window)
                                db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (window,))
                            windows[app] = window
                        self.assertTrue(worker.schedule(db))
                        db.execute("UPDATE memory_engine_jobs SET status='submitting' WHERE app_id=%s", (apps[0],))
                        self.assertIsNone(worker._claim(db))
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s", (apps[0],))
                        pin_published(db)
                        claimed = worker._claim(db)
                        self.assertEqual(claimed[0], windows[apps[0]])
                        due = db.execute('SELECT job_id,next_attempt FROM memory_engine_jobs').fetchall()
                        db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day'")
                        db.execute("UPDATE memory_engine_jobs SET status='ready',next_attempt=clock_timestamp() WHERE app_id=%s", (apps[0],))
                        from services.memory.engine_worker import _claim as claim_engine
                        self.assertIsNone(claim_engine(db))
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s", (apps[0],))
                        pin_published(db)
                        with db.cursor() as cursor:
                            cursor.executemany('UPDATE memory_engine_jobs SET next_attempt=%s WHERE job_id=%s',
                                               [(when, job) for job, when in due])
                        # Switching a pinned job must fail before its result is
                        # stranded; a neighbouring app can switch separately.
                        with self.assertRaisesRegex(RuntimeError,'rollback probe'), db.transaction():
                            db.execute('''UPDATE memory_profile_extraction_jobs SET config_revision=1,
                              owner_version=0,dictionary_revision=2,snapshot_bank=%s WHERE window_id=%s''',
                              (db.execute('SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',
                                          (claimed[0],)).fetchone()[0],claimed[0]))
                            for state in ('ready','extracting','delivering','retired'):
                                db.execute('UPDATE memory_profile_extraction_jobs SET status=%s WHERE window_id=%s',
                                           (state,claimed[0]))
                                with self.subTest(state=state), self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState), db.transaction():
                                    db.execute('''UPDATE applications SET config_revision=2,
                                      config=jsonb_set(config,'{profile_extraction,extractor}',%s::jsonb) WHERE app_id=%s''',
                                      (json.dumps('hindsight' if use_control else 'memobase'),apps[0]))
                                self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                            (claimed[0],)).fetchone()[0],state)
                                with self.subTest(config_change=state), self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState), db.transaction():
                                    db.execute('''UPDATE applications SET config_revision=2,
                                      config=jsonb_set(config,'{max_jobs}','2'::jsonb) WHERE app_id=%s''',(apps[0],))
                            # The operator entry point must roll back the whole
                            # registration, including the new credential, if a
                            # pinned extraction blocks a change of extractor.
                            old_config = db.execute('SELECT config FROM applications WHERE app_id=%s',
                                                    (apps[0],)).fetchone()[0]
                            new_config = old_config | {'profile_extraction': old_config['profile_extraction'] |
                                {'extractor': 'hindsight' if use_control else 'memobase'}}
                            digest = hashlib.sha256(b'extraction-switch-new-credential').hexdigest()
                            with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState):
                                register(db, {'app_id': apps[0], 'config_revision': 2, 'config': new_config,
                                    'tenants': ['studio'], 'credential': {'sha256': digest, 'principal': 'backend',
                                    'permissions': ['session.open'], 'tenants': ['studio']}})
                            self.assertEqual(db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                                        (apps[0],)).fetchone(), (1, old_config))
                            self.assertIsNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',
                                                         (bytes.fromhex(digest),)).fetchone())
                            # Disabling extraction remains possible immediately.
                            db.execute('''UPDATE applications SET config_revision=2,
                              config=jsonb_set(config,'{profile_extraction,enabled}','false'::jsonb)
                              WHERE app_id=%s''',(apps[0],))
                            db.execute("UPDATE memory_profile_extraction_jobs SET status='ready',lease_id=NULL,lease_until=NULL WHERE window_id=%s",
                                       (claimed[0],))
                            self.assertIsNone(worker._claim(db))
                            db.execute('''UPDATE applications SET config_revision=3,
                              config=jsonb_set(config,'{profile_extraction,enabled}','true'::jsonb)
                              WHERE app_id=%s''',(apps[0],))
                            resumed=worker._claim(db)
                            self.assertEqual(resumed[0],claimed[0])
                            with patch.object(worker,'dictionary',return_value=(2,[definition])), \
                                 patch.object(worker,'recovery_version',side_effect=worker.MutationConflict()):
                                with self.assertRaises(worker.MutationConflict):
                                    worker._extract(db,Engine(),resumed[0],resumed[1])
                            self.assertEqual(db.execute('SELECT owner_version FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                        (claimed[0],)).fetchone()[0],0)
                            with patch.object(worker,'dictionary',return_value=(2,[definition])), \
                                 patch.object(worker,'recovery_version',side_effect=lambda app,tenant,user,since: since):
                                worker._extract(db,Engine(),resumed[0],resumed[1])
                            self.assertEqual(db.execute('''SELECT status,config_revision,owner_version
                              FROM memory_profile_extraction_jobs WHERE window_id=%s''',(claimed[0],)).fetchone(),
                              ('delivering',3,0))
                            # A cleaned engine window does not settle an owner
                            # intent whose delivery outcome is still unknown.
                            with self.assertRaisesRegex(RuntimeError,'rollback retired item'), db.transaction():
                                db.execute("UPDATE memory_profile_extraction_jobs SET status='retired' WHERE window_id=%s",(claimed[0],))
                                db.execute("UPDATE memory_engine_window_runs SET status='cleaned' WHERE window_id=%s",(claimed[0],))
                                db.execute('''INSERT INTO memory_engine_window_recovery(window_id,completed_at)
                                  VALUES (%s,clock_timestamp()) ON CONFLICT (window_id) DO UPDATE
                                  SET completed_at=excluded.completed_at''',(claimed[0],))
                                with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState), db.transaction():
                                    db.execute('''UPDATE applications SET config_revision=4,
                                      config=jsonb_set(config,'{profile_extraction,extractor}',%s::jsonb)
                                      WHERE app_id=%s''',(json.dumps('hindsight' if use_control else 'memobase'),apps[0]))
                                raise RuntimeError('rollback retired item')
                            db.execute('''UPDATE applications SET config_revision=4,
                              config=jsonb_set(config,'{profile_extraction,enabled}','false'::jsonb)
                              WHERE app_id=%s''',(apps[0],))
                            self.assertIsNone(worker._claim(db))
                            db.execute('''UPDATE applications SET config_revision=5,
                              config=jsonb_set(config,'{profile_extraction,enabled}','true'::jsonb)
                              WHERE app_id=%s''',(apps[0],))
                            delivery=worker._claim(db)
                            self.assertEqual(delivery[2],'delivering')
                            with patch.object(worker,'submit',return_value={
                                'profile_version':1,'revision':1,'state':'candidate'}):
                                worker._deliver(db,delivery[0],delivery[1])
                            self.assertEqual(db.execute('SELECT config_revision FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                        (claimed[0],)).fetchone()[0],5)
                            with self.assertRaisesRegex(RuntimeError,'rollback completed item'), db.transaction():
                                db.execute("UPDATE memory_profile_extraction_jobs SET status='retired' WHERE window_id=%s",(claimed[0],))
                                db.execute("UPDATE memory_engine_window_runs SET status='cleaned' WHERE window_id=%s",(claimed[0],))
                                db.execute('''INSERT INTO memory_engine_window_recovery(window_id,completed_at)
                                  VALUES (%s,clock_timestamp()) ON CONFLICT (window_id) DO UPDATE
                                  SET completed_at=excluded.completed_at''',(claimed[0],))
                                with self.assertRaisesRegex(RuntimeError,'rollback bad receipt'), db.transaction():
                                    db.execute('''UPDATE memory_profile_extraction_items
                                      SET receipt=jsonb_set(receipt,'{profile_version}','7'::jsonb)
                                      WHERE window_id=%s''',(claimed[0],))
                                    with self.assertRaises(psycopg.errors.ObjectNotInPrerequisiteState), db.transaction():
                                        db.execute('''UPDATE applications SET config_revision=6,
                                          config=jsonb_set(config,'{profile_extraction,extractor}',%s::jsonb)
                                          WHERE app_id=%s''',(json.dumps('hindsight' if use_control else 'memobase'),apps[0]))
                                    raise RuntimeError('rollback bad receipt')
                                neighbour = db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                                       (apps[1],)).fetchone()
                                register(db, {'app_id': apps[0], 'config_revision': 6, 'config': new_config,
                                    'tenants': ['studio'], 'credential': {'sha256': digest, 'principal': 'backend',
                                    'permissions': ['session.open'], 'tenants': ['studio']}})
                                self.assertEqual(db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                                            (apps[0],)).fetchone(), (6, new_config))
                                self.assertIsNotNone(db.execute('SELECT 1 FROM credentials WHERE credential_digest=%s',
                                                               (bytes.fromhex(digest),)).fetchone())
                                self.assertEqual(db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                                            (apps[1],)).fetchone(), neighbour)
                                raise RuntimeError('rollback completed item')
                            db.execute('''UPDATE applications SET config_revision=2,
                              config=jsonb_set(config,'{profile_extraction,extractor}','"memobase"'::jsonb)
                              WHERE app_id=%s''',(apps[1],))
                            raise RuntimeError('rollback probe')
                        for revoke_during_call in (False,True):
                            with self.subTest(revoke_during_call=revoke_during_call), \
                                 self.assertRaisesRegex(RuntimeError,'rollback race'), db.transaction():
                                worker._release(db,claimed[0],claimed[1],'ready')
                                def toggle(engine,snapshot,fields):
                                    db.execute('''UPDATE applications SET config_revision=2,
                                      config=jsonb_set(config,'{profile_extraction,enabled}','false'::jsonb)
                                      WHERE app_id=%s''',(apps[0],))
                                    db.execute('''UPDATE applications SET config_revision=3,
                                      config=jsonb_set(config,'{profile_extraction,enabled}','true'::jsonb)
                                      WHERE app_id=%s''',(apps[0],))
                                    if revoke_during_call:
                                        db.execute('UPDATE memory_event_sources SET revoked_at=clock_timestamp() WHERE service_id=%s',
                                                   (snapshot['sources'][0]['id'],))
                                    return {}
                                with patch.object(worker,'dictionary',return_value=(2,[definition])), \
                                     patch.object(worker,'version',return_value=0), \
                                     patch.object(worker,'_proposals',side_effect=toggle):
                                    self.assertTrue(worker.run_once(db,Engine()))
                                status=db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                  (claimed[0],)).fetchone()[0]
                                self.assertEqual(status,'retired' if revoke_during_call else 'extracting')
                                self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_extraction_items WHERE window_id=%s',
                                                            (claimed[0],)).fetchone()[0],0)
                                if not revoke_during_call:
                                    db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",
                                               (claimed[0],))
                                    db.execute('UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp() WHERE window_id=%s',
                                               (claimed[0],))
                                    with patch.object(worker,'dictionary',return_value=(2,[definition])), \
                                         patch.object(worker,'recovery_version',return_value=0), \
                                         patch.object(worker,'_proposals',return_value={}):
                                        self.assertTrue(worker.run_once(db,Engine()))
                                    self.assertEqual(db.execute('SELECT status,config_revision FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                                (claimed[0],)).fetchone(),('done',3))
                                raise RuntimeError('rollback race')
                        worker._release(db, claimed[0], claimed[1], 'ready')
                        bad = requests.get(env['USER_PROFILE_API_URL'] + '/v1/internal/users/u/delegation-version',
                            headers={'Authorization': 'Bearer ' + apps[1], 'X-Expected-App': apps[0],
                                     'X-Expected-Tenant': 'studio', 'X-Profile-Delegation': 'durable-v1'})
                        self.assertEqual(bad.status_code, 403)
                        routes.write_text(json.dumps({apps[0]: {'studio': apps[1]}, apps[1]: {'studio': apps[1]}}))
                        self.assertTrue(worker.run_once(db, Engine()))
                        first = windows[apps[0]]
                        self.assertEqual(db.execute('SELECT status,owner_version FROM memory_profile_extraction_jobs WHERE window_id=%s', (first,)).fetchone(), ('extracting', None))
                        routes.write_text(json.dumps({a: {'studio': a} for a in apps}))
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s", (first,))
                        self.assertTrue(worker.run_once(db, Engine()))
                        self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (first,)).fetchone()[0], 'delivering')
                        if use_control:
                            self.assertGreater(control_mock.call_count,0)
                            if real_control:
                                self.assertTrue(used_real)
                                self.assertEqual(len(calls),4)  # Two messages, two native stages each.
                        # Model an item created before the protocol migration.
                        # It must keep using the old endpoint on lost-ack retry.
                        db.execute("UPDATE memory_profile_extraction_items SET owner_protocol='durable-v1' WHERE window_id=%s",(first,))
                        actual_submit = worker.submit
                        def lost(*args, **kwargs):
                            actual_submit(*args, **kwargs)
                            raise MutationUnavailable()
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s", (first,))
                        with patch.object(worker, 'submit', side_effect=lost):
                            self.assertTrue(worker.run_once(db, Engine()))
                        with psycopg.connect(pd) as owner:
                            self.assertEqual(owner.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s', (apps[0],)).fetchone()[0], 1)
                            basis = owner.execute('''SELECT r.basis FROM user_profile_claims c JOIN user_profile_claim_revisions r
                              ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision) WHERE c.app_id=%s''', (apps[0],)).fetchone()[0]
                            self.assertEqual(len(basis['proofs']),2)
                            owner.execute("UPDATE user_profile_intentions SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s", (apps[0],))
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s", (first,))
                        self.assertTrue(worker.run_once(db, Engine()))
                        self.assertIsNotNone(db.execute('SELECT receipt FROM memory_profile_extraction_items WHERE window_id=%s', (first,)).fetchone()[0])
                        if use_control:
                            db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 hour' WHERE window_id=%s",
                                       (windows[apps[1]],))
                        self.assertTrue(worker.run_once(db, Engine()))
                        if use_control:
                            self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                                        (first,)).fetchone()[0], 'done')
                        # A later extraction window must add evidence to the
                        # same assertion, with durable retry after lost reply.
                        app = apps[0]; session = sessions[app]; h = {'Authorization':'Bearer '+app}
                        if use_control:
                            # Commit the operator cutover after the previous
                            # job is reconciled. The same public session and
                            # owner assertion must work through the new path.
                            original = db.execute('SELECT config FROM applications WHERE app_id=%s', (app,)).fetchone()[0]
                            neighbour = db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                                   (apps[1],)).fetchone()
                            switched = original | {'profile_extraction': original['profile_extraction'] | {'extractor':'hindsight'}}
                            credential = {'sha256':hashlib.sha256(app.encode()).hexdigest(), 'principal':'backend',
                                'tenants':['studio'], 'permissions':['session.open','event.write','owner.manage','profile.evidence']}
                            register(db, {'app_id':app,'config_revision':2,'tenants':['studio'],
                                          'config':switched,'credential':credential})
                            self.assertEqual(db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                                        (app,)).fetchone(), (2,switched))
                            control_calls_before_switch = control_mock.call_count
                        repeat = client.post('/v1/sessions/' + session['session_id'] + '/events',
                            headers=h | {'Idempotency-Key':'later-independent'}, json={
                            'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                            'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'later-independent',
                            'turn_id':'later-independent','source_id':'later-independent','source_rev':1,'role':'user',
                            'speaker':'u','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                            'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}})
                        self.assertEqual(repeat.status_code,200,repeat.text)
                        initial_sources[app].append(repeat.json()['source'])
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='skipped' WHERE app_id=%s",(app,))
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s",(repeat.json()['source']['id'],))
                        pin_published(db)
                        bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s',
                                          (repeat.json()['source']['id'],)).fetchone()[0]
                        with db.transaction():
                            repeat_window = capture_window(db,(app,'studio','u','p'),bank)
                            enqueue_window(db,repeat_window)
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(repeat_window,))
                        db.execute('''UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 hour'
                          WHERE window_id=%s''',(windows[apps[1]],))
                        for _ in range(6):
                            worker.run_once(db,Engine())
                            state = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                               (repeat_window,)).fetchone()
                            if state and state[0]=='delivering': break
                        self.assertEqual(state[0],'delivering')
                        with patch.object(worker,'submit',side_effect=lost):
                            self.assertTrue(worker.run_once(db,Engine()))
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s",(repeat_window,))
                        for _ in range(4):
                            worker.run_once(db,Engine())
                            state = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                               (repeat_window,)).fetchone()
                            if state and state[0]=='done': break
                        self.assertEqual(state[0],'done')
                        if use_control:
                            self.assertEqual(control_mock.call_count,control_calls_before_switch)
                            register(db, {'app_id':app,'config_revision':3,'tenants':['studio'],
                                          'config':original,'credential':credential})
                            self.assertEqual(db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                                        (app,)).fetchone(), (3,original))
                            self.assertEqual(db.execute('SELECT config_revision,config FROM applications WHERE app_id=%s',
                                                        (apps[1],)).fetchone(), neighbour)
                        with psycopg.connect(pd) as owner:
                            rows = owner.execute('''SELECT c.claim_id,c.current_revision,r.basis FROM user_profile_claims c
                              JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
                              WHERE c.app_id=%s''',(app,)).fetchall()
                            self.assertEqual(len(rows),1)
                            self.assertEqual((rows[0][1],len(rows[0][2]['proofs'])),(2,3))
                        # Revoke a new source after Profile's first admission
                        # check but before it commits the additional basis.
                        racing = client.post('/v1/sessions/' + session['session_id'] + '/events',
                            headers=h | {'Idempotency-Key':'merge-race-source'},json={
                            'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                            'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'merge-race',
                            'turn_id':'merge-race','source_id':'merge-race','source_rev':1,'role':'user','speaker':'u',
                            'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                            'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}})
                        self.assertEqual(racing.status_code,200,racing.text)
                        from services.memory.profile_evidence import issue
                        fact = {'field':'music.instrument','value':'альте','kind':'hypothesis'}
                        with db.transaction():
                            proof = issue(db,app,'studio','u',racing.json()['source']['id'],1,fact,{})['proof']
                        from services.user_profile.memory_admission import check_ingest
                        interrupted = []
                        def revoke_after_admission(*args,**kwargs):
                            decision = check_ingest(*args,**kwargs)
                            if not interrupted:
                                version = db.execute('''SELECT version FROM memory_subject_versions
                                  WHERE (app_id,tenant_id,user_id)=(%s,'studio','u')''',(app,)).fetchone()[0]
                                deleted = client.post('/v1/sessions/' + session['session_id'] + '/commands',
                                    headers=h | {'Idempotency-Key':'merge-race-forget'},json={
                                    'op':'forget','area':'relation','if_version':version,
                                    'target':{'source':racing.json()['source']}})
                                self.assertEqual(deleted.status_code,200,deleted.text)
                                interrupted.append(True)
                            return decision
                        race_command = {'expected_profile_version':2,'input':{'fact':fact,
                            'basis':{'type':'memory','proofs':[proof]}}}
                        internal = env['USER_PROFILE_API_URL']+'/v1/internal/users/u/extracted-claims'
                        race_headers = h | {'Idempotency-Key':'merge-race','X-Expected-App':app,
                                            'X-Expected-Tenant':'studio','X-Profile-Delegation':'extract-v1'}
                        fence_url=env['USER_PROFILE_API_URL']+'/v1/internal/users/u/extraction-fence'
                        prior_key=db.execute('''SELECT i.owner_key FROM memory_profile_extraction_items i
                          JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s
                          AND i.receipt IS NOT NULL AND i.owner_protocol='extract-v1' LIMIT 1''',(app,)).fetchone()[0]
                        committed=requests.post(fence_url,headers=race_headers,json={'intention_key':prior_key},timeout=10)
                        self.assertEqual(committed.status_code,200,committed.text)
                        self.assertEqual(committed.json()['state'],'committed')
                        self.assertIsInstance(committed.json()['receipt']['profile_version'],int)
                        other_principal=race_headers | {'Authorization':'Bearer extract-rotated-principal'}
                        self.assertEqual(requests.post(fence_url,headers=other_principal,
                            json={'intention_key':prior_key},timeout=10).status_code,503)
                        fenced=requests.post(fence_url,headers=other_principal,json={'intention_key':'fenced-attempt'},timeout=10)
                        self.assertEqual(fenced.json(),{'state':'fenced','receipt':None})
                        from services.memory.profile_mutation_client import fence_extraction
                        self.assertEqual(fence_extraction(app,'studio','u','fenced-attempt'),fenced.json())
                        denied=requests.post(internal,headers=race_headers | {'Idempotency-Key':'fenced-attempt'},
                                             json=race_command,timeout=10)
                        self.assertEqual(denied.status_code,422,denied.text)
                        # A pre-extract-v1 request uses addUserClaim. Its own
                        # fence must stop late delivery while leaving the
                        # modern extraction namespace independent.
                        legacy_headers=race_headers | {'X-Profile-Delegation':'durable-v1'}
                        legacy=fence_extraction(app,'studio','u','legacy-delayed',protocol='durable-v1')
                        self.assertEqual(legacy,{'state':'fenced','receipt':None})
                        delayed=requests.post(env['USER_PROFILE_API_URL']+'/v1/internal/users/u/delegated-claims',
                            headers=legacy_headers | {'Idempotency-Key':'legacy-delayed'},json=race_command,timeout=10)
                        self.assertEqual(delayed.status_code,422,delayed.text)
                        self.assertEqual(requests.post(fence_url,headers=race_headers | {'Authorization':'Bearer '+apps[1]},
                            json={'intention_key':'fenced-attempt'},timeout=10).status_code,403)
                        wrong_app = requests.post(internal,headers=race_headers | {
                            'Authorization':'Bearer '+apps[1], 'Idempotency-Key':'merge-wrong-app'},
                            json=race_command,timeout=10)
                        self.assertEqual(wrong_app.status_code,403,wrong_app.text)
                        wrong_route = requests.post(env['USER_PROFILE_API_URL']+'/v1/users/u/claims',
                            headers=race_headers | {'Idempotency-Key':'merge-wrong-route'},json=race_command,timeout=10)
                        self.assertEqual(wrong_route.status_code,403,wrong_route.text)
                        with patch('services.user_profile.memory_admission.check_ingest',side_effect=revoke_after_admission):
                            refused = requests.post(internal,headers=race_headers,json=race_command,timeout=10)
                        self.assertEqual(refused.status_code,503,refused.text)
                        self.assertEqual(interrupted,[True])
                        listing = requests.get(env['USER_PROFILE_API_URL']+'/v1/users/u/claims',headers=h,timeout=5)
                        self.assertEqual(listing.status_code,200,listing.text)
                        self.assertEqual(len(listing.json()['items']),1)
                        with psycopg.connect(pd) as owner:
                            actual = owner.execute('''SELECT c.current_revision,r.basis FROM user_profile_claims c
                              JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
                              WHERE c.app_id=%s''',(app,)).fetchone()
                            self.assertEqual((actual[0],len(actual[1]['proofs'])),(3,4))
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s",(windows[apps[1]],))
                        # The owner rechecks both independent proofs directly,
                        # before any invalidation notification has arrived.
                        for index, source in enumerate(initial_sources[apps[0]]):
                            version = db.execute('''SELECT version FROM memory_subject_versions
                              WHERE (app_id,tenant_id,user_id)=(%s,'studio','u')''',(apps[0],)).fetchone()[0]
                            forgotten = client.post('/v1/sessions/' + sessions[apps[0]]['session_id'] + '/commands',
                                headers={'Authorization':'Bearer '+apps[0], 'Idempotency-Key':'independent-forget-'+str(index)},
                                json={'op':'forget','area':'relation','if_version':version,'target':{'source':source}})
                            self.assertEqual(forgotten.status_code,200,forgotten.text)
                            listing = requests.get(env['USER_PROFILE_API_URL'] + '/v1/users/u/claims',
                                headers={'Authorization':'Bearer '+apps[0]},timeout=5)
                            self.assertEqual(listing.status_code,200,listing.text)
                            self.assertEqual(len(listing.json()['items']),1 if index < 2 else 0)
                        # A user's explicit edit between admission and commit
                        # wins over a delayed extraction from another source.
                        late_source = client.post('/v1/sessions/' + session['session_id'] + '/events',
                            headers=h | {'Idempotency-Key':'edit-race-source'},json={
                            'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                            'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'edit-race',
                            'turn_id':'edit-race','source_id':'edit-race','source_rev':1,'role':'user','speaker':'u',
                            'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                            'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}})
                        self.assertEqual(late_source.status_code,200,late_source.text)
                        with db.transaction():
                            late_proof = issue(db,app,'studio','u',late_source.json()['source']['id'],1,fact,{})['proof']
                        with psycopg.connect(pd) as owner:
                            baseline = owner.execute('''SELECT profile_version FROM user_profile_state
                              WHERE (app_id,tenant_id,user_id)=(%s,'studio','u')''',(app,)).fetchone()[0]
                        changed = []
                        def edit_after_admission(*args,**kwargs):
                            decision = check_ingest(*args,**kwargs)
                            if not changed:
                                change = requests.post(env['USER_PROFILE_API_URL']+'/v1/users/u/claims/'+rows[0][0]+'/changes',
                                    headers=h | {'Idempotency-Key':'explicit-edit-race'},timeout=10,json={
                                    'action':'replace','expected_profile_version':baseline,'expected_revision':3,
                                    'input':{'fact':{'field':'music.instrument','kind':'stated_fact','value':'виолончель'},
                                             'basis':{'type':'setting','form_id':'explicit-edit'}}})
                                self.assertEqual(change.status_code,200,change.text)
                                changed.append(change.json())
                            return decision
                        late_command = {'expected_profile_version':baseline,'input':{'fact':fact,
                            'basis':{'type':'memory','proofs':[late_proof]}}}
                        with patch('services.user_profile.memory_admission.check_ingest',side_effect=edit_after_admission):
                            stale = requests.post(internal,headers=race_headers | {'Idempotency-Key':'edit-race'},
                                                  json=late_command,timeout=10)
                        self.assertEqual((stale.status_code,stale.json()['code']),(409,'version_conflict'))
                        listing = requests.get(env['USER_PROFILE_API_URL']+'/v1/users/u/claims',headers=h,timeout=5)
                        self.assertEqual([item['fact']['value'] for item in listing.json()['items']],['виолончель'])
                        forgotten = requests.post(env['USER_PROFILE_API_URL']+'/v1/users/u/claims/'+rows[0][0]+'/changes',
                            headers=h | {'Idempotency-Key':'forget-explicit-edit'},timeout=10,json={
                            'action':'forget','expected_profile_version':changed[0]['profile_version'],
                            'expected_revision':changed[0]['revision']})
                        self.assertEqual(forgotten.status_code,200,forgotten.text)
                        second = windows[apps[1]]
                        for _ in range(5):
                            state = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (second,)).fetchone()
                            if state and state[0] == 'delivering': break
                            worker.run_once(db, Engine())
                        self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (second,)).fetchone()[0], 'delivering')
                        response = requests.post(env['USER_PROFILE_API_URL'] + '/v1/users/u/claims',
                            headers={'Authorization': 'Bearer ' + apps[1], 'Idempotency-Key': 'manual'}, json={
                            'expected_profile_version': 0, 'input': {'fact': {'field': 'music.instrument',
                            'kind': 'stated_fact', 'value': 'виолончель'}, 'basis': {'type': 'setting', 'form_id': 'f'}}})
                        self.assertEqual(response.status_code, 201, response.text)
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s", (second,))
                        self.assertTrue(worker.run_once(db, Engine()))
                        # Resolve the durable uncertain intent with the owner;
                        # an intervening manual edit must still be terminal.
                        self.assertTrue(worker.run_once(db, Engine()))
                        self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (second,)).fetchone()[0], 'conflict')
                        with psycopg.connect(pd) as owner:
                            self.assertEqual(owner.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s', (apps[0],)).fetchone()[0], 1)
                            self.assertEqual(owner.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s', (apps[1],)).fetchone()[0], 1)
                        app = apps[0]
                        session = sessions[app]
                        h = {'Authorization': 'Bearer ' + app}
                        late = client.post('/v1/sessions/' + session['session_id'] + '/events',
                            headers=h | {'Idempotency-Key': 'late'}, json={
                            'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e2',
                            'turn_id': 't2', 'source_id': 's2', 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                            'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}})
                        self.assertEqual(late.status_code, 200, late.text)
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='skipped' WHERE app_id=%s", (app,))
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (late.json()['source']['id'],))
                        pin_published(db)
                        bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s', (late.json()['source']['id'],)).fetchone()[0]
                        with db.transaction():
                            late_window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
                            enqueue_window(db, late_window)
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (late_window,))
                        class RevokingEngine:
                            def profile_proposals(self, bank, sources, fields, *, hints=None):
                                response = client.post('/v1/sessions/' + session['session_id'] + '/commands',
                                    headers=h | {'Idempotency-Key': 'forget-late'}, json={'op': 'forget', 'area': 'relation',
                                    'if_version': late.json()['stamp']['version'], 'target': {'source': late.json()['source']}})
                                self_test.assertEqual(response.status_code, 200, response.text)
                                return [{'source': sources[0]['id'], 'field': 'music.instrument', 'value': 'альте'}]
                            def verify_profile_hint_alignment(self,bank,sources,proposals,hints): return set(range(len(proposals)))
                            def verify_profile_hypotheses(self,bank,sources,proposals): return set(range(len(proposals)))
                        self_test = self
                        for _ in range(5):
                            worker.run_once(db, RevokingEngine())
                            state = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',
                                               (late_window,)).fetchone()
                            if state and state[0] == 'retired': break
                        self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (late_window,)).fetchone()[0], 'retired')
                        self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_proofs WHERE source_id=%s', (late.json()['source']['id'],)).fetchone()[0], 0)
                        app = apps[1]
                        session = sessions[app]
                        h = {'Authorization': 'Bearer ' + app}
                        later = client.post('/v1/sessions/' + session['session_id'] + '/events',
                            headers=h | {'Idempotency-Key': 'later'}, json={
                            'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e2',
                            'turn_id': 't2', 'source_id': 's2', 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                            'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}})
                        self.assertEqual(later.status_code, 200, later.text)
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='skipped' WHERE app_id=%s", (app,))
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s", (later.json()['source']['id'],))
                        pin_published(db)
                        bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s', (later.json()['source']['id'],)).fetchone()[0]
                        with db.transaction():
                            erase_window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
                            enqueue_window(db, erase_window)
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (erase_window,))
                        for _ in range(5):
                            worker.run_once(db, Engine())
                            state = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (erase_window,)).fetchone()
                            if state and state[0] == 'delivering': break
                        self.assertEqual(state[0], 'delivering')
                        # This long fixture stages two independent legacy
                        # in-flight scenarios for one user. Park the first
                        # while exercising recovery of the other: current
                        # workers serialize these jobs per profile owner.
                        db.execute("UPDATE memory_profile_extraction_jobs SET status='retired' WHERE window_id=%s", (erase_window,))
                        # Recover a different two-source window whose owner
                        # version was pinned before erasure. The recovered job
                        # must still use that version after erasure over HTTP.
                        recovery_sources=[]
                        recovery_events=[]
                        for name in ('recovery-forget','recovery-keep'):
                            event=client.post('/v1/sessions/'+session['session_id']+'/events',
                                headers=h | {'Idempotency-Key':name},json={
                                'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                                'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':name,
                                'turn_id':name,'source_id':name,'source_rev':1,'role':'user','speaker':'u',
                                'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                                'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}})
                            self.assertEqual(event.status_code,200,event.text)
                            recovery_sources.append(event.json()['source']['id'])
                            recovery_events.append(event.json())
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='skipped' WHERE app_id=%s",(app,))
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=ANY(%s)",(recovery_sources,))
                        pin_published(db)
                        db.execute('''UPDATE applications SET config=config ||
                          '{"consolidation":{"enabled":true,"threshold":2,"window_size":2,"interval_seconds":60}}'::jsonb
                          WHERE app_id=%s''',(app,))
                        from services.memory.engine_window_worker import run_window_once,recover_window
                        with db.transaction():
                            original=capture_window(db,(app,'studio','u','p'),bank,limit=2,minimum=2)
                            self.assertTrue(enqueue_window(db,original))
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(original,))
                            db.execute('''INSERT INTO memory_profile_extraction_jobs
                              (window_id,status,owner_version,dictionary_revision,config_revision,snapshot_bank)
                              SELECT r.window_id,'retired',j.owner_version,j.dictionary_revision,j.config_revision,r.snapshot_bank
                              FROM memory_engine_window_runs r JOIN memory_profile_extraction_jobs j ON j.window_id=%s
                              WHERE r.window_id=%s''',(erase_window,original))
                            # This fixture begins after the original worker
                            # admitted the two source revisions at version 1.
                            for source_id in recovery_sources:
                                self.assertEqual(db.execute('''SELECT owner_version FROM memory_source_profile_baselines
                                  WHERE source_id=%s AND source_rev=1''',(source_id,)).fetchone(),(1,))
                                db.execute('''INSERT INTO memory_profile_window_admissions
                                  (window_id,source_id,source_rev,owner_version) VALUES (%s,%s,1,1)''',
                                  (original,source_id))
                            lost_fact={'field':'music.instrument','value':'альте','kind':'hypothesis'}
                            lost_proof=issue(db,app,'studio','u',recovery_sources[0],1,lost_fact,{})['proof']
                            db.execute('''INSERT INTO memory_profile_extraction_items
                              (window_id,ordinal,source_id,source_revision,field,start_offset,end_offset,
                               proof_id,owner_key,owner_version,owner_protocol)
                              VALUES (%s,0,%s,1,'music.instrument',11,16,%s,'recover-unknown',1,'extract-v1')''',
                              (original,recovery_sources[0],lost_proof))
                        # Owner commits but Memory loses the reply. The pending
                        # recovery must obtain that durable receipt over HTTP.
                        lost_write=requests.post(env['USER_PROFILE_API_URL']+'/v1/internal/users/u/extracted-claims',
                            headers=h | {'Idempotency-Key':'recover-unknown','X-Expected-App':app,
                                         'X-Expected-Tenant':'studio','X-Profile-Delegation':'extract-v1'},
                            json={'expected_profile_version':1,'input':{'fact':lost_fact,
                                  'basis':{'type':'memory','proofs':[lost_proof]}}},timeout=10)
                        self.assertEqual(lost_write.status_code,201,lost_write.text)
                        revoked=requests.post(env['MEMORY_API_URL']+'/v1/sessions/'+session['session_id']+'/commands',
                            headers=h | {'Idempotency-Key':'recovery-forget-source'},json={
                            'op':'forget','area':'relation','if_version':recovery_events[-1]['stamp']['version'],
                            'target':{'source':recovery_events[0]['source']}},timeout=10)
                        self.assertEqual(revoked.status_code,200,revoked.text)
                        db.execute("UPDATE memory_engine_window_recovery SET next_attempt=clock_timestamp()+interval '1 day'")
                        db.execute("UPDATE memory_profile_recovery_pending SET next_attempt=clock_timestamp()+interval '1 day'")
                        db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(original,))
                        db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(original,))
                        class CleanupEngine:
                            def __init__(self): self.retired=[]; self.deleted=[]
                            def retire_snapshot(self,bank): self.retired.append(bank); return True
                            def delete_bank(self,bank): self.deleted.append(bank)
                        cleanup=CleanupEngine()
                        self.assertTrue(run_window_once(db,cleanup))
                        self.assertEqual(len(cleanup.retired),1)
                        self.assertEqual(cleanup.deleted,cleanup.retired)
                        self.assertEqual(db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                                                    (original,)).fetchone()[0],'cleaned')
                        self.assertTrue(recover_window(db))
                        from services.memory.profile_recovery_reconcile import run_once as reconcile_once
                        self.assertTrue(reconcile_once(db))
                        self.assertTrue(reconcile_once(db))
                        self.assertEqual(db.execute('''SELECT receipt->>'profile_version' FROM memory_profile_extraction_items
                          WHERE window_id=%s AND ordinal=0''',(original,)).fetchone()[0],'2')
                        recovered=db.execute('''SELECT window_id FROM memory_profile_recovery_baselines
                          WHERE origin_window_id=%s''',(original,)).fetchone()[0]
                        db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(recovered,))
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s",(later.json()['source']['id'],))
                        pin_published(db)
                        # Deliver a real invalidation to the profile owner. The
                        # recovered worker must advance through that technical
                        # version over HTTP before it proposes surviving data.
                        notice=requests.post(env['USER_PROFILE_API_URL']+'/v1/internal/source-changes',
                            headers=h | {'Idempotency-Key':'recovery-notice','X-Expected-App':app,'X-Expected-Tenant':'studio'},
                            json={'event_id':'recovery-notice','user':'u','source_id':recovery_sources[0],
                                  'source_revision':1,'source_epoch':1,'action':'forgotten'})
                        self.assertEqual(notice.status_code,200,notice.text)
                        self.assertEqual(notice.json()['profile_version'],3)
                        if not db.execute('SELECT 1 FROM memory_profile_extraction_jobs WHERE window_id=%s',(recovered,)).fetchone():
                            self.assertTrue(worker.schedule(db))
                        self.assertEqual(db.execute('SELECT owner_version FROM memory_profile_extraction_jobs WHERE window_id=%s',(recovered,)).fetchone()[0],2)
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(recovered,))
                        self.assertTrue(worker.run_once(db,Engine()))
                        self.assertEqual(db.execute('SELECT status,owner_version FROM memory_profile_extraction_jobs WHERE window_id=%s',(recovered,)).fetchone(),('delivering',3))
                        self.assertTrue(worker.run_once(db,Engine()))
                        receipt=db.execute('''SELECT receipt FROM memory_profile_extraction_items
                          WHERE window_id=%s AND ordinal=0''',(recovered,)).fetchone()[0]
                        self.assertEqual(receipt['profile_version'],4)
                        item=db.execute('''SELECT i.source_id,i.proof_id,p.source_id
                          FROM memory_profile_extraction_items i JOIN memory_profile_proofs p ON p.proof_id=i.proof_id
                          WHERE i.window_id=%s AND i.ordinal=0''',(recovered,)).fetchone()
                        self.assertEqual((item[0],item[2]),(recovery_sources[1],recovery_sources[1]))
                        with psycopg.connect(pd) as owner:
                            row=owner.execute('''SELECT r.state,r.fact,r.basis,c.claim_id FROM user_profile_claims c
                              JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
                              WHERE c.app_id=%s AND r.profile_version=4''',(app,)).fetchone()
                        self.assertIsNotNone(row)
                        self.assertEqual(row[0],'candidate')
                        self.assertEqual(row[1],lost_fact)
                        self.assertIn(item[1],row[2]['proofs'])
                        visible=requests.get(env['USER_PROFILE_API_URL']+'/v1/users/u/claims',headers=h,timeout=10)
                        self.assertEqual(visible.status_code,200,visible.text)
                        self.assertEqual(visible.json()['profile_version'],4)
                        self.assertTrue(any(c['claim_id']==row[3] and c['state']=='candidate' and c['fact']==lost_fact
                                            for c in visible.json()['items']))
                        foreign=requests.get(env['USER_PROFILE_API_URL']+'/v1/users/u/claims',
                                             headers={'Authorization':'Bearer '+apps[0]},timeout=10)
                        self.assertEqual(foreign.status_code,200,foreign.text)
                        self.assertFalse(any(c['claim_id']==row[3] for c in foreign.json()['items']))
                        # Simulate a lost local acknowledgment after the owner
                        # committed, then erase before the worker retries it.
                        db.execute('UPDATE memory_profile_extraction_items SET receipt=NULL WHERE window_id=%s',(recovered,))
                        erased = requests.post(env['USER_PROFILE_API_URL'] + '/v1/users/u/erasure',
                            headers=h | {'Idempotency-Key': 'erase'}, json={'expected_profile_version': 4})
                        self.assertEqual(erased.status_code, 200, erased.text)
                        after_erasure=requests.post(env['USER_PROFILE_API_URL']+'/v1/internal/users/u/extraction-fence',
                            headers=h | {'X-Expected-App':app,'X-Expected-Tenant':'studio',
                                         'X-Profile-Delegation':'extract-v1'},
                            json={'intention_key':'recover-unknown'},timeout=10)
                        self.assertEqual(after_erasure.status_code,200,after_erasure.text)
                        self.assertEqual(after_erasure.json(),{'state':'erased','receipt':None})
                        db.execute("UPDATE memory_profile_extraction_jobs SET status='retired' WHERE window_id=%s", (recovered,))
                        db.execute("UPDATE memory_profile_extraction_jobs SET status='delivering' WHERE window_id=%s", (erase_window,))
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s", (erase_window,))
                        self.assertTrue(worker.run_once(db, Engine()))
                        self.assertTrue(worker.run_once(db, Engine()))
                        self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (erase_window,)).fetchone()[0], 'conflict')
                        with psycopg.connect(pd) as owner:
                            self.assertEqual(owner.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s', (app,)).fetchone()[0], 0)
                        db.execute("UPDATE memory_profile_extraction_jobs SET status='delivering' WHERE window_id=%s", (recovered,))
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(recovered,))
                        self.assertTrue(worker.run_once(db,Engine()))
                        self.assertEqual(db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s',(recovered,)).fetchone()[0],'retired')
                        with psycopg.connect(pd) as owner:
                            self.assertEqual(owner.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s',(app,)).fetchone()[0],0)
                        app = apps[0]
                        session = sessions[app]
                        h = {'Authorization': 'Bearer ' + app}
                        with psycopg.connect(pd) as owner:
                            current_dictionary = owner.execute('SELECT revision FROM profile_dictionary_revisions WHERE app_id=%s AND is_current', (app,)).fetchone()[0]
                            publish_dictionary(owner, {'app_id': app, 'expected_revision': current_dictionary,
                                'fields': [definition | {'allowed_values': ['viola']}]})
                        direct = client.post('/v1/sessions/' + session['session_id'] + '/events',
                            headers=h | {'Idempotency-Key': 'direct'}, json={
                            'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e3',
                            'turn_id': 't3', 'source_id': 's3', 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                            'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на альте'}}})
                        self.assertEqual(direct.status_code, 200, direct.text)
                        direct_second = client.post('/v1/sessions/' + session['session_id'] + '/events',
                            headers=h | {'Idempotency-Key': 'direct-second'}, json={
                            'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                            'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'e4',
                            'turn_id': 't4', 'source_id': 's4', 'source_rev': 1, 'role': 'user', 'speaker': 'u',
                            'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                            'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Я играю на viola'}}})
                        self.assertEqual(direct_second.status_code,200,direct_second.text)
                        while register_outbox(db): pass
                        db.execute("UPDATE memory_engine_jobs SET status='skipped' WHERE app_id=%s", (app,))
                        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=ANY(%s)",
                                   ([direct.json()['source']['id'],direct_second.json()['source']['id']],))
                        pin_published(db)
                        bank = db.execute('SELECT bank_id FROM memory_engine_jobs WHERE source_id=%s', (direct.json()['source']['id'],)).fetchone()[0]
                        with db.transaction():
                            direct_window = capture_window(db, (app, 'studio', 'u', 'p'), bank)
                            enqueue_window(db, direct_window)
                            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (direct_window,))
                        class DirectEngine:
                            def profile_proposals(self, bank, sources, fields, *, hints=None):
                                return [{'source': source['id'], 'field': 'music.instrument',
                                         'value': 'альте' if 'альте' in source['text'] else 'viola',
                                         'kind': 'stated_fact', 'evidence': source['text']} |
                                        ({'normalized':'viola'} if 'альте' in source['text'] else {})
                                        for source in sources]
                            def verify_profile_hint_alignment(self,bank,sources,proposals,hints): return set(range(len(proposals)))
                            def verify_profile_proposals(self, bank, sources, proposals): return set(range(len(proposals)))
                        for _ in range(6):
                            worker.run_once(db, DirectEngine())
                            state = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (direct_window,)).fetchone()
                            if state and state[0] == 'delivering': break
                        self.assertEqual(state[0], 'delivering')
                        with patch.object(worker, 'submit', side_effect=lost):
                            self.assertTrue(worker.run_once(db, DirectEngine()))
                        db.execute("UPDATE memory_profile_extraction_jobs SET next_attempt=clock_timestamp()-interval '1 minute' WHERE window_id=%s", (direct_window,))
                        for _ in range(4):
                            worker.run_once(db, DirectEngine())
                            state = db.execute('SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s', (direct_window,)).fetchone()
                            if state and state[0] == 'done': break
                        self.assertEqual(state[0], 'done')
                        item = db.execute('SELECT fact_kind,receipt->>\'state\' FROM memory_profile_extraction_items WHERE window_id=%s',
                                          (direct_window,)).fetchall()
                        self.assertEqual(item, [('stated_fact', 'active')])
                        self.assertEqual(db.execute('SELECT count(*) FROM memory_profile_extraction_item_bases WHERE window_id=%s',
                                                    (direct_window,)).fetchone()[0],1)
                        with psycopg.connect(pd) as owner:
                            self.assertEqual(owner.execute('''SELECT r.fact->>'value',r.state FROM user_profile_claims c
                              JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
                              WHERE c.app_id=%s AND r.fact->>'kind'='stated_fact' AND r.state='active' ''', (app,)).fetchone(), ('viola', 'active'))
                            self.assertEqual(owner.execute('''SELECT count(*) FROM user_profile_claims c
                              JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
                              WHERE c.app_id=%s AND r.fact->>'kind'='stated_fact' AND r.fact->>'value'='viola' ''', (app,)).fetchone()[0], 1)
                        revoked = client.post('/v1/sessions/' + session['session_id'] + '/commands',
                            headers=h | {'Idempotency-Key': 'forget-normalized'}, json={'op': 'forget', 'area': 'relation',
                            'if_version': direct_second.json()['stamp']['version'], 'target': {'source': direct.json()['source']}})
                        self.assertEqual(revoked.status_code, 200, revoked.text)
                        visible = requests.get(env['USER_PROFILE_API_URL'] + '/v1/users/u/claims', headers=h)
                        self.assertEqual(visible.status_code, 200, visible.text)
                        self.assertTrue(any(item['fact']['value'] == 'viola' for item in visible.json()['items']))
                        revoked_second = client.post('/v1/sessions/' + session['session_id'] + '/commands',
                            headers=h | {'Idempotency-Key': 'forget-normalized-second'}, json={'op': 'forget', 'area': 'relation',
                            'if_version': revoked.json()['stamp']['version'], 'target': {'source': direct_second.json()['source']}})
                        self.assertEqual(revoked_second.status_code,200,revoked_second.text)
                        visible = requests.get(env['USER_PROFILE_API_URL'] + '/v1/users/u/claims', headers=h)
                        self.assertEqual(visible.status_code,200,visible.text)
                        self.assertFalse(any(item['fact']['value'] == 'viola' for item in visible.json()['items']))
                        # The real owner must serialize a fence and an in-flight
                        # extracted write, whichever request obtains the lock first.
                        race_source=client.post('/v1/sessions/'+session['session_id']+'/events',
                            headers=h | {'Idempotency-Key':'final-fence-source'},json={
                            'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                            'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'final-fence',
                            'turn_id':'final-fence','source_id':'final-fence','source_rev':1,'role':'user','speaker':'u',
                            'origin':'conversation','at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                            'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}})
                        self.assertEqual(race_source.status_code,200,race_source.text)
                        final_fact={'field':'music.instrument','value':'viola','kind':'stated_fact'}
                        with db.transaction():
                            final_proof=issue(db,app,'studio','u',race_source.json()['source']['id'],1,final_fact,{})['proof']
                        with psycopg.connect(pd) as owner:
                            owner_version=owner.execute('SELECT profile_version FROM user_profile_state WHERE app_id=%s AND user_id=%s',(app,'u')).fetchone()[0]
                        final_body={'expected_profile_version':owner_version,'input':{'fact':final_fact,
                                    'basis':{'type':'memory','proofs':[final_proof]}}}
                        final_headers=h | {'Idempotency-Key':'final-fence-race','X-Expected-App':app,
                                           'X-Expected-Tenant':'studio','X-Profile-Delegation':'extract-v1'}
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            a=pool.submit(requests.post,env['USER_PROFILE_API_URL']+'/v1/internal/users/u/extracted-claims',
                                headers=final_headers,json=final_body,timeout=15)
                            b=pool.submit(requests.post,env['USER_PROFILE_API_URL']+'/v1/internal/users/u/extraction-fence',
                                headers=final_headers,json={'intention_key':'final-fence-race'},timeout=15)
                            write_result,fence_result=a.result(),b.result()
                        self.assertEqual(fence_result.status_code,200,fence_result.text)
                        if fence_result.json()['state']=='committed':
                            self.assertEqual(write_result.status_code,201,write_result.text)
                            self.assertEqual(fence_result.json()['receipt']['profile_version'],owner_version+1)
                        else:
                            self.assertEqual(fence_result.json()['state'],'fenced')
                            self.assertEqual(write_result.status_code,422,write_result.text)
                        with psycopg.connect(pd) as owner:
                            self.assertEqual(owner.execute('''SELECT count(*) FROM user_profile_delegated_receipts
                              WHERE app_id=%s AND intention_key='final-fence-race' ''',(app,)).fetchone()[0],
                              int(fence_result.json()['state']=='committed'))
                        if use_control:
                            # Later windows really exercised the restored
                            # control path, not just the stored configuration.
                            self.assertGreater(control_mock.call_count, control_calls_before_switch)
        finally:
            for server, thread, sock in servers:
                server.should_exit = True; thread.join(timeout=5); sock.close()


if __name__ == '__main__':
    unittest.main()
