from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
from unittest.mock import patch
import unittest

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register, revoke
from services.memory.events import append_event
from services.memory.scope import ContactNotAuthorized
from services.memory.register_contact import register_contact

PORT = os.environ.get('TEST_PG_PORT')


@unittest.skipUnless(PORT, 'requires disposable PostgreSQL')
class MemoryEventsTest(unittest.TestCase):
    def test_personal_vector_recall_stays_in_the_contact_and_rechecks_revocation(self):
        import psycopg
        from services.common.tests.test_memory_revocations_integration import DSN
        from services.memory.engine_queue import register_outbox
        from services.memory.vector_store import publish_vector
        from uuid import uuid4

        token = 'personal-vector-' + uuid4().hex
        with psycopg.connect(DSN) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1, 'tenants': ['studio'],
                'config': {'memory_mode': 'standard', 'embeddings': {'enabled': True, 'model_revision': 'v1', 'dimensions': 3}},
                'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(), 'principal': 'backend',
                    'permissions': ['session.open', 'event.write', 'memory.search', 'owner.manage'], 'tenants': ['studio']}})
            for channel in ('web', 'mobile'):
                register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                    'persona': 'mira', 'relation': 'pair', 'channel': channel, 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': 'u7'}]})
        self.addCleanup(self.disable_embedding_fixture, token, DSN)
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': DSN,
                                    'MEMORY_EMBEDDINGS_URL': 'http://unused', 'MEMORY_EMBEDDINGS_KEY': 'test'}), \
             TestClient(create_app()) as client:
            headers = {'Authorization': 'Bearer ' + token}
            paths, refs = {}, {}
            for channel in ('web', 'mobile'):
                opened = client.post('/v1/sessions', headers=headers | {'Idempotency-Key': 'open-'+channel}, json={
                    'client_session': 'chat-'+channel, 'select': {'user': 'u7', 'persona': 'mira',
                    'channel': channel, 'audience': 'private'}})
                self.assertEqual(opened.status_code, 200, opened.text)
                session = opened.json()
                paths[channel] = '/v1/sessions/'+session['session_id']
                event = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                    'branch_rev': session['stamp']['branch_rev'], 'event': {'meta': {'event_id': channel,
                         'turn_id': 'turn', 'source_id': channel, 'source_rev': 1, 'speaker': 'u7', 'role': 'user',
                         'origin': 'conversation', 'at': datetime.now(timezone.utc).isoformat(), 'modality': 'text'},
                         'data': {'kind': 'message', 'stage': 'final_input', 'text': 'У меня назначено интервью.'}}}
                saved = client.post(paths[channel]+'/events', headers=headers | {'Idempotency-Key': channel}, json=event)
                self.assertEqual(saved.status_code, 200, saved.text)
                refs[channel] = saved.json()['source']['id']
                with psycopg.connect(DSN, autocommit=True) as db:
                    while register_outbox(db): pass
                    job = db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s', (refs[channel],)).fetchone()[0]
                    self.assertTrue(publish_vector(db, job, 'v1', [1., 0., 0.], session['stamp']['policy_epoch']))
            query = {'lookup': {'query': 'собеседование'}, 'purpose': 'direct_answer', 'view': {'mode': 'live'}}
            filters = {'area': 'relation', 'same_contact': True}
            path = paths['web']+'/recall'
            with patch('services.memory.embeddings.Embeddings.embed', return_value=[1., 0., 0.]) as embed:
                exact = client.post(path, headers=headers, json=query | {'filters': filters})
                self.assertEqual(exact.status_code, 200, exact.text)
                self.assertEqual(exact.json()['hits'], [])
                embed.assert_not_called()
                semantic = query | {'filters': filters | {'semantic_only': True}}
                matched = client.post(path, headers=headers, json=semantic)
                self.assertEqual(matched.status_code, 200, matched.text)
                self.assertTrue(matched.json()['coverage']['semantic_only'])
                self.assertEqual([hit['evidence']['ref']['id'] for hit in matched.json()['hits']], [refs['web']])
                hybrid = query | {'filters': filters | {'hybrid': True}}
                for invalid in (
                    hybrid | {'purpose': 'initiative'},
                    hybrid | {'filters': {'same_contact': True, 'hybrid': True}},
                    hybrid | {'view': {'mode': 'changes', 'since_version': 0}},
                ):
                    response = client.post(path, headers=headers, json=invalid)
                    self.assertEqual(response.status_code, 400, response.text)
                combined = client.post(path, headers=headers, json=hybrid)
                self.assertEqual(combined.status_code, 200, combined.text)
                self.assertTrue(combined.json()['coverage']['hybrid'])
                self.assertEqual([hit['evidence']['ref']['id'] for hit in combined.json()['hits']], [refs['web']])
                duplicate = hybrid | {'lookup': {'query': 'интервью'}}
                ranked = client.post(path, headers=headers, json=duplicate)
                self.assertEqual(ranked.status_code, 200, ranked.text)
                self.assertEqual([hit['evidence']['ref']['id'] for hit in ranked.json()['hits']], [refs['web']])
                def revoke_during_embedding(*args):
                    result = client.post(paths['web']+'/event-revocations',
                        headers=headers | {'Idempotency-Key': 'forget'}, json={'source_ids': ['web']})
                    self.assertEqual(result.status_code, 200, result.text)
                    return [1., 0., 0.]
                embed.side_effect = revoke_during_embedding
                forgotten = client.post(path, headers=headers, json=hybrid)
                self.assertEqual(forgotten.status_code, 200, forgotten.text)
                self.assertEqual(forgotten.json()['hits'], [])

    @staticmethod
    def disable_embedding_fixture(token, dsn):
        import psycopg
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE applications SET config=jsonb_set(config,'{embeddings,enabled}','false'::jsonb) WHERE app_id=%s", (token,))

    def test_anchored_semantic_query_uses_original_index_boundary(self):
        import psycopg
        from services.memory.engine_queue import register_outbox
        from services.memory.vector_store import publish_vector
        from uuid import uuid4
        dsn=f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        token='anchor-vector-'+uuid4().hex
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db,{'app_id':token,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','embeddings':{'enabled':True,'model_revision':'v1','dimensions':3}},
                'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'backend',
                    'permissions':['session.open','event.write','memory.search','memory.context','owner.manage'],
                    'tenants':['studio']}})
            register_contact(db,{'app_id':token,'tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'pair','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u7'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn,
                                   'MEMORY_EMBEDDINGS_URL':'http://unused','MEMORY_EMBEDDINGS_KEY':'test'}):
            client=TestClient(create_app())
            headers={'Authorization':'Bearer '+token}
            opened=client.post('/v1/sessions',headers=headers | {'Idempotency-Key':'open'},json={
                'client_session':'chat','select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}}).json()
            path='/v1/sessions/'+opened['session_id']
            refs=[]
            for name in ('first','later'):
                event={'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],
                    'branch_rev':opened['stamp']['branch_rev'],'event':{'meta':{'event_id':name,'turn_id':'turn-'+name,
                    'source_id':name,'source_rev':1,'speaker':'u7','role':'user','origin':'conversation',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                    'data':{'kind':'message','stage':'final_input','text':'artwork '+name}}}
                response=client.post(path+'/events',headers=headers | {'Idempotency-Key':name},json=event)
                self.assertEqual(response.status_code,200,response.text)
                refs.append(response.json()['source'])
            with psycopg.connect(dsn,autocommit=True) as db:
                while register_outbox(db): pass
                jobs=[db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',(ref['id'],)).fetchone()[0] for ref in refs]
                self.assertTrue(publish_vector(db,jobs[0],'v1',[1.,0.,0.],opened['stamp']['policy_epoch']))
            with patch('services.memory.embeddings.Embeddings.embed',return_value=[1.,0.,0.]) as embed:
                context={'purpose':'direct_answer','turn_id':'query-turn','budget':{'tokens':1024,'encoding':'o200k_base'}}
                anchor=client.post(path+'/context',headers=headers,json=context)
                self.assertEqual(anchor.status_code,200,anchor.text)
                with psycopg.connect(dsn,autocommit=True) as db:
                    self.assertTrue(publish_vector(db,jobs[1],'v1',[1.,0.,0.],opened['stamp']['policy_epoch']))
                    # A timestamp assigned before a delayed commit is not proof
                    # that this vector was visible at the anchor boundary.
                    db.execute("UPDATE memory_source_embeddings SET created_at=%s::timestamptz-interval '1 second' WHERE job_id=%s",
                               (anchor.json()['clock']['as_of'],jobs[1]))
                query={'lookup':{'query':'watercolour'},'purpose':'direct_answer','turn_id':'query-turn',
                       'anchor_packet_id':anchor.json()['packet_id']}
                result=client.post(path+'/recall',headers=headers,json=query)
                self.assertEqual(result.status_code,200,result.text)
                self.assertEqual([hit['evidence']['ref']['id'] for hit in result.json()['hits']],[refs[0]['id']])
                self.assertEqual(embed.call_count,1)
                anchored_context=client.post(path+'/context',headers=headers,json=context | {
                    'query':'watercolour','anchor_packet_id':anchor.json()['packet_id']})
                self.assertEqual(anchored_context.status_code,200,anchored_context.text)
                self.assertTrue(any(e['ref']['id']==refs[0]['id'] for block in anchored_context.json()['blocks']
                                    for e in block['evidence']))
                self.assertEqual(embed.call_count,2)
                fresh=client.post(path+'/recall',headers=headers,json={k:v for k,v in query.items() if k!='anchor_packet_id'})
                self.assertEqual(fresh.status_code,200,fresh.text)
                self.assertEqual({hit['evidence']['ref']['id'] for hit in fresh.json()['hits']},{ref['id'] for ref in refs})
                def revoke_during_embedding(*args):
                    revised=client.post(path+'/commands',headers=headers | {'Idempotency-Key':'forget'},json={
                        'op':'forget','area':'relation','if_version':anchor.json()['stamp']['version'],
                        'target':{'source':refs[0]}})
                    self.assertEqual(revised.status_code,200,revised.text)
                    return [1.,0.,0.]
                embed.side_effect=revoke_during_embedding
                raced=client.post(path+'/recall',headers=headers,json=query | {'lookup':{'query':'new topic'}})
                self.assertEqual(raced.status_code,409,raced.text)
                embed.side_effect=None
                stale=client.post(path+'/recall',headers=headers,json=query)
                self.assertEqual(stale.status_code,409,stale.text)
                self.assertEqual(embed.call_count,4)
        with psycopg.connect(dsn) as db:
            # The integration suite shares a database and later runs a global
            # embedding worker; don't leave this fixture eligible for it.
            db.execute("UPDATE applications SET config=jsonb_set(config,'{embeddings,enabled}','false'::jsonb) WHERE app_id=%s",(token,))
    def test_time_filter_finds_source_after_many_filtered_candidates(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        token = 'event-many-candidates'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'event.write', 'memory.search'],
                'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + token, 'Idempotency-Key': 'open'}
        opened = client.post('/v1/sessions', headers=headers, json={'client_session':'chat',
            'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}})
        self.assertEqual(opened.status_code,200,opened.text)
        session = opened.json()
        now = datetime.now(timezone.utc)
        body = {'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
            'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'latest','turn_id':'t1',
            'source_id':'latest','source_rev':1,'speaker':'u7','role':'user','origin':'conversation',
            'at':now.isoformat(),'modality':'text'},'data':{'kind':'message','stage':'final_input','text':'violet'}}}
        path = '/v1/sessions/' + session['session_id']
        saved = client.post(path + '/events', json=body, headers=headers | {'Idempotency-Key':'event'})
        self.assertEqual(saved.status_code,200,saved.text)
        with psycopg.connect(dsn) as db:
            db.execute('''INSERT INTO memory_event_sources
              (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,service_id,
               session_id,seq,turn_id,current_rev,source_kind)
              SELECT s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,
                'bulk_'||n,'aaa_'||lpad(n::text,4,'0'),s.session_id,1000+n,'bulk',1,'event'
              FROM memory_event_sources s CROSS JOIN generate_series(1,501) n WHERE s.service_id=%s''',
              (saved.json()['source']['id'],))
            db.execute('''INSERT INTO memory_event_revisions
              (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,source_rev,event_id,event,event_hash)
              SELECT s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,
                s.source_id,1,'bulk_event_'||s.seq,
                jsonb_set(r.event,'{meta,at}',to_jsonb(%s::text)),r.event_hash
              FROM memory_event_sources s JOIN memory_event_revisions r ON r.event_id='latest' AND r.app_id=s.app_id
              WHERE s.app_id=%s AND s.source_id LIKE 'bulk_%%' ''',
              ((now - timedelta(days=1)).isoformat(), token))
        search = {'lookup':{'query':'violet'},'purpose':'direct_answer',
                  'filters':{'event_from':(now - timedelta(hours=1)).isoformat()}}
        for view in ({'mode':'live'}, {'mode':'known','known_at':datetime.now(timezone.utc).isoformat()}):
            found = client.post(path + '/recall', headers=headers, json=search | {'view':view})
            self.assertEqual(found.status_code,200,found.text)
            self.assertEqual([hit['evidence']['ref']['id'] for hit in found.json()['hits']],
                             [saved.json()['source']['id']])

    def test_upgrade_quarantines_mismatched_delivery_without_hiding_other_app(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for token in ('delivery-upgrade-a', 'delivery-upgrade-b'):
                register(db, {'app_id':token,'config_revision':1,'config':{'memory_mode':'standard'},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','session.read','event.write','memory.search'],
                    'tenants':['studio']}})
                register_contact(db, {'app_id':token,'tenant':'studio','principal':'backend','user':'u7',
                    'persona':'mira','relation':'pair','channel':'web','audience':'private',
                    'speakers':[{'role':'persona','id':'mira'},{'role':'agent','id':'app'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        references = {}
        for token in ('delivery-upgrade-a', 'delivery-upgrade-b'):
            headers = {'Authorization':'Bearer '+token}
            def post(path,body,key):
                return client.post('/v1/'+path,json=body,headers=headers | {'Idempotency-Key':key})
            opened=post('sessions',{'client_session':'chat','select':{'user':'u7','persona':'mira',
                'channel':'web','audience':'private'}},'open').json()
            sid=opened['session_id']; now=datetime.now(timezone.utc).isoformat()
            base={'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],'branch_rev':1}
            def append(name,data,speaker,role):
                return post('sessions/'+sid+'/events',base | {'event':{'meta':{'event_id':name,'turn_id':'t1',
                    'source_id':name,'source_rev':1,'speaker':speaker,'role':role,'origin':'conversation',
                    'at':now,'modality':'text'},'data':data}},name)
            message=append('message',{'kind':'message','stage':'generated','text':'visible'},'mira','persona')
            self.assertEqual(message.status_code,200,message.text)
            delivery=append('delivery',{'kind':'delivery','target':message.json()['source'],
                'confirmed':'shown','prefix_chars':7},'app','agent')
            self.assertEqual(delivery.status_code,200,delivery.text)
            references[token]=(sid,message.json()['source'],delivery.json()['source'])
        bad_id=references['delivery-upgrade-a'][2]['id']
        with psycopg.connect(dsn) as db:
            # Reproduce the older server's accepted cross-turn event.
            db.execute("UPDATE memory_event_sources SET turn_id='other' WHERE service_id=%s",(bad_id,))
            db.execute("UPDATE memory_event_revisions SET event=jsonb_set(event,'{meta,turn_id}', '\"other\"') WHERE app_id=%s AND source_id='delivery'",('delivery-upgrade-a',))
            before=dict(db.execute("SELECT app_id,version FROM memory_subject_versions WHERE app_id LIKE 'delivery-upgrade-%'").fetchall())
            sql=(Path(__file__).resolve().parents[2]/'memory'/'migrations'/'0028_invalid_delivery_turn.sql').read_text()
            db.execute(sql)
            after=dict(db.execute("SELECT app_id,version FROM memory_subject_versions WHERE app_id LIKE 'delivery-upgrade-%'").fetchall())
            self.assertEqual(after['delivery-upgrade-a'],before['delivery-upgrade-a']+1)
            self.assertEqual(after['delivery-upgrade-b'],before['delivery-upgrade-b'])
            self.assertTrue(db.execute('SELECT revoked_at IS NOT NULL FROM memory_event_sources WHERE service_id=%s',(bad_id,)).fetchone()[0])
            self.assertEqual(db.execute("SELECT count(*) FROM memory_outbox WHERE kind='source.revoked' AND payload->>'source_id'=%s",(bad_id,)).fetchone()[0],1)
        for token,expected in [('delivery-upgrade-a',[]),('delivery-upgrade-b',['visible'])]:
            sid,ref,_=references[token]
            response=client.post('/v1/sessions/'+sid+'/recall',headers={'Authorization':'Bearer '+token},
                json={'lookup':{'by_refs':[ref]},'purpose':'direct_answer'})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual([hit['text'] for hit in response.json()['hits']],expected)

    def test_changes_paginates_mixed_sources_and_records(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app_id in ('mixed-a', 'mixed-b'):
                register(db, {'app_id':app_id,'config_revision':1,'config':{'memory_mode':'standard'},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app_id.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','event.write','memory.write_explicit',
                    'memory.search','owner.manage'],'tenants':['studio']}})
                register_contact(db, {'app_id':app_id,'tenant':'studio','principal':'backend','user':'u7',
                    'persona':'mira','relation':'pair','channel':'web','audience':'private',
                    'speakers':[{'role':'user','id':'u7'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        def post(app_id,path,body,key=None):
            return client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+app_id} |
                ({'Idempotency-Key':key} if key else {}))
        sessions = {}
        for app_id in ('mixed-a','mixed-b'):
            response = post(app_id,'sessions',{'client_session':'chat','select':{'user':'u7','persona':'mira',
                'channel':'web','audience':'private'}},'open')
            self.assertEqual(response.status_code,200,response.text)
            sessions[app_id]=response.json()
        opened=sessions['mixed-a']; sid=opened['session_id']; now=datetime.now(timezone.utc).isoformat()
        event={'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],
            'branch_rev':opened['stamp']['branch_rev'],'event':{'meta':{'event_id':'mixed-event','turn_id':'t1',
            'source_id':'mixed-message','source_rev':1,'speaker':'u7','role':'user','origin':'conversation',
            'at':now,'modality':'text'},'data':{'kind':'message','stage':'final_input','text':'Обсудим акварель'}}}
        from services.memory.commit_clock import CommitTimeUnavailable
        with patch('services.memory.commit_clock.persist_source_commit_time',
                   side_effect=CommitTimeUnavailable('simulated lost acknowledgement')):
            self.assertEqual(post('mixed-a','sessions/'+sid+'/events',event,'message').status_code,503)
        message=post('mixed-a','sessions/'+sid+'/events',event,'message')
        self.assertEqual(message.status_code,200,message.text)
        self.assertEqual(post('mixed-a','sessions/'+sid+'/events',event,'message').json(),message.json())
        with psycopg.connect(dsn) as db:
            rows=db.execute('''SELECT l.committed_at FROM memory_event_sources s
              JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)
                =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
              JOIN memory_commit_ledger l ON l.transaction_id=r.commit_transaction
              WHERE s.service_id=%s AND r.source_rev=%s''',
              (message.json()['source']['id'],message.json()['source']['rev'])).fetchall()
            self.assertEqual(len(rows),1)
            self.assertIsNotNone(rows[0][0])
        fact={'op':'remember','area':'relation','write_ref':opened['write_ref'],
              'fact':{'field':'hobby','kind':'stated_fact','value':'акварель'},
              'basis':{'inline':{'id':'mixed-form','rev':1,'speaker':'u7','origin':'form',
                                 'at':now,'modality':'text','text':'Люблю акварель'}}}
        saved=post('mixed-a','sessions/'+sid+'/commands',fact,'fact')
        self.assertEqual(saved.status_code,200,saved.text)
        from services.memory.engine_queue import register_outbox
        from services.memory.vector_store import publish_vector, search_vectors
        identity_a=client.app.state.credential_registry.authenticate('Bearer mixed-a')
        identity_b=client.app.state.credential_registry.authenticate('Bearer mixed-b')
        with psycopg.connect(dsn,autocommit=True) as db:
            while register_outbox(db):
                pass
            job=db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',
                           (message.json()['source']['id'],)).fetchone()[0]
            self.assertTrue(publish_vector(db,job,'embedding-v1',[1.,0.,0.],opened['stamp']['policy_epoch']))
            self.assertEqual(search_vectors(db,identity_a,sid,'embedding-v1',[1.,0.,0.]),
                             [{'id':message.json()['source']['id'],'rev':1}])
            self.assertEqual(search_vectors(db,identity_a,sid,'embedding-v2',[1.,0.,0.]),[])
            self.assertEqual(search_vectors(db,identity_b,sessions['mixed-b']['session_id'],
                                            'embedding-v1',[1.,0.,0.]),[])
            with self.assertRaises(ValueError):
                publish_vector(db,job,'embedding-v1',[float('nan'),0.,0.],opened['stamp']['policy_epoch'])
        with psycopg.connect(dsn) as db:
            inline_job=db.execute('SELECT job_id FROM memory_engine_jobs WHERE source_id=%s',
                                  (saved.json()['source']['id'],)).fetchone()[0]
            self.assertTrue(publish_vector(db,inline_job,'initiative-v1',[1.,0.,0.],opened['stamp']['policy_epoch']))
            self.assertTrue(publish_vector(db,job,'initiative-v1',[.9,.1,0.],opened['stamp']['policy_epoch']))
            # The closest vector has a source that prohibits initiative.
            # A limit of one must still reach the second, authorized source.
            db.execute("UPDATE memory_records SET initiative='deny' WHERE record_id=%s",(saved.json()['record_id'],))
            self.assertEqual(search_vectors(db,identity_a,sid,'initiative-v1',[1.,0.,0.],1,'initiative'),
                             [{'id':message.json()['source']['id'],'rev':1}])
            db.rollback()
        body={'lookup':{'query':'акварель'},'purpose':'direct_answer','limit':1,
              'view':{'mode':'changes','since_version':0}}
        page1=post('mixed-a','sessions/'+sid+'/recall',body)
        self.assertEqual(page1.status_code,200,page1.text)
        self.assertEqual(page1.json()['hits'][0]['text'],'Обсудим акварель')
        cursor=page1.json()['next_cursor']; self.assertIsNotNone(cursor)
        next_body=body | {'view':body['view'] | {'cursor':cursor}}
        page2=post('mixed-a','sessions/'+sid+'/recall',next_body)
        self.assertEqual(page2.status_code,200,page2.text)
        self.assertEqual(page2.json()['hits'][0]['record_id'],saved.json()['record_id'])
        self.assertIsNone(page2.json()['next_cursor'])
        # Exercise the actual upgrade SQL against existing messages. A missing
        # outbox must abort atomically rather than silently invent an ordering.
        from pathlib import Path
        migration=(Path(__file__).resolve().parents[2]/'memory/migrations/0024_source_versions.sql').read_text()
        class RollBackProbe(Exception):
            pass
        with psycopg.connect(dsn) as db:
            with self.assertRaises(RollBackProbe):
                with db.transaction():
                    db.execute('DROP TABLE memory_source_versions')
                    db.execute(migration,prepare=False)
                    rebuilt=db.execute('SELECT version FROM memory_source_versions WHERE source_id=%s AND source_rev=1',
                                       (message.json()['source']['id'],)).fetchone()
                    self.assertEqual(rebuilt[0],message.json()['stamp']['version'])
                    raise RollBackProbe()
            with self.assertRaisesRegex(psycopg.errors.RaiseException,'restore the authoritative Memory outbox'):
                with db.transaction():
                    db.execute('DROP TABLE memory_source_versions')
                    db.execute("UPDATE memory_outbox SET payload=payload-'source_id' WHERE payload->>'source_id'=%s",
                               (message.json()['source']['id'],))
                    db.execute(migration,prepare=False)
            self.assertIsNotNone(db.execute('SELECT 1 FROM memory_source_versions WHERE source_id=%s',
                                           (message.json()['source']['id'],)).fetchone())
        foreign=post('mixed-b','sessions/'+sessions['mixed-b']['session_id']+'/recall',body)
        self.assertEqual(foreign.json()['hits'],[])
        forgotten=post('mixed-a','sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':saved.json()['stamp']['version'],'target':{'source':message.json()['source']}},'forget')
        self.assertEqual(forgotten.status_code,200,forgotten.text)
        with psycopg.connect(dsn,autocommit=True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memory_source_embeddings WHERE job_id=%s',(job,)).fetchone()[0],0)
            self.assertFalse(publish_vector(db,job,'embedding-v1',[1.,0.,0.],opened['stamp']['policy_epoch']))
            self.assertEqual(search_vectors(db,identity_a,sid,'embedding-v1',[1.,0.,0.]),[])
        self.assertEqual(post('mixed-a','sessions/'+sid+'/recall',next_body).json()['code'],'stale_context')
        fresh=post('mixed-a','sessions/'+sid+'/recall',body)
        self.assertEqual(fresh.json()['hits'][0]['record_id'],saved.json()['record_id'])

    def test_provenance_revisions_pause_and_tool_ordering(self):
        import psycopg
        dsn = f'postgresql://companion_memory:test-memory@127.0.0.1:{PORT}/companion_memory'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app in ('events-a', 'events-b'):
                register(db, {'app_id': app, 'config_revision': 1,
                    'config': {'memory_mode': 'standard', 'allowed_memory_policies': ['standard', 'read-previous', 'off']},
                    'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(),
                    'principal': 'backend', 'permissions': ['session.open', 'session.read', 'event.write', 'product.policy', 'owner.manage', 'memory.search', 'memory.context'],
                    'tenants': ['studio']}})
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                    'user': 'u7', 'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                    'speakers': [{'role': 'user', 'id': 'u7'}, {'role': 'persona', 'id': 'mira'},
                                 {'role': 'agent', 'id': 'app'}, {'role': 'tool', 'id': 'search'}]})
            register(db, {'app_id': 'events-a', 'config_revision': 1,
                'config': {'memory_mode': 'standard', 'allowed_memory_policies': ['standard', 'read-previous', 'off']},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(b'writer').hexdigest(),
                'principal': 'backend', 'permissions': ['memory.write_explicit'], 'tenants': ['studio']}})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            app = create_app()
        client = TestClient(app)
        def post(path, body, key, token='events-a'):
            return client.post('/v1/' + path, json=body, headers={
                'Authorization': 'Bearer ' + token, 'Idempotency-Key': key})
        opened = post('sessions', {'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira',
                      'channel': 'web', 'audience': 'private'}}, 'open').json()
        other = post('sessions', {'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira',
                     'channel': 'web', 'audience': 'private'}}, 'open', 'events-b').json()
        sid = opened['session_id']
        self.assertEqual(post('sessions/' + sid + '/commands', {'op': 'set_policy'}, 'p', 'writer').status_code, 403)
        self.assertEqual(post('sessions/' + sid + '/commands', {'op': 'remember'}, 'r', 'writer').status_code, 400)
        self.assertEqual(post('sessions/' + sid + '/commands', {'op': 'revise'}, 'v', 'writer').status_code, 403)
        self.assertEqual(post('sessions/' + sid + '/commands', {'op': []}, 'x', 'writer').status_code, 400)
        base = {'write_ref': opened['write_ref'], 'policy_epoch': opened['stamp']['policy_epoch'],
                'branch_rev': opened['stamp']['branch_rev']}
        at = datetime.now(timezone.utc).isoformat()
        def envelope(source, data, *, event=None, turn='t1', speaker='u7', role='user', rev=1, timestamp=at):
            return base | {'event': {'meta': {'event_id': event or source, 'turn_id': turn, 'source_id': source,
                   'source_rev': rev, 'speaker': speaker, 'role': role, 'origin': 'conversation',
                   'at': timestamp, 'modality': 'text'}, 'data': data}}
        def append(body, key, token='events-a', target=sid):
            return post('sessions/' + target + '/events', body, key, token)
        message = envelope('one', {'kind': 'message', 'stage': 'final_input', 'text': 'Я изучаю гитару'})
        with ThreadPoolExecutor(max_workers=8) as pool:
            attempts = list(pool.map(lambda _: append(message, 'one'), range(8)))
        self.assertTrue(all(x.status_code == 200 for x in attempts), [(x.status_code, x.text) for x in attempts])
        accepted = attempts[0].json()
        self.assertEqual(len({x.json()['receipt_id'] for x in attempts}), 1)
        self.assertEqual(accepted['seq'], 1)
        self.assertEqual(accepted['stamp']['version'], 1)
        same = append(message, 'new-intention')
        self.assertEqual(same.json()['applied'], 'already_present')
        self.assertEqual(same.json()['source'], accepted['source'])
        with psycopg.connect(dsn) as db:
            known_before_correction = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        changed = envelope('one', {'kind': 'message', 'stage': 'final_input', 'text': 'Я изучаю фортепиано'}, event='one-r2', rev=2)
        self.assertEqual(append(changed, 'one').json()['code'], 'idempotency_conflict')
        self.assertEqual(append(changed | {'event': changed['event'] | {'meta': changed['event']['meta'] | {'source_rev': 3}}}, 'skip').status_code, 409)
        revised = append(changed, 'revise')
        self.assertEqual(revised.status_code, 200, revised.text)
        self.assertEqual(revised.json()['seq'], 1)
        self.assertEqual(revised.json()['stamp']['version'], 2)
        self.assertEqual(revised.json()['source']['id'], accepted['source']['id'])
        change_body = {'lookup': {'query': 'фортепиано'}, 'purpose': 'direct_answer',
                       'view': {'mode': 'changes', 'since_version': accepted['stamp']['version']}}
        change_url = '/v1/sessions/' + sid + '/recall'
        auth = {'Authorization': 'Bearer events-a'}
        changed_hits = client.post(change_url, json=change_body, headers=auth)
        self.assertEqual(changed_hits.status_code, 200, changed_hits.text)
        self.assertEqual([hit['text'] for hit in changed_hits.json()['hits']], ['Я изучаю фортепиано'])
        self.assertEqual(changed_hits.json()['hits'][0]['evidence']['ref'], revised.json()['source'])
        old_change = client.post(change_url, json=change_body | {'lookup': {'query':'гитара'}}, headers=auth)
        self.assertEqual(old_change.json()['hits'], [])
        packet = client.post('/v1/sessions/' + sid + '/context', headers=auth, json={
            'purpose':'direct_answer', 'query':'фортепиано', 'turn_id':'changes-test',
            'view':change_body['view'], 'budget':{'tokens':512,'encoding':'o200k_base'}})
        self.assertEqual(packet.status_code, 200, packet.text)
        self.assertIn('фортепиано', packet.json()['rendered'])
        self.assertNotIn('гитару', packet.json()['rendered'])
        def search(text, token='events-a', target=sid):
            return client.post('/v1/sessions/' + target + '/recall', headers={'Authorization': 'Bearer ' + token},
                               json={'lookup': {'query': text}, 'purpose': 'direct_answer'})
        found = search('изучать фортепиано')
        self.assertEqual(found.status_code, 200, found.text)
        self.assertEqual([hit['text'] for hit in found.json()['hits']], ['Я изучаю фортепиано'])
        self.assertEqual(search('гитара').json()['hits'], [])
        def context():
            return client.post('/v1/sessions/' + sid + '/context', headers={'Authorization':'Bearer events-a'},
                json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
        packet = context()
        self.assertEqual(packet.status_code,200,packet.text)
        self.assertIn('фортепиано',packet.json()['rendered'])
        self.assertNotIn('гитару',packet.json()['rendered'])
        history_body = {'lookup': {'query':'гитара'}, 'purpose':'direct_answer',
                        'view': {'mode':'known', 'known_at':known_before_correction}}
        history = client.post('/v1/sessions/' + sid + '/recall', json=history_body,
                              headers={'Authorization':'Bearer events-a'})
        self.assertEqual(history.status_code,200,history.text)
        self.assertEqual([h['text'] for h in history.json()['hits']],['Я изучаю гитару'])
        self.assertEqual(history.json()['clock']['view']['mode'],'known')
        before_ref = history_body | {'lookup': {'by_refs':[accepted['source']]}}
        self.assertEqual(client.post('/v1/sessions/' + sid + '/recall', json=before_ref,
                           headers={'Authorization':'Bearer events-a'}).json()['hits'][0]['text'],'Я изучаю гитару')
        shortcut = {'lookup': {'query':'гитара'}, 'purpose':'direct_answer', 'filters': {'known_at':known_before_correction}}
        self.assertEqual(client.post('/v1/sessions/' + sid + '/recall', json=shortcut,
                           headers={'Authorization':'Bearer events-a'}).json()['hits'][0]['text'],'Я изучаю гитару')
        self.assertEqual(client.post('/v1/sessions/' + sid + '/recall', json=history_body | {'view':{'mode':'known','known_at':'2999-01-01T00:00:00Z'}},
                           headers={'Authorization':'Bearer events-a'}).status_code,422)
        self.assertEqual(client.post('/v1/sessions/' + sid + '/recall', json=history_body | {'view':{'mode':'known','known_at':known_before_correction,'extra':1}},
                           headers={'Authorization':'Bearer events-a'}).status_code,400)
        self.assertEqual(search('фортепиано', 'events-b', other['session_id']).json()['hits'], [])
        forget_one = {'op': 'forget', 'if_version': 2, 'target': {'source': accepted['source']}, 'area': 'relation'}
        forgotten = post('sessions/' + sid + '/commands', forget_one, 'forget-one')
        self.assertEqual(forgotten.status_code, 200, forgotten.text)
        self.assertEqual(forgotten.json()['stamp']['version'], 3)
        self.assertEqual(search('фортепиано').json()['hits'], [])
        self.assertEqual(client.post(change_url, json=change_body, headers=auth).json()['hits'], [])
        self.assertEqual(client.post('/v1/sessions/' + sid + '/recall', json=history_body,
                           headers={'Authorization':'Bearer events-a'}).json()['hits'], [])
        self.assertEqual(client.post('/v1/sessions/' + sid + '/recall', json=before_ref,
                           headers={'Authorization':'Bearer events-a'}).json()['hits'], [])
        self.assertEqual(post('sessions/' + sid + '/commands', forget_one, 'forget-one').json(), forgotten.json())
        self.assertEqual(post('sessions/' + sid + '/commands', forget_one | {'if_version': 3}, 'forget-one').json()['code'], 'idempotency_conflict')
        cross_forget = forget_one | {'if_version': 0}
        self.assertEqual(post('sessions/' + other['session_id'] + '/commands', cross_forget, 'cross-forget', 'events-b').status_code, 404)
        self.assertEqual(append(message, 'one').json()['code'], 'stale_context')
        self.assertEqual(append(message, 'resubmit').json()['code'], 'stale_context')
        self.assertEqual(append(message, 'cross', 'events-b').status_code, 403)
        impostor = envelope('fraud', message['event']['data'], speaker='other')
        self.assertEqual(append(impostor, 'fraud').status_code, 403)
        wrong_role = envelope('wrong-role', {'kind': 'message', 'stage': 'generated', 'text': 'text'})
        self.assertEqual(append(wrong_role, 'wrong-role').json()['code'], 'invalid_event')
        generated = envelope('answer', {'kind': 'message', 'stage': 'generated', 'text': 'Да 🎸!'}, speaker='mira', role='persona')
        gen = append(generated, 'answer')
        self.assertEqual(gen.status_code, 200, gen.text)
        def recall(ref):
            return client.post('/v1/sessions/' + sid + '/recall', headers={'Authorization': 'Bearer events-a'},
                               json={'lookup': {'by_refs': [ref]}, 'purpose': 'direct_answer'})
        self.assertEqual(recall(gen.json()['source']).json()['hits'], [])
        self.assertNotIn('Да 🎸',context().json()['rendered'])
        self.assertEqual(search('🎸').json()['hits'], [])
        self.assertEqual(search('-несуществующее').json()['hits'], [])
        with psycopg.connect(dsn) as db:
            before_delivery = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        delivery = envelope('delivery', {'kind': 'delivery', 'target': gen.json()['source'],
                            'confirmed': 'shown', 'prefix_chars': 4}, speaker='app', role='agent')
        wrong_turn = envelope('wrong-turn-delivery', delivery['event']['data'], turn='other-turn',
                              speaker='app', role='agent')
        wrong = append(wrong_turn, 'wrong-turn-delivery')
        self.assertEqual((wrong.status_code, wrong.json()['code']), (422, 'invalid_event'))
        self.assertEqual(recall(gen.json()['source']).json()['hits'], [])
        self.assertEqual(append(delivery, 'delivery').status_code, 200)
        self.assertEqual(recall(gen.json()['source']).json()['hits'][0]['text'], 'Да 🎸')
        delivery_change = {'lookup': {'by_refs':[gen.json()['source']]}, 'purpose':'direct_answer',
                           'view':{'mode':'changes','since_version':gen.json()['stamp']['version']}}
        after_delivery = client.post(change_url, json=delivery_change, headers=auth)
        self.assertEqual(after_delivery.status_code,200,after_delivery.text)
        self.assertEqual([item['text'] for item in after_delivery.json()['hits']], ['Да 🎸'])
        known_before={'purpose':'direct_answer','view':{'mode':'known','known_at':before_delivery},
                      'budget':{'tokens':2048,'encoding':'o200k_base'}}
        historical_before=client.post('/v1/sessions/'+sid+'/context',json=known_before,
                                      headers={'Authorization':'Bearer events-a'})
        self.assertEqual(historical_before.status_code,200,historical_before.text)
        self.assertNotIn('Да 🎸',historical_before.json()['rendered'])
        with psycopg.connect(dsn) as db:
            delivered_at=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        known_after=known_before | {'view':{'mode':'known','known_at':delivered_at}}
        historical_after=client.post('/v1/sessions/'+sid+'/context',json=known_after,
                                     headers={'Authorization':'Bearer events-a'})
        self.assertEqual(historical_after.status_code,200,historical_after.text)
        self.assertIn('Да 🎸',historical_after.json()['rendered'])
        self.assertNotIn('Да 🎸!',historical_after.json()['rendered'])
        self.assertIn('Да 🎸',context().json()['rendered'])
        self.assertNotIn('Да 🎸!',context().json()['rendered'])
        historical_generation = {'lookup': {'by_refs':[gen.json()['source']]}, 'purpose':'direct_answer',
                                 'view': {'mode':'known','known_at':before_delivery}}
        self.assertEqual(client.post('/v1/sessions/' + sid + '/recall', json=historical_generation,
                         headers={'Authorization':'Bearer events-a'}).json()['hits'],[])
        bad_delivery = envelope('bad-delivery', delivery['event']['data'] | {'prefix_chars': 6}, speaker='app', role='agent')
        self.assertEqual(append(bad_delivery, 'bad-delivery').json()['code'], 'invalid_event')
        call = envelope('call', {'kind': 'tool_call', 'call_id': 'c1', 'name': 'lookup', 'arguments': '{}'},
                        speaker='mira', role='persona')
        self.assertEqual(append(call, 'call').status_code, 200)
        end = envelope('end', {'kind': 'turn_end'}, speaker='app', role='agent')
        self.assertEqual(append(end, 'end').json()['code'], 'open_turn')
        result = envelope('result', {'kind': 'tool_result', 'call_id': 'c1', 'result': 'ok', 'status': 'completed'},
                          speaker='search', role='tool')
        self.assertEqual(append(result, 'result').status_code, 200)
        self.assertEqual(append(end, 'end').status_code, 200)
        self.assertEqual(append(envelope('late', message['event']['data']), 'late').json()['code'], 'invalid_event')
        delivered_late = envelope('late-delivery', delivery['event']['data'] | {'prefix_chars': 5}, speaker='app', role='agent')
        self.assertEqual(append(delivered_late, 'late-delivery').status_code, 200)
        self.assertEqual(recall(gen.json()['source']).json()['hits'][0]['text'], 'Да 🎸!')
        with psycopg.connect(dsn) as db:
            version = db.execute("SELECT version FROM memory_subject_versions WHERE app_id='events-a'").fetchone()[0]
        forget_generated = {'op': 'forget', 'if_version': version, 'area': 'relation',
                            'target': {'source': gen.json()['source']}}
        self.assertEqual(post('sessions/' + sid + '/commands', forget_generated, 'forget-answer').status_code, 200)
        self.assertEqual(recall(gen.json()['source']).json()['hits'], [])
        self.assertEqual(search('🎸').json()['hits'], [])
        historical_forgotten=client.post('/v1/sessions/'+sid+'/context',json=known_after,
                                         headers={'Authorization':'Bearer events-a'})
        self.assertEqual(historical_forgotten.status_code,200,historical_forgotten.text)
        self.assertNotIn('Да 🎸',historical_forgotten.json()['rendered'])
        self.assertEqual(search('-несуществующее').json()['hits'], [])
        self.assertEqual(append(delivery, 'delivery').json()['code'], 'stale_context')
        self.assertEqual(append(delivered_late, 'late-delivery').json()['code'], 'stale_context')
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id='events-a' AND source_id IN ('answer','delivery','late-delivery') AND revoked_at IS NOT NULL").fetchone()[0], 3)
        pre_pause = envelope('forget-in-pause', message['event']['data'], turn='t2', timestamp=datetime.now(timezone.utc).isoformat())
        pre_ack = append(pre_pause, 'forget-in-pause')
        self.assertEqual(pre_ack.status_code, 200, pre_ack.text)
        version = pre_ack.json()['stamp']['version']
        disable = post('sessions/' + sid + '/commands', {'op': 'set_policy', 'policy_ref': 'read-previous', 'if_version': version}, 'disable')
        self.assertEqual(disable.status_code, 200, disable.text)
        paused = datetime.now(timezone.utc).isoformat()
        during = envelope('paused', message['event']['data'], turn='t2', timestamp=paused)
        self.assertEqual(append(during, 'paused').json()['code'], 'memory_disabled')
        delete_paused = {'op': 'forget', 'if_version': version + 1, 'area': 'relation',
                         'target': {'source': pre_ack.json()['source']}}
        paused_ack = post('sessions/' + sid + '/commands', delete_paused, 'delete-paused')
        self.assertEqual(paused_ack.status_code, 200, paused_ack.text)
        enabled = post('sessions/' + sid + '/commands', {'op': 'set_policy', 'policy_ref': 'standard',
                       'if_version': paused_ack.json()['stamp']['version']}, 'enable')
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertEqual(append(during, 'old').json()['code'], 'stale_context')
        base.update({'write_ref': enabled.json()['write_ref'], 'policy_epoch': enabled.json()['stamp']['policy_epoch']})
        replay = during | {'write_ref': base['write_ref'], 'policy_epoch': base['policy_epoch']}
        self.assertEqual(append(replay, 'replay').json()['code'], 'stale_context')
        after = envelope('after', message['event']['data'], turn='t2', timestamp=datetime.now(timezone.utc).isoformat())
        after_ack = append(after, 'after')
        self.assertEqual(after_ack.status_code, 200)
        cross = after | {'write_ref': other['write_ref'], 'policy_epoch': other['stamp']['policy_epoch']}
        self.assertEqual(append(cross, 'other-app', 'events-b', other['session_id']).status_code, 200)
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM memory_event_sources WHERE app_id='events-a' AND source_id='paused'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM memory_event_revisions WHERE app_id='events-a' AND source_id='one'").fetchone()[0], 2)
        off = post('sessions/' + sid + '/commands', {'op': 'set_policy', 'policy_ref': 'off',
                   'if_version': after_ack.json()['stamp']['version']}, 'off')
        self.assertEqual(off.status_code, 200, off.text)
        self.assertEqual(recall(after_ack.json()['source']).json()['code'], 'memory_disabled')
        # Even if authentication succeeded before a revocation, the write transaction
        # rechecks and locks the credential before it touches conversation state.
        identity = app.state.credential_registry.authenticate('Bearer events-a')
        with psycopg.connect(dsn) as db:
            revoke(db, hashlib.sha256(b'events-a').hexdigest())
        with psycopg.connect(dsn) as db, self.assertRaises(ContactNotAuthorized):
            append_event(db, identity, sid, after, 'stale-credential')
        self.assertEqual(append(after, 'revoked').status_code, 401)
