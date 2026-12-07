from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import hashlib
import json
import os
import subprocess
import sys
import time
from unittest.mock import patch
import unittest

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.fact_models import Remember, Revise
from services.memory.register_contact import register_contact

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class MemoryRecordsTest(unittest.TestCase):
    def test_topical_context_includes_explicit_correction_before_indexing(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        token = 'immediate-correction-topic'
        def disable_embeddings():
            with psycopg.connect(dsn) as db:
                db.execute("UPDATE applications SET config = jsonb_set(config, '{embeddings,enabled}', 'false'::jsonb) WHERE app_id = %s", (token,))
        self.addCleanup(disable_embeddings)
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1,
                'config': {'memory_mode': 'standard', 'allowed_memory_policies': ['standard'],
                           'embeddings': {'enabled': True, 'model_revision': 'test', 'dimensions': 2,
                                          'fresh_corrections_enabled': True}},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'memory.write_explicit', 'owner.manage', 'memory.context'],
                'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + token}
        opened = client.post('/v1/sessions', headers=headers | {'Idempotency-Key': 'open'}, json={
            'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}})
        self.assertEqual(opened.status_code, 200, opened.text)
        session = opened.json()
        path = '/v1/sessions/' + session['session_id']
        now = datetime.now(timezone.utc).isoformat()
        def basis(identifier, text):
            return {'inline': {'id': identifier, 'rev': 1, 'speaker': 'u', 'origin': 'form',
                'at': now, 'modality': 'text', 'text': text}}
        saved = client.post(path + '/commands', headers=headers | {'Idempotency-Key': 'save'}, json={
            'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
            'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'гитара'},
            'basis': basis('first', 'Я играю на гитаре.')})
        self.assertEqual(saved.status_code, 200, saved.text)
        corrected = client.post(path + '/commands', headers=headers | {'Idempotency-Key': 'correct'}, json={
            'op': 'revise', 'area': 'relation', 'write_ref': session['write_ref'],
            'record_id': saved.json()['record_id'], 'if_version': saved.json()['stamp']['version'],
            'fact': {'field': 'instrument', 'kind': 'stated_fact', 'value': 'альт'},
            'basis': basis('corrected', 'Исправляю: я играю на альте.')})
        self.assertEqual(corrected.status_code, 200, corrected.text)
        response = client.post(path + '/context', headers=headers, json={
            'purpose': 'direct_answer', 'query': 'instrument',
            'min_version': corrected.json()['stamp']['version'],
            'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('альт', response.json()['rendered'])
        self.assertNotIn('гитар', response.json()['rendered'])
        with patch.dict(os.environ, {'MEMORY_EMBEDDINGS_URL': 'http://test', 'MEMORY_EMBEDDINGS_KEY': 'test'}), \
             patch('services.memory.vector_search.semantic_references', return_value=[]), \
             patch('services.memory.fresh_corrections.Embeddings') as provider:
            provider.return_value.embed_many.return_value = [[1, 0], [1, 0]]
            topical = client.post(path + '/context', headers=headers, json={
                'purpose': 'direct_answer', 'query': 'музыкальный инструмент', 'turn_id': 'turn',
                'min_version': corrected.json()['stamp']['version'],
                'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
            self.assertEqual(topical.status_code, 200, topical.text)
            self.assertIn('альт', topical.json()['rendered'])
            self.assertNotIn('гитар', topical.json()['rendered'])
            provider.reset_mock()
            continued = client.post(path + '/context', headers=headers, json={
                'purpose': 'direct_answer', 'query': 'музыкальный инструмент', 'turn_id': 'turn',
                'anchor_packet_id': topical.json()['packet_id'],
                'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
            self.assertEqual(continued.status_code, 200, continued.text)
            self.assertIn('альт', continued.json()['rendered'])
            provider.assert_not_called()
            entered, release = Event(), Event()
            def delayed(*args):
                entered.set()
                if not release.wait(10):
                    raise TimeoutError('test did not release provider')
                return [[1, 0], [1, 0]]
            provider.return_value.embed_many.side_effect = delayed
            with ThreadPoolExecutor(max_workers=2) as pool:
                reading = pool.submit(client.post, path + '/context', headers=headers, json={
                    'purpose': 'direct_answer', 'query': 'музыкальный инструмент',
                    'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
                try:
                    self.assertTrue(entered.wait(10))
                    forgetting = pool.submit(client.post, path + '/commands',
                        headers=headers | {'Idempotency-Key': 'forget'}, json={
                            'op': 'forget', 'area': 'relation', 'if_version': corrected.json()['stamp']['version'],
                            'target': {'record_id': saved.json()['record_id']}})
                    time.sleep(0.2)
                    self.assertFalse(forgetting.done(), 'revocation acknowledged before provider call completed')
                finally:
                    release.set()
                self.assertEqual(reading.result(timeout=10).status_code, 200)
                forgotten = forgetting.result(timeout=10)
                self.assertEqual(forgotten.status_code, 200, forgotten.text)
        unrelated = client.post(path + '/context', headers=headers, json={
            'purpose': 'direct_answer', 'query': 'город',
            'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
        self.assertEqual(unrelated.status_code, 200, unrelated.text)
        self.assertNotIn('альт', unrelated.json()['rendered'])
        after = client.post(path + '/context', headers=headers, json={
            'purpose': 'direct_answer', 'query': 'instrument',
            'min_version': forgotten.json()['stamp']['version'],
            'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
        self.assertEqual(after.status_code, 200, after.text)
        self.assertNotIn('альт', after.json()['rendered'])
        self.assertNotIn('гитар', after.json()['rendered'])

    def test_reminder_write_requires_current_named_policy_and_user_source(self):
        import psycopg
        from services.memory.records import BasisNotAllowed, write_record
        dsn=f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        token='reminder-write-auth'
        due=datetime.now(timezone.utc).replace(microsecond=0)+timedelta(minutes=30)
        quiet=(due.hour+4)%24
        config={'memory_mode':'standard','allowed_memory_policies':['standard','reminders','quiet-now','read-previous','off'],
            'memory_policies':{'reminders':{'mode':'standard','reminders':{'create':True,'dispatch':True,
                'channels':['web'],'quiet_hours':{'zone':'UTC','start':f'{quiet:02}:00','end':f'{(quiet+1)%24:02}:00'}}},
                'quiet-now':{'mode':'standard','reminders':{'create':True,'dispatch':True,
                'channels':['web'],'quiet_hours':{'zone':'UTC','start':f'{due.hour:02}:00',
                                                  'end':f'{(due.hour+1)%24:02}:00'}}}}}
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db,{'app_id':token,'config_revision':1,'config':config,'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'backend',
                    'permissions':['session.open','memory.write_explicit','owner.manage','product.policy','product.dispatch'],'tenants':['studio']}})
            register_contact(db,{'app_id':token,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'},
                                                                              {'role':'persona','id':'p'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            app=create_app()
        client=TestClient(app)
        headers={'Authorization':'Bearer '+token,'Idempotency-Key':'open'}
        opened=client.post('/v1/sessions',headers=headers,json={'client_session':'same',
            'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
        self.assertEqual(opened.status_code,200,opened.text)
        session=opened.json()
        identity=app.state.credential_registry.authenticate('Bearer '+token)
        fact={'field':'remind','kind':'reminder_request','value':'notes','outcome':'planned',
              'when':{'precision':'instant','at':due.isoformat(),'zone':'UTC'},
              'deliver_before':(due+timedelta(minutes=10)).isoformat()}
        source={'id':'explicit','rev':1,'speaker':'u','origin':'conversation',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'Напомни проверить ноты'}
        command={'op':'remember','area':'relation','write_ref':session['write_ref'],'fact':fact,'basis':{'inline':source}}
        with psycopg.connect(dsn) as db:
            with self.assertRaises(BasisNotAllowed):
                write_record(db,identity,session['session_id'],command,'disabled')
            self.assertEqual(db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id=%s AND source_id='explicit'",(token,)).fetchone()[0],0)
        policy=client.post('/v1/sessions/'+session['session_id']+'/commands',headers=headers | {'Idempotency-Key':'policy'},
            json={'op':'set_policy','policy_ref':'reminders','if_version':0})
        self.assertEqual(policy.status_code,200,policy.text)
        command['write_ref']=policy.json()['write_ref']
        for label,modified in [('inference',source | {'origin':'inference'}),
                               ('import',source | {'origin':'import'}),
                               ('persona',source | {'speaker':'p'})]:
            with psycopg.connect(dsn) as db:
                with self.assertRaises(BasisNotAllowed):
                    write_record(db,identity,session['session_id'],command | {'basis':{'inline':modified}},label)
        with psycopg.connect(dsn) as db:
            receipt=write_record(db,identity,session['session_id'],command,'allowed',
                                 profile_baseline=(token,'studio','u',1,7))
            self.assertEqual(receipt['record_rev'],1)
            self.assertEqual(db.execute('SELECT owner_version FROM memory_source_profile_baselines WHERE source_id=%s',
                                        (receipt['source']['id'],)).fetchone(),(7,))
            self.assertEqual(db.execute('SELECT count(*) FROM memory_occurrences WHERE app_id=%s',(token,)).fetchone()[0],0)
        from services.memory.occurrence_candidates import due_candidates
        from services.memory.occurrence_attempts import AttemptConflict
        from services.memory.occurrence_dispatch import poll, claim, ack, OccurrenceNotFound
        from services.memory.profile_changes import _locked as real_locked
        def at_due(*args,**kwargs):
            locked=real_locked(*args,**kwargs)
            return locked[:3]+(due,)+locked[4:]
        with psycopg.connect(dsn) as db, patch('services.memory.occurrence_dispatch._locked',side_effect=at_due):
            polled=poll(db,identity,session['session_id'])
            self.assertEqual(len(polled['items']),1)
            self.assertNotIn('notes',str(polled))
        occurrence_path='/v1/sessions/'+session['session_id']+'/occurrences'
        def at_expired(*args,**kwargs):
            locked=real_locked(*args,**kwargs)
            return locked[:3]+(due+timedelta(minutes=11),)+locked[4:]
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_expired):
            late=client.post(occurrence_path,headers=headers,json={'action':'claim',
                'occurrence_id':polled['items'][0]['occurrence_id'],'record_rev':1,'attempt_id':'late'})
            self.assertEqual((late.status_code,late.json()['code']),(409,'occurrence_unavailable'))
        quiet_policy=client.post('/v1/sessions/'+session['session_id']+'/commands',
            headers=headers | {'Idempotency-Key':'quiet-now'},json={'op':'set_policy',
                'policy_ref':'quiet-now','if_version':receipt['stamp']['version']})
        self.assertEqual(quiet_policy.status_code,200,quiet_policy.text)
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_due):
            quiet_poll=client.post(occurrence_path,headers=headers,json={'action':'poll'})
            self.assertEqual(quiet_poll.status_code,200,quiet_poll.text)
            self.assertEqual(quiet_poll.json()['items'],[])
            quiet_claim=client.post(occurrence_path,headers=headers,json={'action':'claim',
                'occurrence_id':polled['items'][0]['occurrence_id'],'record_rev':1,'attempt_id':'quiet'})
            self.assertEqual((quiet_claim.status_code,quiet_claim.json()['code']),(409,'occurrence_unavailable'))
            self.assertNotIn('notes',quiet_claim.text)
        quiet_resume=client.post('/v1/sessions/'+session['session_id']+'/commands',
            headers=headers | {'Idempotency-Key':'quiet-resume'},json={'op':'set_policy',
                'policy_ref':'reminders','if_version':quiet_policy.json()['stamp']['version']})
        self.assertEqual(quiet_resume.status_code,200,quiet_resume.text)
        command['write_ref']=quiet_resume.json()['write_ref']
        with psycopg.connect(dsn) as db, db.transaction():
            self.assertEqual(due_candidates(db,identity,session['session_id'],due-timedelta(seconds=1)),[])
            items=due_candidates(db,identity,session['session_id'],due)
            self.assertEqual(len(items),1)
            self.assertEqual(items[0]['record_id'],receipt['record_id'])
        def attempt(key):
            return client.post(occurrence_path,headers=headers,json={'action':'claim',
                'occurrence_id':items[0]['occurrence_id'],'record_rev':1,'attempt_id':key})
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_due):
            with ThreadPoolExecutor(max_workers=2) as pool:
                attempts=list(pool.map(attempt,['attempt-a','attempt-b']))
            self.assertEqual(sorted(response.status_code for response in attempts),[200,409])
            winner=next(response.json() for response in attempts if response.status_code==200)
            loser=next(response for response in attempts if response.status_code==409)
            self.assertEqual(loser.json()['code'],'occurrence_unavailable')
            self.assertNotIn('notes',loser.text)
            self.assertEqual(winner['content'],'notes')
            retry=attempt(winner['attempt_id'])
            self.assertEqual(retry.status_code,200,retry.text)
            self.assertEqual(retry.json(),winner)
        other_token='reminder-write-auth-other'
        with psycopg.connect(dsn) as db:
            register(db,{'app_id':other_token,'config_revision':1,'config':config,'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(other_token.encode()).hexdigest(),'principal':'backend',
                    'permissions':['session.open','memory.write_explicit','owner.manage','product.policy',
                                   'product.dispatch'],'tenants':['studio']}})
            register_contact(db,{'app_id':other_token,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        other_headers={'Authorization':'Bearer '+other_token,'Idempotency-Key':'open'}
        other_open=client.post('/v1/sessions',headers=other_headers,json={'client_session':'same',
            'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
        self.assertEqual(other_open.status_code,200,other_open.text)
        other_session=other_open.json()['session_id']
        other_policy=client.post('/v1/sessions/'+other_session+'/commands',
            headers=other_headers | {'Idempotency-Key':'policy'},
            json={'op':'set_policy','policy_ref':'reminders','if_version':0})
        self.assertEqual(other_policy.status_code,200,other_policy.text)
        other_identity=app.state.credential_registry.authenticate('Bearer '+other_token)
        with psycopg.connect(dsn) as db:
            write_record(db,other_identity,other_session,command | {
                'write_ref':other_policy.json()['write_ref'],'fact':fact | {'value':'other notes'}},'allowed')
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_due):
            other_path='/v1/sessions/'+other_session+'/occurrences'
            response=client.post(other_path,headers=other_headers,json={'action':'poll'})
            self.assertEqual(response.status_code,200,response.text)
            other_due=response.json()['items']
            self.assertEqual(len(other_due),1)
            self.assertNotEqual(other_due[0]['occurrence_id'],items[0]['occurrence_id'])
            other_claim=client.post(other_path,headers=other_headers,json={'action':'claim',
                'occurrence_id':other_due[0]['occurrence_id'],'record_rev':1,'attempt_id':winner['attempt_id']})
            self.assertEqual(other_claim.status_code,200,other_claim.text)
            self.assertEqual(other_claim.json()['content'],'other notes')
            foreign=client.post(other_path,headers=other_headers,json={'action':'claim',
                'occurrence_id':items[0]['occurrence_id'],'record_rev':1,'attempt_id':winner['attempt_id']})
            self.assertEqual(foreign.status_code,404,foreign.text)
            foreign_ack=client.post(other_path,headers=other_headers,json={'action':'ack',
                'occurrence_id':items[0]['occurrence_id'],'attempt_id':winner['attempt_id'],
                'outcome':'delivered','channel_receipt':'foreign-receipt'})
            self.assertEqual(foreign_ack.status_code,404,foreign_ack.text)
        with psycopg.connect(dsn) as db, db.transaction():
            self.assertEqual(due_candidates(db,identity,session['session_id'],due),[])
        # A concurrent ack must wait on policy without holding the attempt:
        # claim follows policy -> record -> attempt, so the reverse order can
        # deadlock when an administrator also changes policy.
        def concurrent_ack():
            try:
                with psycopg.connect(dsn,application_name='reminder-ack-lock-test') as db, db.transaction():
                    ack(db,identity,session['session_id'],items[0]['occurrence_id'],winner['attempt_id'],'unknown')
                    raise RuntimeError('rollback test acknowledgement')
            except RuntimeError as exc:
                if str(exc) != 'rollback test acknowledgement':
                    raise
        with ThreadPoolExecutor(max_workers=1) as pool:
            with psycopg.connect(dsn) as db, db.transaction():
                db.execute('''SELECT 1 FROM memory_pair_policies WHERE app_id=%s FOR UPDATE''',(token,))
                future=pool.submit(concurrent_ack)
                for _ in range(200):
                    db.execute('SELECT pg_stat_clear_snapshot()')
                    waiting=db.execute('''SELECT 1 FROM pg_stat_activity WHERE application_name=%s
                        AND wait_event_type='Lock' ''',('reminder-ack-lock-test',)).fetchone()
                    if waiting:
                        break
                    time.sleep(.01)
                self.assertTrue(waiting,'ack did not wait on the policy')
                db.execute('''SELECT 1 FROM memory_occurrence_attempts WHERE app_id=%s AND attempt_id=%s
                    FOR UPDATE NOWAIT''',(token,winner['attempt_id'])).fetchone()
            future.result(timeout=5)
        # A separate reminder loses only its source; its old attempt may be
        # reconciled by receipt but must not create a new permission to send.
        with psycopg.connect(dsn) as db:
            source_record=write_record(db,identity,session['session_id'],{'op':'remember','area':'relation',
                'write_ref':command['write_ref'],'fact':fact | {'field':'source_revocation'},
                'basis':{'inline':source | {'id':'source-revoke','text':'Напомни об отдельном деле'}}},'source-record')
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_due):
            with psycopg.connect(dsn) as db:
                due_source=poll(db,identity,session['session_id'])['items']
                self.assertEqual(len(due_source),1)
                claim(db,identity,session['session_id'],due_source[0]['occurrence_id'],1,'source-attempt')
        source_forgotten=client.post('/v1/sessions/'+session['session_id']+'/commands',
            headers=headers | {'Idempotency-Key':'forget-source'},json={'op':'forget','area':'relation',
            'if_version':source_record['stamp']['version'],'target':{'source':source_record['source']}})
        self.assertEqual(source_forgotten.status_code,200,source_forgotten.text)
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_due):
            with psycopg.connect(dsn) as db, self.assertRaises(OccurrenceNotFound):
                claim(db,identity,session['session_id'],due_source[0]['occurrence_id'],1,'source-attempt')
            revoked_claim=client.post(occurrence_path,headers=headers,json={'action':'claim',
                'occurrence_id':due_source[0]['occurrence_id'],'record_rev':1,'attempt_id':'source-attempt'})
            self.assertEqual((revoked_claim.status_code,revoked_claim.json()['code']),(404,'not_found'))
            self.assertNotIn('notes',revoked_claim.text)
        with psycopg.connect(dsn) as db, self.assertRaises(AttemptConflict):
            ack(db,identity,session['session_id'],due_source[0]['occurrence_id'],'source-attempt','unknown')
        with psycopg.connect(dsn) as db, self.assertRaises(AttemptConflict):
            ack(db,identity,session['session_id'],due_source[0]['occurrence_id'],'source-attempt','not_sent')
        delivery={'action':'ack','occurrence_id':due_source[0]['occurrence_id'],
                  'attempt_id':'source-attempt','outcome':'delivered','channel_receipt':'channel-receipt'}
        delivered=client.post(occurrence_path,headers=headers,json=delivery)
        self.assertEqual(delivered.status_code,200,delivered.text)
        self.assertEqual(delivered.json()['state'],'delivered')
        self.assertNotIn('notes',delivered.text)
        repeated=client.post(occurrence_path,headers=headers,json=delivery)
        self.assertEqual(repeated.status_code,200,repeated.text)
        self.assertEqual(repeated.json(),delivered.json())
        moved_due=due+timedelta(minutes=1)
        moved_fact=fact | {'outcome':'moved','when':fact['when'] | {'at':moved_due.isoformat()}}
        moved_response=client.post('/v1/sessions/'+session['session_id']+'/commands',
            headers=headers | {'Idempotency-Key':'move'},json={'op':'revise','area':'relation',
                'write_ref':command['write_ref'],'if_version':source_forgotten.json()['stamp']['version'],
                'record_id':receipt['record_id'],'fact':moved_fact,'basis':{'inline':source | {
                    'id':'move','text':'Перенеси на другое время'}}})
        self.assertEqual(moved_response.status_code,200,moved_response.text)
        moved=moved_response.json()
        with psycopg.connect(dsn) as db, db.transaction():
            self.assertEqual(due_candidates(db,identity,session['session_id'],due),[])
            moved_items=due_candidates(db,identity,session['session_id'],moved_due)
            self.assertEqual(len(moved_items),1)
            self.assertNotEqual(moved_items[0]['occurrence_id'],items[0]['occurrence_id'])
            self.assertEqual(moved_items[0]['record_rev'],2)
        def at_moved(*args,**kwargs):
            locked=real_locked(*args,**kwargs)
            return locked[:3]+(moved_due,)+locked[4:]
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_moved):
            stale=client.post(occurrence_path,headers=headers,json={'action':'claim',
                'occurrence_id':items[0]['occurrence_id'],'record_rev':1,'attempt_id':winner['attempt_id']})
            self.assertEqual((stale.status_code,stale.json()['code']),(409,'occurrence_unavailable'))
            new_attempt=client.post(occurrence_path,headers=headers,json={'action':'claim',
                'occurrence_id':moved_items[0]['occurrence_id'],'record_rev':2,'attempt_id':'moved-attempt'})
            self.assertEqual(new_attempt.status_code,200,new_attempt.text)
            self.assertEqual(new_attempt.json()['content'],'notes')
        pause_live=client.post('/v1/sessions/'+session['session_id']+'/commands',
            headers=headers | {'Idempotency-Key':'pause-live'},json={'op':'set_policy',
            'policy_ref':'read-previous','if_version':moved['stamp']['version']})
        self.assertEqual(pause_live.status_code,200,pause_live.text)
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_moved):
            stopped_live=client.post(occurrence_path,headers=headers,json={'action':'claim',
                'occurrence_id':moved_items[0]['occurrence_id'],'record_rev':2,'attempt_id':'moved-attempt'})
            self.assertEqual((stopped_live.status_code,stopped_live.json()['code']),(403,'forbidden'))
            self.assertNotIn('notes',stopped_live.text)
        resumed=client.post('/v1/sessions/'+session['session_id']+'/commands',
            headers=headers | {'Idempotency-Key':'resume-live'},json={'op':'set_policy',
            'policy_ref':'reminders','if_version':pause_live.json()['stamp']['version']})
        self.assertEqual(resumed.status_code,200,resumed.text)
        command['write_ref']=resumed.json()['write_ref']
        cancelled_response=client.post('/v1/sessions/'+session['session_id']+'/commands',
            headers=headers | {'Idempotency-Key':'cancel'},json={'op':'revise','area':'relation',
                'write_ref':command['write_ref'],'if_version':resumed.json()['stamp']['version'],
                'record_id':receipt['record_id'],'fact':moved_fact | {'outcome':'cancelled'},
                'basis':{'inline':source | {'id':'cancel','text':'Отмени напоминание'}}})
        self.assertEqual(cancelled_response.status_code,200,cancelled_response.text)
        cancelled=cancelled_response.json()
        with psycopg.connect(dsn) as db, db.transaction():
            self.assertEqual(due_candidates(db,identity,session['session_id'],moved_due),[])
        forgotten=client.post('/v1/sessions/'+session['session_id']+'/commands',
            headers=headers | {'Idempotency-Key':'forget-reminder'},json={'op':'forget','area':'relation',
            'if_version':cancelled['stamp']['version'],'target':{'record_id':receipt['record_id']}})
        self.assertEqual(forgotten.status_code,200,forgotten.text)
        with patch('services.memory.occurrence_dispatch._locked',side_effect=at_moved):
            gone=client.post(occurrence_path,headers=headers,json={'action':'claim',
                'occurrence_id':moved_items[0]['occurrence_id'],'record_rev':2,'attempt_id':'moved-attempt'})
            self.assertEqual((gone.status_code,gone.json()['code']),(404,'not_found'))
        # Revoking the record alone, before any policy change, permits only
        # terminal reconciliation backed by a channel receipt.
        with psycopg.connect(dsn) as db, self.assertRaises(AttemptConflict):
            ack(db,identity,session['session_id'],moved_items[0]['occurrence_id'],'moved-attempt','unknown')
        with psycopg.connect(dsn) as db, self.assertRaises(AttemptConflict):
            ack(db,identity,session['session_id'],moved_items[0]['occurrence_id'],'moved-attempt','not_sent')
        paused=client.post('/v1/sessions/'+session['session_id']+'/commands',headers=headers | {'Idempotency-Key':'pause'},
            json={'op':'set_policy','policy_ref':'read-previous','if_version':forgotten.json()['stamp']['version']})
        self.assertEqual(paused.status_code,200,paused.text)
        stopped=client.post(occurrence_path,headers=headers,json={'action':'claim',
            'occurrence_id':items[0]['occurrence_id'],'record_rev':1,'attempt_id':winner['attempt_id']})
        self.assertEqual((stopped.status_code,stopped.json()['code']),(403,'forbidden'))
        with psycopg.connect(dsn) as db:
            with self.assertRaises(AttemptConflict):
                ack(db,identity,session['session_id'],items[0]['occurrence_id'],winner['attempt_id'],'unknown')
        with psycopg.connect(dsn) as db:
            with self.assertRaises(OccurrenceNotFound):
                ack(db,identity,'other-session',items[0]['occurrence_id'],winner['attempt_id'],'delivered','receipt')
        late_receipt={'action':'ack','occurrence_id':items[0]['occurrence_id'],
                      'attempt_id':winner['attempt_id'],'outcome':'delivered','channel_receipt':'receipt'}
        confirmed=client.post(occurrence_path,headers=headers,json=late_receipt)
        self.assertEqual(confirmed.status_code,200,confirmed.text)
        self.assertEqual(confirmed.json()['state'],'delivered')
        self.assertNotIn('notes',confirmed.text)
        repeated=client.post(occurrence_path,headers=headers,json=late_receipt)
        self.assertEqual(repeated.json(),confirmed.json())
        moved_receipt=client.post(occurrence_path,headers=headers,json=late_receipt | {
            'occurrence_id':moved_items[0]['occurrence_id'],'attempt_id':'moved-attempt',
            'channel_receipt':'moved-receipt'})
        self.assertEqual(moved_receipt.status_code,200,moved_receipt.text)
        self.assertEqual(moved_receipt.json()['state'],'delivered')
    def test_profile_recall_distinguishes_disabled_integration(self):
        import psycopg
        dsn=f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for token, enabled in [('profile-recall-off',False),('profile-recall-on',True)]:
                register(db,{'app_id':token,'config_revision':1,
                    'config':{'memory_mode':'standard','profile_integration':enabled},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','memory.search'],'tenants':['studio']}})
                register_contact(db,{'app_id':token,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                    'relation':'r','channel':'web','audience':'private'})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        for token, expected in [('profile-recall-off',403),('profile-recall-on',503)]:
            headers={'Authorization':'Bearer '+token,'Idempotency-Key':'open'}
            opened=client.post('/v1/sessions',headers=headers,json={'client_session':'chat',
                'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
            self.assertEqual(opened.status_code,200,opened.text)
            response=client.post('/v1/sessions/'+opened.json()['session_id']+'/recall',headers=headers,
                json={'purpose':'direct_answer','lookup':{'query':'music'},'filters':{'area':'profile'}})
            self.assertEqual(response.status_code,expected,response.text)

    def test_reminder_time_ambiguity_has_no_side_effects(self):
        import psycopg
        dsn=f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        token='reminder-time-check'
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db,{'app_id':token,'config_revision':1,'config':{'memory_mode':'standard'},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                'principal':'backend','permissions':['session.open','memory.write_explicit'],'tenants':['studio']}})
            register_contact(db,{'app_id':token,'tenant':'studio','principal':'backend','user':'u','persona':'p',
                'relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client=TestClient(create_app())
        headers={'Authorization':'Bearer '+token,'Idempotency-Key':'open'}
        opened=client.post('/v1/sessions',headers=headers,json={'client_session':'same',
            'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
        self.assertEqual(opened.status_code,200,opened.text)
        session=opened.json()
        fact={'field':'remind','kind':'reminder_request','value':'notes','outcome':'planned',
              'when':{'precision':'instant','at':'2026-12-05T09:00:00+07:00'},
              'deliver_before':'2026-12-05T09:10:00+07:00'}
        command={'op':'remember','area':'relation','write_ref':session['write_ref'],'fact':fact,
                 'basis':{'inline':{'id':'source','rev':1,'speaker':'u','origin':'form',
                 'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'notes'}}}
        path='/v1/sessions/'+session['session_id']+'/commands'
        for key,changes in [('missing-zone',{}),('empty-window',{'when':fact['when'] | {'zone':'Asia/Novosibirsk'},
                                             'deliver_before':'2026-12-05T09:00:00+07:00'})]:
            response=client.post(path,headers=headers | {'Idempotency-Key':key},
                                 json=command | {'fact':fact | changes})
            self.assertEqual((response.status_code,response.json()['code']),(422,'time_ambiguous'))
        # The walkthrough's unresolved reminder has neither a resolved time
        # nor a delivery deadline. It must request clarification without
        # creating the inline source or reserving a dispatch occurrence.
        unresolved_fact={key:value for key,value in fact.items() if key != 'deliver_before'}
        unresolved_fact['when']={'precision':'unknown'}
        unresolved=client.post(path,headers=headers | {'Idempotency-Key':'unresolved'},
                               json=command | {'fact':unresolved_fact})
        self.assertEqual((unresolved.status_code,unresolved.json()['code']),(422,'time_ambiguous'))
        valid=client.post(path,headers=headers | {'Idempotency-Key':'valid'},json=command | {
            'fact':fact | {'when':fact['when'] | {'zone':'Asia/Novosibirsk'}}})
        self.assertEqual(valid.status_code,403,valid.text)
        utc=client.post(path,headers=headers | {'Idempotency-Key':'valid-utc'},json=command | {
            'fact':fact | {'when':{'precision':'instant','at':'2026-12-05T02:00:00Z',
                                   'zone':'Asia/Novosibirsk'}}})
        self.assertEqual(utc.status_code,403,utc.text)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memory_records WHERE app_id=%s',(token,)).fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM memory_occurrences WHERE app_id=%s',(token,)).fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM memory_event_sources WHERE app_id=%s',(token,)).fetchone()[0],0)

    def test_unknown_legacy_publication_is_isolated_by_application(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for token in ('legacy-time-a', 'legacy-time-b'):
                register(db, {'app_id': token, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                    'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                    'principal': 'backend', 'permissions': ['session.open', 'memory.write_explicit',
                    'memory.search', 'owner.read'], 'tenants': ['studio']}})
                register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend',
                    'user': 'u7', 'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': 'u7'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        sessions, receipts = {}, {}
        now = datetime.now(timezone.utc).isoformat()
        for token in ('legacy-time-a', 'legacy-time-b'):
            headers = {'Authorization': 'Bearer ' + token, 'Idempotency-Key': 'open'}
            opened = client.post('/v1/sessions', headers=headers, json={'client_session': 'chat',
                'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}})
            self.assertEqual(opened.status_code, 200, opened.text)
            sessions[token] = opened.json()
            body = {'op': 'remember', 'area': 'relation', 'write_ref': opened.json()['write_ref'],
                'fact': {'field': 'colour', 'kind': 'stated_fact', 'value': 'violet'}, 'basis': {'inline': {
                'id': 'colour', 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': now,
                'modality': 'text', 'text': 'violet'}}}
            saved = client.post('/v1/sessions/' + opened.json()['session_id'] + '/commands', json=body,
                                headers=headers | {'Idempotency-Key': 'save'})
            self.assertEqual(saved.status_code, 200, saved.text)
            receipts[token] = saved.json()
        with psycopg.connect(dsn) as db:
            from services.memory.legacy_time_audit import unknown_counts
            before = unknown_counts(db)
            db.execute('UPDATE memory_record_revisions SET commit_transaction=NULL WHERE record_id=%s',
                       (receipts['legacy-time-a']['record_id'],))
            db.execute('''UPDATE memory_event_revisions r SET commit_transaction=NULL
                FROM memory_event_sources s WHERE s.service_id=%s AND
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
                =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,%s)''',
                (receipts['legacy-time-a']['source']['id'], receipts['legacy-time-a']['source']['rev']))
            after = unknown_counts(db)
            self.assertEqual(after['record_revisions'], before['record_revisions'] + 1)
            self.assertEqual(after['event_revisions'], before['event_revisions'] + 1)
        audit = subprocess.run([sys.executable, '-m', 'services.memory.legacy_time_audit'],
                               env=os.environ | {'DATABASE_URL': dsn}, capture_output=True, text=True, timeout=10)
        self.assertEqual(audit.returncode, 2, audit.stderr)
        self.assertEqual(json.loads(audit.stdout)['unknown_publication_times'], after)
        for token, expected in (('legacy-time-a', 503), ('legacy-time-b', 200)):
            sid = sessions[token]['session_id']
            headers = {'Authorization': 'Bearer ' + token}
            listing = client.get('/v1/sessions/' + sid + '/records', headers=headers)
            self.assertEqual(listing.status_code, expected, listing.text)
            historical = client.post('/v1/sessions/' + sid + '/recall', headers=headers,
                json={'lookup': {'query': 'violet'}, 'purpose': 'direct_answer',
                      'view': {'mode': 'known', 'known_at': datetime.now(timezone.utc).isoformat()}})
            self.assertEqual(historical.status_code, expected, historical.text)
            if expected == 200:
                self.assertEqual([hit['record_id'] for hit in historical.json()['hits']],
                                 [receipts[token]['record_id']])

    def test_receipt_uses_durable_commit_time_and_recovers_after_lost_ack(self):
        import psycopg
        from services.memory.commit_clock import CommitTimeUnavailable, persist_record_commit_time
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        token = 'records-commit-receipt'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'session.read', 'memory.write_explicit', 'memory.search', 'owner.manage', 'owner.read'],
                'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + token, 'Idempotency-Key': 'open'}
        opened = client.post('/v1/sessions', headers=headers, json={'client_session': 'chat',
            'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}})
        self.assertEqual(opened.status_code, 200, opened.text)
        session = opened.json()
        path = '/v1/sessions/' + session['session_id'] + '/commands'
        body = {'op': 'remember', 'area': 'relation', 'write_ref': session['write_ref'],
            'fact': {'field': 'colour', 'kind': 'stated_fact', 'value': 'violet'},
            'basis': {'inline': {'id': 'colour', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text', 'text': 'violet'}}}
        headers['Idempotency-Key'] = 'once'
        with patch('services.memory.commit_clock.persist_record_commit_time',
                   side_effect=CommitTimeUnavailable('simulated lost acknowledgement')):
            self.assertEqual(client.post(path, headers=headers, json=body).status_code, 503)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_records WHERE app_id=%s", (token,)).fetchone()[0], 1)
        response = client.post(path, headers=headers, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        receipt = response.json()
        self.assertEqual(client.post(path, headers=headers, json=body).json(), receipt)
        with psycopg.connect(dsn) as db:
            committed = db.execute('''SELECT l.committed_at, r.revised_at FROM memory_record_revisions r
                JOIN memory_commit_ledger l ON l.transaction_id=r.commit_transaction
                WHERE r.record_id=%s AND r.rev=%s''', (receipt['record_id'], receipt['record_rev'])).fetchone()
        self.assertIsNotNone(committed[0])
        self.assertEqual(datetime.fromisoformat(receipt['revised_at']), committed[0])
        self.assertGreaterEqual(committed[0], committed[1])
        with psycopg.connect(dsn) as locker:
            locker.execute('''SELECT l.transaction_id FROM memory_record_revisions r
                JOIN memory_commit_ledger l ON l.transaction_id=r.commit_transaction
                WHERE r.record_id=%s AND r.rev=%s FOR UPDATE OF l''',
                (receipt['record_id'], receipt['record_rev']))
            with psycopg.connect(dsn) as concurrent:
                concurrent.execute("SET LOCAL lock_timeout='100ms'")
                with self.assertRaises(psycopg.errors.LockNotAvailable):
                    persist_record_commit_time(concurrent, receipt['record_id'], receipt['record_rev'])
                concurrent.rollback()
        historical = client.post('/v1/sessions/' + session['session_id'] + '/recall',
            headers={'Authorization': 'Bearer ' + token}, json={'lookup': {'by_refs': [receipt['source']]},
            'purpose': 'direct_answer', 'view': {'mode': 'known', 'known_at': receipt['revised_at']}})
        self.assertEqual(historical.status_code, 200, historical.text)
        self.assertTrue(historical.json()['hits'], historical.text)
        listing = client.get('/v1/sessions/' + session['session_id'] + '/records',
            headers={'Authorization': 'Bearer ' + token})
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(datetime.fromisoformat(listing.json()['items'][0]['revised_at']), committed[0])
        self.assertEqual(datetime.fromisoformat(listing.json()['items'][0]['basis'][0]['recorded_at']), committed[0])
        mention_body = {'op': 'set_mention', 'area': 'relation', 'record_id': receipt['record_id'],
                        'if_version': receipt['stamp']['version'], 'initiative': 'deny'}
        headers['Idempotency-Key'] = 'mention'
        mention = client.post(path, headers=headers, json=mention_body)
        self.assertEqual(mention.status_code, 200, mention.text)
        self.assertEqual(client.post(path, headers=headers, json=mention_body).json(), mention.json())
        with psycopg.connect(dsn) as db:
            mention_time = db.execute('''SELECT l.committed_at FROM memory_record_revisions r
                JOIN memory_commit_ledger l ON l.transaction_id=r.commit_transaction
                WHERE r.record_id=%s AND r.rev=%s''',
                (mention.json()['record_id'], mention.json()['record_rev'])).fetchone()[0]
        self.assertIsNotNone(mention_time)
        self.assertEqual(datetime.fromisoformat(mention.json()['revised_at']), mention_time)

    def test_transactional_facts_basis_and_revision(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app in ('records-a', 'records-b'):
                register(db, {'app_id': app, 'config_revision': 1, 'config': {'memory_mode': 'standard', 'allowed_memory_policies': ['standard', 'off']},
                    'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(),
                    'principal': 'backend', 'permissions': ['session.open', 'session.read', 'memory.write_explicit', 'owner.manage', 'owner.read', 'memory.search', 'memory.context', 'context.read', 'product.policy'],
                    'tenants': ['studio']}})
                contact = {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                    'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': 'u7'}]}
                register_contact(db, contact)
                register_contact(db, contact | {'scene': 'story'})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            app = create_app()
        client = TestClient(app)
        def open_session(token):
            response = client.post('/v1/sessions', headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': 'open'},
                json={'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()
        first, other = open_session('records-a'), open_session('records-b')
        def command(token, sid, body, key):
            return client.post('/v1/sessions/' + sid + '/commands', json=body,
                headers={'Authorization': 'Bearer ' + token, 'Idempotency-Key': key})
        def records(token, sid, version=0):
            return client.get('/v1/sessions/' + sid + '/records', params={'min_version': version},
                              headers={'Authorization': 'Bearer ' + token})
        def recall(token, sid, ref, **extra):
            return client.post('/v1/sessions/' + sid + '/recall',
                json={'lookup': {'by_refs': [ref]}, 'purpose': 'direct_answer'} | extra,
                headers={'Authorization': 'Bearer ' + token})
        now = datetime.now(timezone.utc).isoformat()
        request = Remember.model_validate({'op': 'remember', 'area': 'relation', 'write_ref': first['write_ref'],
            'fact': {'field': 'format', 'value': 'short', 'kind': 'stated_preference'},
            'basis': {'inline': {'id': 'form1', 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': now,
                                 'modality': 'structured', 'text': 'Короткие ответы'}}}).model_dump(mode='json', by_alias=True, exclude_none=True)
        result = command('records-a', first['session_id'], request, 'one')
        self.assertEqual(result.status_code, 200, result.text)
        saved = result.json()
        self.assertEqual(saved['record_rev'], 1)
        self.assertEqual(saved['stamp']['version'], 1)
        self.assertEqual(command('records-a', first['session_id'], request, 'one').json(), saved)
        listing = records('records-a', first['session_id'], 1)
        self.assertEqual(listing.status_code, 200, listing.text)
        self.assertEqual(listing.json()['items'][0]['fact']['value'], 'short')
        self.assertEqual(listing.json()['items'][0]['basis'][0]['excerpt'], 'Короткие ответы')
        def search(text, token='records-a', sid=first['session_id']):
            return client.post('/v1/sessions/' + sid + '/recall', headers={'Authorization': 'Bearer ' + token},
                               json={'lookup': {'query': text}, 'purpose': 'direct_answer'})
        def context(token='records-a', sid=first['session_id'], **extra):
            return client.post('/v1/sessions/' + sid + '/context', headers={'Authorization':'Bearer '+token},
                 json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}} | extra)
        from services.memory.engine_queue import register_outbox
        with psycopg.connect(dsn) as db:
            register_outbox(db)
            bank,document=db.execute('''UPDATE memory_engine_jobs SET status='published'
              WHERE source_id=%s RETURNING bank_id,document_id''',(saved['source']['id'],)).fetchone()
            from services.common.tests.engine_fixtures import pin_published
            pin_published(db)
            from services.memory.engine_windows import capture_window
            from services.memory.engine_window_worker import enqueue_window
            window=capture_window(db,('records-a','studio','u7','mira'),bank)
            self.assertTrue(enqueue_window(db,window))
            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(window,))
            snapshot_bank=db.execute('SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()[0]
            db.execute('''UPDATE applications SET config=jsonb_set(config,'{consolidation}',
              '{"enabled":true}'::jsonb) WHERE app_id='records-a' ''')
        with patch.dict(os.environ,{'HINDSIGHT_API_URL':'http://unused'}), \
             patch('services.memory.hindsight.Hindsight.summary',return_value='Старая проверочная сводка'):
            summarized=context(query='ответы')
            self.assertEqual(summarized.status_code,200,summarized.text)
            self.assertIn('Старая проверочная сводка',summarized.json()['rendered'])
            self.assertEqual(len(next(b for b in summarized.json()['blocks'] if b['kind']=='summary')['evidence']),1)
            self.assertNotIn('Старая проверочная сводка',context('records-b',other['session_id'],query='формат').json()['rendered'])
        with patch('services.memory.engine_summaries.fetch_summaries',
                   return_value=[(window,snapshot_bank,'Чужая проверочная сводка')]):
            foreign_summary=context('records-b',other['session_id'],query='ответы')
            self.assertEqual(foreign_summary.status_code,200,foreign_summary.text)
            self.assertNotIn('Чужая проверочная сводка',foreign_summary.json()['rendered'])
        with patch('services.memory.engine_search.search_hindsight',return_value=[(bank,document)]):
            semantic=search('лаконичность')
            self.assertEqual(semantic.status_code,200,semantic.text)
            self.assertEqual([h['text'] for h in semantic.json()['hits']],['Короткие ответы'])
            self.assertEqual(search('лаконичность','records-b',other['session_id']).json()['hits'],[])
            self.assertIn('Короткие ответы',str(context(query='лаконичность').json()['blocks']))
        packet = context(turn_id='turn-1')
        self.assertEqual(packet.status_code,200,packet.text)
        self.assertEqual(packet.json()['blocks'][0]['record_id'],saved['record_id'])
        self.assertEqual(packet.json()['blocks'][0]['use'],'apply_silently')
        self.assertIn('short',packet.json()['rendered'])
        self.assertNotIn('short',packet.json()['instructions'])
        anchor = packet.json()['packet_id']
        def turn_inputs(packet_id, turn_id='turn-1', token='records-a', sid=first['session_id']):
            return client.post('/v1/sessions/' + sid + '/turn-inputs', headers={'Authorization':'Bearer '+token},
                               json={'turn_id':turn_id,'packet_id':packet_id})
        typed = turn_inputs(anchor)
        self.assertEqual(typed.status_code,200,typed.text)
        self.assertEqual(typed.json()['inputs'],[{'block_index':0,'area':'relation','field':'format',
                                                  'value':'short','qualifier':{},'use':'apply_silently'}])
        # Populate unrelated valid rows as a database fixture without changing
        # the packet's version. A targeted reread must not scan or reject them.
        with psycopg.connect(dsn) as db:
            db.execute('''INSERT INTO memory_records
              (record_id,app_id,tenant_id,user_id,persona_id,scene_key,branch,area,current_rev,initiative)
              SELECT 'fixture_'||n,m.app_id,m.tenant_id,m.user_id,m.persona_id,m.scene_key,m.branch,
                     m.area,1,m.initiative FROM memory_records m CROSS JOIN generate_series(1,520) n
              WHERE m.record_id=%s''',(saved['record_id'],))
            db.execute('''INSERT INTO memory_record_revisions(record_id,rev,version,fact,actor,source_status)
              SELECT f.record_id,1,r.version,jsonb_set(r.fact,'{kind}','"stated_fact"'::jsonb),
                     r.actor,r.source_status FROM memory_records f
              JOIN memory_record_revisions r ON r.record_id=%s AND r.rev=1 WHERE f.record_id LIKE $$fixture_%%$$''',
              (saved['record_id'],))
            db.execute('''INSERT INTO memory_record_basis(record_id,record_rev,source_id,source_rev)
              SELECT f.record_id,1,b.source_id,b.source_rev FROM memory_records f
              JOIN memory_record_basis b ON b.record_id=%s AND b.record_rev=1
              WHERE f.record_id LIKE $$fixture_%%$$''',(saved['record_id'],))
        large=turn_inputs(anchor)
        self.assertEqual(large.status_code,200,large.text)
        self.assertEqual(large.json()['inputs'],typed.json()['inputs'])
        large_context=context(turn_id='large-history')
        self.assertEqual(large_context.status_code,200,large_context.text)
        self.assertEqual(large_context.json()['blocks'][0]['record_id'],saved['record_id'])
        self.assertIn('short',large_context.json()['rendered'])
        historical=recall('records-a',first['session_id'],saved['source'],
                          view={'mode':'at','valid_at':now},filters={'kinds':['stated_preference']})
        self.assertEqual(historical.status_code,200,historical.text)
        self.assertEqual([h['record_id'] for h in historical.json()['hits']],[saved['record_id']])
        # Thousands of filtered candidates must not prevent finding a later
        # matching change. These synthetic rows deliberately precede the real ID.
        with psycopg.connect(dsn) as db:
            db.execute('''INSERT INTO memory_records
              (record_id,app_id,tenant_id,user_id,persona_id,scene_key,branch,area,current_rev,initiative)
              SELECT 'fixture_'||n,m.app_id,m.tenant_id,m.user_id,m.persona_id,m.scene_key,m.branch,
                     m.area,1,m.initiative FROM memory_records m CROSS JOIN generate_series(521,4200) n
              WHERE m.record_id=%s''',(saved['record_id'],))
            db.execute('''INSERT INTO memory_record_revisions(record_id,rev,version,fact,actor,source_status)
              SELECT f.record_id,1,r.version,jsonb_set(r.fact,'{kind}','"stated_fact"'::jsonb),
                     r.actor,r.source_status FROM memory_records f
              JOIN memory_record_revisions r ON r.record_id=%s AND r.rev=1
              WHERE f.record_id LIKE $$fixture_%%$$ AND NOT EXISTS
                (SELECT 1 FROM memory_record_revisions old WHERE old.record_id=f.record_id)''',
              (saved['record_id'],))
        large_changes=recall('records-a',first['session_id'],saved['source'],
                             view={'mode':'changes','since_version':0},
                             filters={'kinds':['stated_preference']})
        self.assertEqual(large_changes.status_code,200,large_changes.text)
        self.assertEqual([h['record_id'] for h in large_changes.json()['hits']],[saved['record_id']])
        with psycopg.connect(dsn) as db:
            db.execute("DELETE FROM memory_record_basis WHERE record_id LIKE 'fixture_%%'")
            db.execute("DELETE FROM memory_record_revisions WHERE record_id LIKE 'fixture_%%'")
            db.execute("DELETE FROM memory_records WHERE record_id LIKE 'fixture_%%'")
        self.assertEqual(turn_inputs(anchor,'different').json()['code'],'stale_context')
        self.assertEqual(turn_inputs(anchor,token='records-b',sid=other['session_id']).json()['code'],'stale_context')
        continued = context(turn_id='turn-1',anchor_packet_id=anchor)
        self.assertEqual(continued.status_code,200,continued.text)
        self.assertEqual(continued.json()['clock'],packet.json()['clock'])
        self.assertEqual(continued.json()['expires_at'],packet.json()['expires_at'])
        self.assertEqual(context(turn_id='different',anchor_packet_id=anchor).json()['code'],'stale_context')
        anchored_search = {'lookup':{'query':'короткий ответ'},'purpose':'direct_answer',
                           'turn_id':'turn-1','anchor_packet_id':anchor}
        found_anchor = client.post('/v1/sessions/' + first['session_id'] + '/recall',
                                   headers={'Authorization':'Bearer records-a'},json=anchored_search)
        self.assertEqual(found_anchor.status_code,200,found_anchor.text)
        self.assertEqual(found_anchor.json()['clock'],packet.json()['clock'])
        self.assertEqual([hit['text'] for hit in found_anchor.json()['hits']],['Короткие ответы'])
        self.assertEqual(context('records-b',other['session_id'],turn_id='turn-1',anchor_packet_id=anchor).json()['code'],'stale_context')
        with psycopg.connect(dsn) as db:
            db.execute("DELETE FROM memory_speaker_grants WHERE app_id='records-a' AND scene_key='story'")
            db.execute("DELETE FROM memory_scope_grants WHERE app_id='records-a' AND scene_key='story'")
            register_contact(db, {'app_id':'records-a','tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'pair','channel':'web','audience':'private','scene':'story',
                'speakers':[{'role':'user','id':'u7'}]})
        self.assertEqual(context(turn_id='turn-1',anchor_packet_id=anchor).json()['code'],'stale_context')
        self.assertEqual(turn_inputs(anchor).json()['code'],'stale_context')
        anchor = context(turn_id='turn-1').json()['packet_id']
        expired = context(turn_id='turn-expired').json()['packet_id']
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE memory_context_packets SET as_of=clock_timestamp()-interval '2 minutes', expires_at=clock_timestamp()-interval '1 minute' WHERE packet_id=%s", (expired,))
        self.assertEqual(context(turn_id='turn-expired',anchor_packet_id=expired).json()['code'],'stale_context')
        with psycopg.connect(dsn) as db:
            db.execute('''INSERT INTO memory_record_cursors
              (cursor_id,app_id,tenant_id,principal,session_id,version,policy_epoch,branch_rev,after_record_id,expires_at,
               credential_digest,config_revision,grant_fingerprint)
              SELECT 'expired-test',app_id,tenant_id,principal,session_id,version,policy_epoch,branch_rev,'',expires_at,
               credential_digest,config_revision,grant_fingerprint
              FROM memory_context_packets WHERE packet_id=%s''',(expired,))
            db.execute('''INSERT INTO memory_changes_cursors
              (cursor_id,app_id,tenant_id,user_id,persona_id,principal,credential_digest,session_id,
               config_revision,version,policy_epoch,branch_rev,grant_fingerprint,request_digest,
               as_of,expires_at,after_version,after_record_id)
              SELECT 'expired-test',app_id,tenant_id,user_id,persona_id,principal,credential_digest,session_id,
               config_revision,version,policy_epoch,branch_rev,grant_fingerprint,grant_fingerprint,
               as_of,expires_at,0,'' FROM memory_context_packets WHERE packet_id=%s''',(expired,))
            from services.memory.housekeeping import cleanup_expired
            # Earlier tests may have left their own expired cursors in this
            # shared database. Drain bounded batches before checking ours.
            removed=0
            for _ in range(100):
                count=cleanup_expired(db,1)
                removed+=count
                if count==0:
                    break
            self.assertGreaterEqual(removed,3)
            for table,key in [('memory_context_packets',expired),('memory_record_cursors','expired-test'),
                              ('memory_changes_cursors','expired-test')]:
                column='packet_id' if table=='memory_context_packets' else 'cursor_id'
                from psycopg import sql
                self.assertIsNone(db.execute(sql.SQL('SELECT 1 FROM {} WHERE {}=%s').format(
                    sql.Identifier(table),sql.Identifier(column)),(key,)).fetchone())
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_context_packets WHERE packet_id=%s',(anchor,)).fetchone())
            self.assertIsNone(db.execute('SELECT 1 FROM memory_context_packet_blocks WHERE packet_id=%s',(expired,)).fetchone())
        self.assertEqual(context(turn_id='turn-expired',anchor_packet_id=expired).json()['code'],'stale_context')
        self.assertEqual(turn_inputs(anchor).status_code,200)
        anchor = context(turn_id='turn-1').json()['packet_id']
        anchored_search['anchor_packet_id'] = anchor
        self.assertEqual(context(budget={'tokens':1,'encoding':'o200k_base'}).json()['code'],'budget_too_small')
        self.assertEqual(context(min_version=999).status_code,503)
        self.assertEqual(context('records-b',other['session_id']).json()['blocks'],[])
        found = search('короткий ответ')
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual([hit['text'] for hit in found.json()['hits']], ['Короткие ответы'])
        self.assertEqual(search('короткий ответ', 'records-b', other['session_id']).json()['hits'], [])
        self.assertEqual(recall('records-a', first['session_id'], saved['source'], min_version=1).json()['hits'][0]['text'], 'Короткие ответы')
        self.assertEqual(recall('records-a', first['session_id'], saved['source'], filters={'event_before': now}).json()['hits'], [])
        self.assertEqual(recall('records-b', other['session_id'], saved['source']).json()['hits'], [])
        self.assertEqual(recall('records-a', first['session_id'], saved['source'] | {'authority': 'client'}).json()['code'], 'invalid_event')
        self.assertEqual(recall('records-a', first['session_id'], saved['source'], min_version=999).status_code, 503)
        self.assertEqual(records('records-b', other['session_id']).json()['items'], [])
        foreign = request | {'write_ref': other['write_ref'], 'basis': {'refs': [saved['source']]}}
        self.assertEqual(command('records-b', other['session_id'], foreign, 'foreign').status_code, 403)
        with psycopg.connect(dsn) as db:
            before_fix = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        revised_request = Revise.model_validate({'op': 'revise', 'if_version': 1, 'record_id': saved['record_id'],
            'area': 'relation', 'write_ref': first['write_ref'],
            'fact': {'field': 'format', 'value': 'detailed', 'kind': 'stated_preference'},
            'basis': {'inline': {'id': 'form2', 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': now,
                                 'modality': 'structured', 'text': 'Теперь подробнее'}}}).model_dump(mode='json', by_alias=True, exclude_none=True)
        revised_result = command('records-a', first['session_id'], revised_request, 'revise')
        self.assertEqual(revised_result.status_code, 200, revised_result.text)
        revised = revised_result.json()
        self.assertEqual(context(turn_id='turn-1',anchor_packet_id=anchor).json()['code'],'stale_context')
        self.assertEqual(turn_inputs(anchor).json()['code'],'stale_context')
        self.assertEqual(client.post('/v1/sessions/' + first['session_id'] + '/recall',
                         headers={'Authorization':'Bearer records-a'},json=anchored_search).json()['code'],'stale_context')
        self.assertEqual(revised['record_id'], saved['record_id'])
        self.assertEqual(revised['record_rev'], 2)
        self.assertEqual(revised['stamp']['version'], 2)
        revised_packet = context(min_version=2)
        self.assertEqual(revised_packet.status_code,200,revised_packet.text)
        self.assertIn('detailed',revised_packet.json()['rendered'])
        self.assertNotIn('short',revised_packet.json()['rendered'])
        with patch.dict(os.environ,{'HINDSIGHT_API_URL':'http://unused'}), \
             patch('services.memory.hindsight.Hindsight.summary',return_value='Старая проверочная сводка'):
            self.assertNotIn('Старая проверочная сводка',context(query='формат').json()['rendered'])
        retained = context(already_present=[revised['source']])
        self.assertIn('detailed',retained.json()['rendered'])
        self.assertEqual(search('короткий ответ').json()['hits'], [])
        with patch('services.memory.engine_search.search_hindsight',return_value=[(bank,document)]):
            self.assertEqual(search('лаконичность').json()['hits'],[])
            self.assertNotIn('Короткие ответы',context(query='лаконичность').json()['rendered'])
        self.assertEqual(recall('records-a', first['session_id'], saved['source']).json()['hits'], [])
        historical_ref = recall('records-a', first['session_id'], saved['source'],
                                view={'mode':'known','known_at':before_fix})
        self.assertEqual([h['text'] for h in historical_ref.json()['hits']], ['Короткие ответы'])
        historical_request = {'lookup':{'query':'короткий ответ'},'purpose':'direct_answer',
                              'view':{'mode':'known','known_at':before_fix}}
        historical = client.post('/v1/sessions/' + first['session_id'] + '/recall',
                                 headers={'Authorization':'Bearer records-a'},json=historical_request)
        self.assertEqual(historical.status_code,200,historical.text)
        self.assertEqual([h['text'] for h in historical.json()['hits']],['Короткие ответы'])
        self.assertEqual(client.post('/v1/sessions/' + other['session_id'] + '/recall',
                         headers={'Authorization':'Bearer records-b'},json=historical_request).json()['hits'],[])
        self.assertEqual([h['text'] for h in search('подробнее').json()['hits']], ['Теперь подробнее'])
        self.assertEqual(records('records-a', first['session_id'], 2).json()['items'][0]['fact']['value'], 'detailed')
        self.assertEqual(records('records-a', first['session_id'], 3).status_code, 503)
        with psycopg.connect(dsn) as db:
            row = db.execute('''SELECT r.fact->>'value' FROM memory_records m JOIN memory_record_revisions r
              ON (r.record_id,r.rev)=(m.record_id,m.current_rev) WHERE m.record_id=%s''', (saved['record_id'],)).fetchone()
            self.assertEqual(row[0], 'detailed')
        deny = {'op': 'set_mention', 'area': 'relation', 'record_id': saved['record_id'],
                'if_version': revised['stamp']['version'], 'initiative': 'deny'}
        denied = command('records-a', first['session_id'], deny, 'deny')
        self.assertEqual(denied.status_code, 200, denied.text)
        self.assertEqual(denied.json()['record_rev'], 3)
        self.assertEqual(command('records-a', first['session_id'], deny, 'deny').json(), denied.json())
        self.assertEqual(command('records-a', first['session_id'], deny | {'record_id': 'unknown'}, 'deny').json()['code'], 'idempotency_conflict')
        self.assertTrue(recall('records-a', first['session_id'], revised['source']).json()['hits'])
        self.assertEqual(recall('records-a', first['session_id'], revised['source'], purpose='initiative').json()['hits'], [])
        initiative = client.post('/v1/sessions/' + first['session_id'] + '/recall',
            headers={'Authorization':'Bearer records-a'}, json={'lookup':{'query':'подробнее'},'purpose':'initiative'})
        self.assertEqual(initiative.json()['hits'], [])
        self.assertEqual(records('records-a', first['session_id']).json()['items'][0]['initiative'], 'deny')
        self.assertEqual(context(purpose='initiative',query='подробнее').json()['blocks'],[])
        allow = deny | {'if_version': denied.json()['stamp']['version'], 'initiative': 'allow'}
        allowed = command('records-a', first['session_id'], allow, 'allow')
        self.assertEqual(allowed.status_code, 200, allowed.text)
        self.assertTrue(recall('records-a', first['session_id'], revised['source'], purpose='initiative').json()['hits'])
        pre_forget = context(turn_id='turn-delete').json()['packet_id']
        with psycopg.connect(dsn) as db:
            register_outbox(db)
            db.execute("UPDATE memory_engine_jobs SET status='published' WHERE source_id=%s",(revised['source']['id'],))
            pin_published(db)
            fresh=capture_window(db,('records-a','studio','u7','mira'),bank)
            self.assertTrue(enqueue_window(db,fresh))
            db.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s",(fresh,))
        old_summary = 'Пользователь попросил: Теперь подробнее'
        with patch.dict(os.environ,{'HINDSIGHT_API_URL':'http://unused'}), \
             patch('services.memory.hindsight.Hindsight.summary',return_value=old_summary):
            before_race = context(query='подробнее')
            self.assertEqual(before_race.status_code,200,before_race.text)
            self.assertIn(old_summary,before_race.json()['rendered'])
        def withdraw_during_fetch(_bank):
            nonlocal forget
            forget = client.post('/v1/sessions/' + first['session_id'] + '/commands',
                headers={'Authorization': 'Bearer records-a', 'Idempotency-Key': 'forget'},
                json={'op':'forget','if_version':allowed.json()['stamp']['version'],'area':'relation',
                      'target':{'source':revised['source']}})
            return old_summary
        forget=None
        with patch.dict(os.environ,{'HINDSIGHT_API_URL':'http://unused'}), \
             patch('services.memory.hindsight.Hindsight.summary',side_effect=withdraw_during_fetch):
            after_race=context(query='подробнее')
            self.assertEqual(after_race.status_code,200,after_race.text)
            self.assertNotIn(old_summary,after_race.json()['rendered'])
        with patch.dict(os.environ,{'HINDSIGHT_API_URL':'http://unused'}), \
             patch('services.memory.hindsight.Hindsight.summary',return_value=old_summary):
            self.assertNotIn(old_summary,context(query='подробнее').json()['rendered'])
        self.assertEqual(forget.status_code, 200, forget.text)
        self.assertEqual(context(turn_id='turn-delete',anchor_packet_id=pre_forget).json()['code'],'stale_context')
        self.assertEqual(turn_inputs(pre_forget,'turn-delete').json()['code'],'stale_context')
        self.assertEqual(command('records-a', first['session_id'], revised_request, 'revise').json()['code'], 'stale_context')
        self.assertEqual(search('подробнее').json()['hits'], [])
        self.assertEqual(context(query='подробнее').json()['blocks'],[])
        self.assertEqual([h['text'] for h in client.post('/v1/sessions/' + first['session_id'] + '/recall',
                         headers={'Authorization':'Bearer records-a'},json=historical_request).json()['hits']],['Короткие ответы'])
        self.assertEqual(records('records-a', first['session_id'], forget.json()['stamp']['version']).json()['items'], [])
        self.assertEqual(recall('records-a', first['session_id'], revised['source']).json()['hits'], [])
        def new_fact(n):
            return request | {'fact': {'field': 'field' + str(n), 'value': 'value' + str(n), 'kind': 'stated_fact'},
                'basis': {'inline': request['basis']['inline'] | {'id': 'form-page-' + str(n)}}}
        page_sources, page_records = [], []
        for n in (1, 2):
            result = command('records-a', first['session_id'], new_fact(n), 'page-' + str(n))
            self.assertEqual(result.status_code, 200, result.text)
            page_sources.append(result.json()['source'])
            page_records.append(result.json()['record_id'])
        headers = {'Authorization': 'Bearer records-a'}
        path = '/v1/sessions/' + first['session_id'] + '/records'
        page1 = client.get(path, params={'limit': 1}, headers=headers)
        self.assertEqual(page1.status_code, 200, page1.text)
        cursor = page1.json()['next_cursor']
        self.assertIsNotNone(cursor)
        page2 = client.get(path, params={'limit': 1, 'cursor': cursor}, headers=headers)
        self.assertEqual(page2.status_code, 200, page2.text)
        self.assertNotEqual(page1.json()['items'][0]['record_id'], page2.json()['items'][0]['record_id'])
        self.assertIsNone(page2.json()['next_cursor'])
        with psycopg.connect(dsn) as db:
            revision, config = db.execute("SELECT config_revision,config FROM applications WHERE app_id='records-a'").fetchone()
            register(db, {'app_id':'records-a','config_revision':revision,'config':config,'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(b'records-a-rotated').hexdigest(),
                              'principal':'backend','permissions':['owner.read'],'tenants':['studio']}})
        rotated = client.get(path,params={'cursor':cursor},headers={'Authorization':'Bearer records-a-rotated'})
        self.assertEqual((rotated.status_code,rotated.json()['code']),(409,'stale_context'))
        self.assertEqual(client.get(path,params={'limit':1},headers={'Authorization':'Bearer records-a-rotated'}).status_code,200)
        denied = client.get('/v1/sessions/' + other['session_id'] + '/records',
                            params={'cursor': cursor}, headers={'Authorization': 'Bearer records-b'})
        self.assertEqual(denied.json()['code'], 'stale_context')
        with psycopg.connect(dsn) as db:
            db.execute("DELETE FROM memory_speaker_grants WHERE app_id='records-a' AND scene_key='story'")
            db.execute("DELETE FROM memory_scope_grants WHERE app_id='records-a' AND scene_key='story'")
        self.assertEqual(client.get(path, params={'cursor': cursor}, headers=headers).json()['code'], 'stale_context')
        with psycopg.connect(dsn) as db:
            register_contact(db, {'app_id':'records-a','tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'pair','channel':'web','audience':'private','scene':'story',
                'speakers':[{'role':'user','id':'u7'}]})
        self.assertEqual(client.get(path, params={'cursor': cursor}, headers=headers).json()['code'], 'stale_context')
        self.assertEqual(client.get(path, params={'limit': 1}, headers=headers).status_code, 200)
        from services.memory.packets import grant_fingerprint
        identity = client.app.state.credential_registry.authenticate('Bearer records-a')
        scope = ('records-a','studio','u7','mira')
        with psycopg.connect(dsn) as reader:
            before = grant_fingerprint(reader,identity,scope)
            with psycopg.connect(dsn) as writer:
                writer.execute("SET LOCAL lock_timeout='100ms'")
                with self.assertRaises(psycopg.errors.LockNotAvailable):
                    writer.execute('''INSERT INTO memory_scope_grants
                      (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch)
                      VALUES ('records-a','studio','backend','u7','mira','web','private','concurrent','main')''')
                writer.rollback()
        with psycopg.connect(dsn) as writer:
            writer.execute('''INSERT INTO memory_scope_grants
              (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch)
              VALUES ('records-a','studio','backend','u7','mira','web','private','concurrent','main')''')
        with psycopg.connect(dsn) as reader:
            self.assertNotEqual(grant_fingerprint(reader,identity,scope),before)
        added = command('records-a', first['session_id'], new_fact(3), 'page-3')
        self.assertEqual(added.status_code, 200)
        self.assertEqual(client.get(path, params={'cursor': cursor}, headers=headers).json()['code'], 'stale_context')
        def competing(n):
            body = new_fact(10 + n)
            body.update({'op': 'revise', 'if_version': added.json()['stamp']['version'], 'record_id': added.json()['record_id']})
            return command('records-a', first['session_id'], body, 'compete-' + str(n))
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(competing, (1, 2)))
        self.assertEqual(sorted(result.status_code for result in results), [200, 409])
        winner = next(result.json() for result in results if result.status_code == 200)
        forget_record = {'op': 'forget', 'if_version': winner['stamp']['version'], 'area': 'relation',
                         'target': {'record_id': added.json()['record_id']}}
        forgotten = command('records-a', first['session_id'], forget_record, 'forget-record')
        self.assertEqual(forgotten.status_code, 200, forgotten.text)
        self.assertEqual(command('records-a', first['session_id'], forget_record, 'forget-record').json(), forgotten.json())
        visible = records('records-a', first['session_id'], forgotten.json()['stamp']['version']).json()['items']
        self.assertEqual(len(visible), 2)
        self.assertNotIn(added.json()['record_id'], [item['record_id'] for item in visible])
        reused = new_fact(9) | {'basis': {'refs': [added.json()['source']]}}
        self.assertEqual(command('records-a', first['session_id'], reused, 'reuse-deleted-basis').status_code, 403)
        self.assertEqual(command('records-a', first['session_id'], new_fact(3), 'page-3').status_code, 409)
        self.assertEqual(recall('records-a', first['session_id'], added.json()['source']).json()['hits'], [])
        with psycopg.connect(dsn) as db:
            redacted = db.execute('SELECT source_id FROM memory_source_redactions WHERE record_id=%s',
                                  (added.json()['record_id'],)).fetchall()
            self.assertEqual({row[0] for row in redacted}, {added.json()['source']['id'], winner['source']['id']})
        scene_response = client.post('/v1/sessions', headers={'Authorization': 'Bearer records-a', 'Idempotency-Key': 'story-open'},
            json={'client_session': 'story', 'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web',
                                                       'audience': 'private', 'scene': 'story'}})
        self.assertEqual(scene_response.status_code, 200, scene_response.text)
        story = scene_response.json()
        scene_fact = request | {'area': 'scene', 'write_ref': story['write_ref'], 'basis': {'refs': [page_sources[0]]}}
        scene_ack = command('records-a', story['session_id'], scene_fact, 'scene-fact')
        self.assertEqual(scene_ack.status_code, 200, scene_ack.text)
        scene_forget = {'op': 'forget', 'if_version': scene_ack.json()['stamp']['version'], 'area': 'scene',
                        'target': {'record_id': scene_ack.json()['record_id']}}
        scene_deleted = command('records-a', story['session_id'], scene_forget, 'scene-forget')
        self.assertEqual(scene_deleted.status_code, 200)
        self.assertEqual(recall('records-a', story['session_id'], page_sources[0]).json()['hits'], [])
        self.assertTrue(recall('records-a', first['session_id'], page_sources[0]).json()['hits'])
        self.assertEqual(len(records('records-a', story['session_id']).json()['items']), 1)
        self.assertEqual(len(records('records-a', first['session_id']).json()['items']), 2)
        off = command('records-a', first['session_id'], {'op': 'set_policy', 'policy_ref': 'off',
                      'if_version': scene_deleted.json()['stamp']['version']}, 'off')
        self.assertEqual(off.status_code, 200, off.text)
        paused_deny = {'op': 'set_mention', 'area': 'relation', 'record_id': page_records[1],
                       'if_version': off.json()['stamp']['version'], 'initiative': 'deny'}
        paused = command('records-a', first['session_id'], paused_deny, 'paused-deny')
        self.assertEqual(paused.status_code, 200, paused.text)
        blocked = command('records-a', first['session_id'], paused_deny | {
            'if_version': paused.json()['stamp']['version'], 'initiative': 'allow'}, 'paused-allow')
        self.assertEqual(blocked.json()['code'], 'memory_disabled')
        self.assertEqual(len(records('records-a', first['session_id']).json()['items']), 2)
