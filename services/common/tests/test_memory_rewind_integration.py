from datetime import datetime, timezone
import hashlib
import os
from unittest.mock import patch
import unittest

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class MemoryRewindTest(unittest.TestCase):
    def test_late_delivery_invalidates_checkpoint_and_enters_new_summary(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        token = 'compact-late-delivery'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id':token,'config_revision':1,'config':{'memory_mode':'standard'},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                'principal':'backend','permissions':['session.open','session.read','event.write','session.compact',
                'owner.manage'],'tenants':['studio']}})
            register_contact(db, {'app_id':token,'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'pair','channel':'web','audience':'private',
                'speakers':[{'role':'persona','id':'p'},{'role':'agent','id':'app'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        headers={'Authorization':'Bearer '+token}
        def post(path, body, key):
            return client.post('/v1/'+path,json=body,headers=headers | {'Idempotency-Key':key})
        opened=post('sessions',{'client_session':'chat','select':{'user':'u','persona':'p','channel':'web',
                    'audience':'private'}},'open').json()
        sid=opened['session_id']
        base={'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],'branch_rev':1}
        now=datetime.now(timezone.utc).isoformat()
        def append(name,data,speaker,role):
            return post('sessions/'+sid+'/events',base | {'event':{'meta':{'event_id':name,'turn_id':'t1',
                'source_id':name,'source_rev':1,'speaker':speaker,'role':role,'origin':'conversation',
                'at':now,'modality':'text'},'data':data}},name)
        generated=append('answer',{'kind':'message','stage':'generated','text':'hello SECRET'},'p','persona')
        self.assertEqual(generated.status_code,200,generated.text)
        ended=append('end',{'kind':'turn_end'},'app','agent')
        self.assertEqual(ended.status_code,200,ended.text)
        compact={'mode':'stored','if_version':ended.json()['stamp']['version'],
                 'max_through_seq':ended.json()['seq'],'keep_recent_turns':0,
                 'budget':{'tokens':8192,'encoding':'o200k_base'}}
        with patch('services.memory.compact.summarize',return_value=[]) as first_model:
            first=post('sessions/'+sid+'/compact',compact,'first')
        self.assertEqual(first.status_code,200,first.text)
        self.assertNotIn('hello',str(first_model.call_args))
        def confirm_during_compact(*_args, **_kwargs):
            nonlocal delivery
            delivery=append('late',{'kind':'delivery','target':generated.json()['source'],
                                    'confirmed':'shown','prefix_chars':5},'app','agent')
            return []
        delivery = None
        with patch('services.memory.compact.summarize',side_effect=confirm_during_compact):
            raced=post('sessions/'+sid+'/compact',compact,'raced')
        self.assertEqual((raced.status_code,raced.json().get('code')),(409,'stale_context'))
        self.assertEqual(delivery.status_code,200,delivery.text)
        state=client.get('/v1/sessions/'+sid+'/state',headers=headers,
                         params={'checkpoint_id':first.json()['checkpoint_id']})
        self.assertEqual((state.status_code,state.json().get('code')),(409,'stale_context'))
        compact['if_version']=delivery.json()['stamp']['version']
        point={'text':'hello','sources':[generated.json()['source']]}
        with patch('services.memory.compact.summarize',return_value=[point]) as second_model:
            second=post('sessions/'+sid+'/compact',compact,'second')
        self.assertEqual(second.status_code,200,second.text)
        self.assertIn('hello',str(second_model.call_args))
        self.assertNotIn('SECRET',str(second_model.call_args))
        resumed=client.get('/v1/sessions/'+sid+'/state',headers=headers,
                           params={'checkpoint_id':second.json()['checkpoint_id']})
        self.assertEqual(resumed.status_code,200,resumed.text)
        self.assertEqual(resumed.json()['summary']['points'],[point])
        forgot=post('sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':delivery.json()['stamp']['version'],'target':{'source':delivery.json()['source']}},'forget')
        self.assertEqual(forgot.status_code,200,forgot.text)
        stale=client.get('/v1/sessions/'+sid+'/state',headers=headers,
                         params={'checkpoint_id':second.json()['checkpoint_id']})
        self.assertEqual((stale.status_code,stale.json().get('code')),(409,'stale_context'))

    def test_revoked_tool_result_does_not_reopen_completed_call(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        token = 'tool-result-forget'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'session.read', 'event.write',
                    'session.compact', 'memory.write_explicit', 'owner.manage'], 'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                'persona': 'p', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'persona', 'id': 'p'}, {'role': 'tool', 'id': 'tool'},
                             {'role': 'agent', 'id': 'app'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + token}
        def post(path, body, key):
            return client.post('/v1/' + path, json=body, headers=headers | {'Idempotency-Key': key})
        opened = post('sessions', {'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p',
            'channel': 'web', 'audience': 'private'}}, 'open').json()
        sid = opened['session_id']
        base = {'write_ref': opened['write_ref'], 'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': 1}
        now = datetime.now(timezone.utc).isoformat()
        def append(source, data, speaker, role):
            return post('sessions/' + sid + '/events', base | {'event': {'meta': {'event_id': source,
                'turn_id': 't1', 'source_id': source, 'source_rev': 1, 'speaker': speaker, 'role': role,
                'origin': 'conversation', 'at': now, 'modality': 'text'}, 'data': data}}, source)
        call = append('call', {'kind': 'tool_call', 'call_id': 'c1', 'name': 'send', 'arguments': '{}'}, 'p', 'persona')
        self.assertEqual(call.status_code, 200, call.text)
        result = append('result', {'kind': 'tool_result', 'call_id': 'c1', 'result': 'private result',
                                   'status': 'completed'}, 'tool', 'tool')
        self.assertEqual(result.status_code, 200, result.text)
        end = append('end', {'kind': 'turn_end'}, 'app', 'agent')
        self.assertEqual(end.status_code, 200, end.text)
        request = {'mode': 'stored', 'if_version': end.json()['stamp']['version'], 'max_through_seq': 3,
                   'keep_recent_turns': 0, 'budget': {'tokens': 8192, 'encoding': 'o200k_base'}}
        with patch('services.memory.compact.summarize', return_value=[{'text': 'completed',
                                                                       'sources': [result.json()['source']]}]):
            checkpoint = post('sessions/' + sid + '/compact', request, 'compact')
        self.assertEqual(checkpoint.status_code, 200, checkpoint.text)
        forgotten = post('sessions/' + sid + '/commands', {'op': 'forget', 'area': 'relation',
            'if_version': end.json()['stamp']['version'], 'target': {'source': result.json()['source']}}, 'forget')
        self.assertEqual(forgotten.status_code, 200, forgotten.text)
        state_url = '/v1/sessions/' + sid + '/state'
        state = client.get(state_url, headers=headers)
        self.assertEqual(state.status_code, 200, state.text)
        self.assertEqual(state.json()['open_calls'], [])
        self.assertNotIn('private result', state.text)
        self.assertNotIn('tool_call', state.text)
        old = client.get(state_url, headers=headers, params={'checkpoint_id': checkpoint.json()['checkpoint_id']})
        self.assertEqual((old.status_code, old.json()['code']), (409, 'stale_context'))
        replay = append('result-again', {'kind': 'tool_result', 'call_id': 'c1', 'result': 'again',
                                          'status': 'completed'}, 'tool', 'tool')
        self.assertNotEqual(replay.status_code, 200)

    def test_checkpoint_invalidates_after_explicit_correction(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id':'compact-correction','config_revision':1,'config':{'memory_mode':'standard'},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(b'compact-correction').hexdigest(),
                'principal':'backend','permissions':['session.open','session.read','event.write','session.compact',
                                                      'memory.write_explicit','owner.manage','memory.context'],
                                                      'tenants':['studio']}})
            register_contact(db, {'app_id':'compact-correction','tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'pair','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'},{'role':'agent','id':'app'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        headers={'Authorization':'Bearer compact-correction'}
        def post(path, body, key):
            return client.post('/v1/'+path,json=body,headers=headers | {'Idempotency-Key':key})
        opened=post('sessions',{'client_session':'chat','select':{'user':'u','persona':'p','channel':'web',
                      'audience':'private'}},'open').json()
        sid=opened['session_id']
        base={'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],'branch_rev':1}
        now=datetime.now(timezone.utc).isoformat()
        def append(id, data, speaker, role):
            return post('sessions/'+sid+'/events',base | {'event':{'meta':{'event_id':id,'turn_id':'t1',
                'source_id':id,'source_rev':1,'speaker':speaker,'role':role,'origin':'conversation','at':now,
                'modality':'text'},'data':data}},id)
        old=append('old',{'kind':'message','stage':'final_input','text':'Я играю на гитаре'},'u','user').json()
        end=append('end',{'kind':'turn_end'},'app','agent').json()
        saved=post('sessions/'+sid+'/commands',{'op':'remember','area':'relation','write_ref':base['write_ref'],
            'fact':{'field':'instrument','kind':'stated_fact','value':'гитара'},'basis':{'refs':[old['source']]}},'save')
        self.assertEqual(saved.status_code,200,saved.text)
        from services.memory.engine_queue import register_outbox, source_state
        with psycopg.connect(dsn) as db:
            self.assertGreaterEqual(register_outbox(db),2)
            self.assertEqual(register_outbox(db),0)
            job=db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',(old['source']['id'],)).fetchone()[0]
            self.assertEqual(source_state(db,job)[:2],('eligible','Я играю на гитаре'))
        compact={'mode':'stored','if_version':saved.json()['stamp']['version'],'max_through_seq':end['seq'],
                 'keep_recent_turns':0,'budget':{'tokens':8192,'encoding':'o200k_base'}}
        from services.memory.commit_clock import CommitTimeUnavailable
        with patch('services.memory.compact.summarize',return_value=[{'text':'Играет на гитаре','sources':[old['source']]}]), \
             patch('services.memory.commit_clock.persist_checkpoint_commit_time',
                   side_effect=CommitTimeUnavailable('simulated lost acknowledgement')):
            failed=post('sessions/'+sid+'/compact',compact,'compact-failed')
        self.assertEqual(failed.status_code,503,failed.text)
        with patch('services.memory.compact.summarize',return_value=[{'text':'Играет на гитаре','sources':[old['source']]}]):
            cp=post('sessions/'+sid+'/compact',compact,'compact')
        self.assertEqual(cp.status_code,200,cp.text)
        request={'purpose':'direct_answer','checkpoint_id':cp.json()['checkpoint_id'],'turn_id':'turn-ctx',
                 'budget':{'tokens':1024,'encoding':'o200k_base'}}
        with psycopg.connect(dsn) as db:
            from services.memory.commit_clock import capture_pending
            checkpoint_transaction=db.execute('SELECT commit_transaction::text FROM memory_checkpoints '
                'WHERE checkpoint_id=%s',(cp.json()['checkpoint_id'],)).fetchone()[0]
            self.assertIsNotNone(checkpoint_transaction)
            self.assertIsNotNone(db.execute('SELECT committed_at FROM memory_commit_ledger WHERE transaction_id=%s::xid8',
                                            (checkpoint_transaction,)).fetchone()[0])
            self.assertEqual(capture_pending(db,transaction_id=checkpoint_transaction),0)
            before_checkpoint=db.execute("SELECT created_at - interval '1 microsecond' FROM memory_checkpoints WHERE checkpoint_id=%s",
                                         (cp.json()['checkpoint_id'],)).fetchone()[0]
            known=db.execute('SELECT clock_timestamp()').fetchone()[0]
        historical=request | {'view':{'mode':'known','known_at':known.isoformat()}}
        prior=request | {'view':{'mode':'known','known_at':before_checkpoint.isoformat()}}
        before=client.post('/v1/sessions/'+sid+'/context',json=prior,headers=headers)
        self.assertEqual((before.status_code,before.json()['code']),(409,'stale_context'))
        historic=client.post('/v1/sessions/'+sid+'/context',json=historical,headers=headers)
        self.assertEqual(historic.status_code,200,historic.text)
        self.assertIn('Играет на гитаре',historic.json()['rendered'])
        self.assertLessEqual(historic.json()['expires_at'],cp.json()['checkpoint_expires_at'])
        with psycopg.connect(dsn) as db:
            created=db.execute('UPDATE memory_checkpoints SET created_at=NULL WHERE checkpoint_id=%s RETURNING %s::timestamptz',
                               (cp.json()['checkpoint_id'],known)).fetchone()[0]
        legacy=client.post('/v1/sessions/'+sid+'/context',json=historical,headers=headers)
        self.assertEqual((legacy.status_code,legacy.json()['code']),(409,'stale_context'))
        with psycopg.connect(dsn) as db:
            db.execute('UPDATE memory_checkpoints SET created_at=%s WHERE checkpoint_id=%s',
                       (created,cp.json()['checkpoint_id']))
        unknown=client.post('/v1/sessions/'+sid+'/context',json=historical | {'checkpoint_id':'unknown'},headers=headers)
        self.assertEqual((unknown.status_code,unknown.json()['code']),(409,'stale_context'))
        for view in ({'mode':'at','valid_at':now},
                     {'mode':'between','from':'2020-01-01T00:00:00Z','before':'2021-01-01T00:00:00Z'}):
            packet=client.post('/v1/sessions/'+sid+'/context',json=request | {'view':view},headers=headers)
            self.assertEqual(packet.status_code,200,packet.text)
            self.assertIn('Играет на гитаре',packet.json()['rendered'])
            self.assertIn('даты слов',packet.json()['instructions'])
            early=client.post('/v1/sessions/'+sid+'/context',json=request | {'view':view |
                              {'known_at':before_checkpoint.isoformat()}},headers=headers)
            self.assertEqual((early.status_code,early.json()['code']),(409,'stale_context'))
        context=client.post('/v1/sessions/'+sid+'/context',json=request,headers=headers)
        self.assertEqual(context.status_code,200,context.text)
        self.assertEqual([block['kind'] for block in context.json()['blocks']],['summary'])
        self.assertIn('Играет на гитаре',context.json()['rendered'])
        self.assertLessEqual(context.json()['expires_at'],cp.json()['checkpoint_expires_at'])
        replay=client.post('/v1/sessions/'+sid+'/context',headers=headers,
                           json=(request | {'anchor_packet_id':context.json()['packet_id']}))
        self.assertEqual(replay.status_code,200,replay.text)
        changed=request.copy()
        changed.pop('checkpoint_id')
        changed['anchor_packet_id']=context.json()['packet_id']
        self.assertEqual(client.post('/v1/sessions/'+sid+'/context',json=changed,headers=headers).status_code,409)
        correction={'op':'revise','area':'relation','record_id':saved.json()['record_id'],
          'if_version':saved.json()['stamp']['version'],'write_ref':base['write_ref'],
          'fact':{'field':'instrument','kind':'stated_fact','value':'пианино'},
          'basis':{'inline':{'id':'correction','rev':1,'speaker':'u','origin':'form','at':now,
                             'modality':'text','text':'Теперь я играю на пианино'}}}
        from services.memory.engine_worker import run_once
        class Engine:
            def __init__(self):
                self.revised=None
                self.deleted=[]
                self.fail_delete=True
            def submit(self,bank,document,operation,text):
                self.asserted_text=text
                self.revised=post('sessions/'+sid+'/commands',correction,'revise')
            def operation(self,bank,operation):
                return 'completed'
            def retire_document(self,bank,document,operation):
                return True
            def delete(self,bank,document):
                if self.fail_delete:
                    self.fail_delete=False
                    raise OSError('transient cleanup failure')
                self.deleted.append((bank,document))
        engine=Engine()
        with psycopg.connect(dsn,autocommit=True) as db:
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(job,))
            self.assertTrue(run_once(db,engine))
            revised=engine.revised
            self.assertEqual(engine.asserted_text,'Я играю на гитаре')
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(job,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0], 'cleanup')
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(job,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0], 'retiring')
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(job,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0], 'cleaned')
            self.assertEqual(len(engine.deleted),1)
        self.assertEqual(revised.status_code,200,revised.text)
        with psycopg.connect(dsn) as db:
            self.assertEqual(source_state(db,job)[0],'retired')
            self.assertEqual(register_outbox(db),0)
        state=client.get('/v1/sessions/'+sid+'/state',headers=headers,params={'checkpoint_id':cp.json()['checkpoint_id']})
        self.assertEqual(state.status_code,409,state.text)
        self.assertEqual(state.json()['code'],'stale_context')
        self.assertEqual(client.post('/v1/sessions/'+sid+'/context',json=request,headers=headers).status_code,409)
        self.assertEqual(client.post('/v1/sessions/'+sid+'/context',json=historical,headers=headers).status_code,409)
        for view in ({'mode':'at','valid_at':now},
                     {'mode':'between','from':'2020-01-01T00:00:00Z','before':'2021-01-01T00:00:00Z'}):
            response=client.post('/v1/sessions/'+sid+'/context',json=request | {'view':view},headers=headers)
            self.assertEqual((response.status_code,response.json()['code']),(409,'stale_context'))
        self.assertNotIn('гитаре',client.get('/v1/sessions/'+sid+'/state',headers=headers).text)
        class ForgetEngine(Engine):
            def submit(self,bank,document,operation,text):
                self.asserted_text=text
                self.revised=post('sessions/'+sid+'/commands',{'op':'forget','area':'relation',
                    'if_version':revised.json()['stamp']['version'],
                    'target':{'record_id':saved.json()['record_id']}},'forget-during-retain')
        engine=ForgetEngine()
        with psycopg.connect(dsn,autocommit=True) as db:
            fresh_job=db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',
                                 (revised.json()['source']['id'],)).fetchone()[0]
            db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(fresh_job,))
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(fresh_job,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(engine.revised.status_code,200,engine.revised.text)
            self.assertEqual(engine.asserted_text,'Теперь я играю на пианино')
            db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(fresh_job,))
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(fresh_job,)).fetchone()[0], 'cleanup')
            engine.fail_delete=False
            self.assertTrue(run_once(db,engine))
            self.assertEqual(db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(fresh_job,)).fetchone()[0], 'cleaned')
        self.assertNotIn('пианино',client.get('/v1/sessions/'+sid+'/state',headers=headers).text)

    def test_tool_boundary_revocation_and_monotone_sequences(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': 'rewind-app', 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(b'rewind').hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'session.read', 'event.write',
                    'owner.manage', 'owner.read', 'memory.search', 'memory.write_explicit', 'session.compact'], 'tenants': ['studio']}})
            register_contact(db, {'app_id': 'rewind-app', 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}, {'role': 'persona', 'id': 'mira'},
                             {'role': 'agent', 'id': 'app'}, {'role': 'tool', 'id': 'search'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            app = create_app()
        client = TestClient(app)
        headers = {'Authorization': 'Bearer rewind'}
        def post(path, body, key):
            return client.post('/v1/' + path, json=body, headers=headers | {'Idempotency-Key': key})
        open_body = {'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}
        opened = post('sessions', open_body, 'open').json()
        sid = opened['session_id']
        base = {'write_ref': opened['write_ref'], 'policy_epoch': opened['stamp']['policy_epoch'], 'branch_rev': 1}
        at = datetime.now(timezone.utc).isoformat()
        def append(source, data, speaker, role, turn='t1', grant=None):
            payload = (grant or base) | {'event': {'meta': {'event_id': source, 'turn_id': turn, 'source_id': source,
                'source_rev': 1, 'speaker': speaker, 'role': role, 'origin': 'conversation', 'at': at,
                'modality': 'text'}, 'data': data}}
            return post('sessions/' + sid + '/events', payload, source)
        first = append('r1', {'kind': 'message', 'stage': 'final_input', 'text': 'Добрый день'}, 'u7', 'user').json()
        call = append('call', {'kind': 'tool_call', 'call_id': 'c1', 'name': 'lookup', 'arguments': '{}'}, 'mira', 'persona').json()
        state_url = '/v1/sessions/' + sid + '/state'
        working = client.get(state_url, headers=headers)
        self.assertEqual(working.status_code, 200, working.text)
        self.assertEqual([r['seq'] for r in working.json()['tail']], [1, 2])
        self.assertEqual(working.json()['open_calls'][0]['source'], call['source'])
        too_small = client.get(state_url, headers=headers, params={'budget_tokens': 1})
        self.assertEqual(too_small.status_code, 422, too_small.text)
        self.assertEqual(too_small.json()['min_tokens'], working.json()['used_tokens'])
        self.assertEqual(client.get(state_url, headers=headers, params={'checkpoint_id': 'old'}).json()['code'], 'stale_context')
        result = append('result', {'kind': 'tool_result', 'call_id': 'c1', 'result': 'done', 'status': 'completed'}, 'search', 'tool').json()
        self.assertEqual(client.get(state_url, headers=headers).json()['open_calls'], [])
        end = append('end', {'kind': 'turn_end'}, 'app', 'agent').json()
        second = append('r2', {'kind': 'message', 'stage': 'final_input', 'text': 'Второй разговор'}, 'u7', 'user', 't2').json()
        self.assertEqual([first['seq'], call['seq'], result['seq'], end['seq'], second['seq']], [1, 2, 3, 4, 5])
        compact_request = {'mode': 'stored', 'if_version': second['stamp']['version'], 'max_through_seq': 4,
            'keep_recent_turns': 0, 'budget': {'tokens': 8192, 'encoding': 'o200k_base'}}
        point = {'text': 'Пользователь поздоровался.', 'sources': [first['source']]}
        with patch('services.memory.compact.summarize', return_value=[point]):
            compacted = client.post('/v1/sessions/' + sid + '/compact', json=compact_request, headers=headers)
        self.assertEqual(compacted.status_code, 200, compacted.text)
        checkpoint = compacted.json()['checkpoint_id']
        self.assertEqual(compacted.json()['summary']['through_seq'], 4)
        self.assertEqual([row['seq'] for row in compacted.json()['tail']], [5])
        resumed = client.get(state_url, headers=headers, params={'checkpoint_id': checkpoint})
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()['summary'], compacted.json()['summary'])
        with patch('services.memory.compact.summarize', return_value=[point]):
            repeated = client.post('/v1/sessions/' + sid + '/compact', json=compact_request, headers=headers)
        self.assertEqual(repeated.status_code, 200, repeated.text)
        self.assertEqual(repeated.json()['stamp'], compacted.json()['stamp'])
        self.assertEqual(repeated.json()['summary'], compacted.json()['summary'])
        self.assertNotEqual(repeated.json()['checkpoint_id'], checkpoint)
        self.assertEqual(client.get(state_url, headers=headers,
            params={'checkpoint_id': repeated.json()['checkpoint_id']}).json()['summary'], compacted.json()['summary'])
        record = post('sessions/' + sid + '/commands', {'op': 'remember', 'area': 'relation',
            'write_ref': base['write_ref'], 'fact': {'field': 'topic', 'value': 'второй', 'kind': 'stated_fact'},
            'basis': {'refs': [second['source']]}}, 'remember').json()
        from services.memory.engine_queue import register_outbox
        from services.memory.vector_store import publish_vector
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            jobs=[db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',(ref['id'],)).fetchone()[0]
                  for ref in (first['source'],second['source'])]
            for job in jobs:
                self.assertTrue(publish_vector(db,job,'rewind-model',[1.,0.],base['policy_epoch']))
        command = {'op': 'rewind', 'if_version': record['stamp']['version'], 'keep_through_seq': 2}
        self.assertEqual(post('sessions/' + sid + '/commands', command, 'boundary').json()['code'], 'open_turn')
        rewind_body = command | {'keep_through_seq': 4}
        rewound = post('sessions/' + sid + '/commands', rewind_body, 'rewind')
        self.assertEqual(rewound.status_code, 200, rewound.text)
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(db.execute('SELECT job_id FROM memory_source_embeddings WHERE job_id=ANY(%s)',
                                        (jobs,)).fetchall(),[(jobs[0],)])
            self.assertFalse(publish_vector(db,jobs[1],'rewind-model',[1.,0.],base['policy_epoch']))
        self.assertEqual(client.get(state_url, headers=headers, params={'checkpoint_id': checkpoint}).json()['code'], 'stale_context')
        self.assertEqual(client.get(state_url, headers=headers,
            params={'checkpoint_id': repeated.json()['checkpoint_id']}).json()['code'], 'stale_context')
        self.assertEqual(rewound.json()['stamp']['branch_rev'], 2)
        self.assertEqual(post('sessions/' + sid + '/commands', rewind_body, 'rewind').json(), rewound.json())
        recalled = client.post('/v1/sessions/' + sid + '/recall', headers=headers,
            json={'lookup': {'by_refs': [first['source'], second['source']]}, 'purpose': 'direct_answer'})
        self.assertEqual([item['text'] for item in recalled.json()['hits']], ['Добрый день'])
        self.assertEqual(client.get('/v1/sessions/' + sid + '/records', headers=headers).json()['items'], [])
        self.assertEqual(append('stale', {'kind': 'message', 'stage': 'final_input', 'text': 'old'}, 'u7', 'user', 't3').json()['code'], 'stale_context')
        current = post('sessions', open_body, 'open').json()
        self.assertEqual(current['last_seq'], 5)
        self.assertEqual(current['stamp']['branch_rev'], 2)
        self.assertNotEqual(current['write_ref'], base['write_ref'])
        new_base = {'write_ref': current['write_ref'], 'policy_epoch': current['stamp']['policy_epoch'], 'branch_rev': 2}
        fresh = append('fresh', {'kind': 'message', 'stage': 'final_input', 'text': 'Новый ход'}, 'u7', 'user', 't3', new_base)
        self.assertEqual(fresh.status_code, 200, fresh.text)
        self.assertEqual(fresh.json()['seq'], 6)
        compact_request['if_version'] = fresh.json()['stamp']['version']
        with patch('services.memory.compact.summarize', return_value=[point]):
            compacted = client.post('/v1/sessions/' + sid + '/compact', json=compact_request, headers=headers)
        self.assertEqual(compacted.status_code, 200, compacted.text)
        checkpoint = compacted.json()['checkpoint_id']
        forget_call = {'op': 'forget', 'area': 'relation', 'if_version': fresh.json()['stamp']['version'],
                       'target': {'source': call['source']}}
        forgotten = post('sessions/' + sid + '/commands', forget_call, 'forget-call')
        self.assertEqual(forgotten.status_code, 200, forgotten.text)
        # The uncited call was still part of model input, so its revocation invalidates the summary.
        self.assertEqual(client.get(state_url, headers=headers, params={'checkpoint_id': checkpoint}).json()['code'], 'stale_context')
        remaining = client.get(state_url, headers=headers).json()
        self.assertEqual([r['seq'] for r in remaining['tail']], [1, 4, 6])
        self.assertEqual(remaining['open_calls'], [])
        with psycopg.connect(dsn) as db:
            flags = db.execute("SELECT source_id,revoked_at IS NOT NULL FROM memory_event_sources WHERE app_id='rewind-app' AND source_id IN ('call','result') ORDER BY source_id").fetchall()
            self.assertEqual(flags, [('call', True), ('result', True)])
        def concurrent_forget(_identity, _prefix):
            deletion = post('sessions/' + sid + '/commands', {'op': 'forget', 'area': 'relation',
                'if_version': forgotten.json()['stamp']['version'], 'target': {'source': first['source']}}, 'race-forget')
            self.assertEqual(deletion.status_code, 200, deletion.text)
            return [point]
        compact_request['if_version'] = forgotten.json()['stamp']['version']
        with patch('services.memory.compact.summarize', side_effect=concurrent_forget):
            racing = client.post('/v1/sessions/' + sid + '/compact', json=compact_request, headers=headers)
        self.assertEqual(racing.status_code, 409, racing.text)
        self.assertEqual(racing.json()['code'], 'stale_context')
        self.assertNotIn('Добрый день', client.get(state_url, headers=headers).text)
        latest = client.get(state_url, headers=headers).json()['stamp']['version']
        reset = post('sessions/' + sid + '/commands', {'op': 'rewind', 'if_version': latest,
                     'keep_through_seq': 0}, 'reset')
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual(reset.json()['stamp']['branch_rev'], 3)
        self.assertEqual(post('sessions/' + sid + '/commands', rewind_body, 'rewind').json()['code'], 'stale_context')
        self.assertEqual(post('sessions', open_body, 'open').json()['last_seq'], 6)
