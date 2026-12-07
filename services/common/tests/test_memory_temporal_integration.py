from datetime import datetime, timedelta, timezone
import hashlib
import os
import time
from unittest.mock import patch
import unittest
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class TemporalIntegrationTest(unittest.TestCase):
    def test_controlled_clock_compact_restart_open_tool_and_revocation(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        token = 'controlled-clock-compact'
        instant = datetime.now(timezone.utc) + timedelta(minutes=10)
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'session.read', 'event.write',
                'session.compact', 'owner.manage'], 'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}, {'role': 'agent', 'id': 'app'},
                             {'role': 'persona', 'id': 'mira'}]})
            db.execute('CREATE SCHEMA controlled_compact_clock')
            db.execute('CREATE TABLE controlled_compact_clock.instant (value timestamptz NOT NULL)')
            db.execute('INSERT INTO controlled_compact_clock.instant VALUES (%s)', (instant,))
            db.execute('''CREATE FUNCTION controlled_compact_clock.clock_timestamp() RETURNS timestamptz
                LANGUAGE sql STABLE AS 'SELECT value FROM controlled_compact_clock.instant' ''')
        controlled = dsn + '?options=' + quote('-c search_path=controlled_compact_clock,pg_catalog,public')
        try:
            with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': controlled}):
                client = TestClient(create_app())
            headers = {'Authorization': 'Bearer ' + token}
            def post(path, body, key):
                return client.post('/v1/' + path, json=body, headers=headers | {'Idempotency-Key': key})
            opened = post('sessions', {'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira',
                'channel': 'web', 'audience': 'private'}}, 'open')
            self.assertEqual(opened.status_code, 200, opened.text)
            session = opened.json()
            sid = session['session_id']
            base = {'write_ref': session['write_ref'], 'policy_epoch': session['stamp']['policy_epoch'],
                    'branch_rev': session['stamp']['branch_rev']}
            def append(name, turn, role, speaker, data):
                return post('sessions/' + sid + '/events', base | {'event': {'meta': {
                    'event_id': name, 'source_id': name, 'source_rev': 1, 'turn_id': turn,
                    'role': role, 'speaker': speaker, 'origin': 'conversation',
                    'at': (instant-timedelta(seconds=10)).isoformat(), 'modality': 'text'},
                    'data': data}}, name)
            first = append('first', 't1', 'user', 'u7',
                {'kind': 'message', 'stage': 'final_input', 'text': 'Первый разговор'})
            self.assertEqual(first.status_code, 200, first.text)
            end = append('end', 't1', 'agent', 'app', {'kind': 'turn_end'})
            self.assertEqual(end.status_code, 200, end.text)
            tail = append('tail', 't2', 'user', 'u7',
                {'kind': 'message', 'stage': 'final_input', 'text': 'Следующий вопрос'})
            self.assertEqual(tail.status_code, 200, tail.text)
            call = append('call', 't2', 'persona', 'mira',
                {'kind': 'tool_call', 'call_id': 'lookup', 'name': 'search', 'arguments': '{}'})
            self.assertEqual(call.status_code, 200, call.text)
            request = {'mode': 'stored', 'if_version': call.json()['stamp']['version'],
                'max_through_seq': call.json()['seq'], 'keep_recent_turns': 0,
                'budget': {'tokens': 8192, 'encoding': 'o200k_base'}}
            with patch('services.memory.compact.summarize', return_value=[{'text': 'Первый разговор',
                                                                          'sources': [first.json()['source']]}]):
                compacted = client.post('/v1/sessions/' + sid + '/compact', headers=headers, json=request)
            self.assertEqual(compacted.status_code, 200, compacted.text)
            checkpoint = compacted.json()['checkpoint_id']
            self.assertEqual(compacted.json()['summary']['through_seq'], end.json()['seq'])
            self.assertEqual([row['seq'] for row in compacted.json()['tail']],
                             [tail.json()['seq'], call.json()['seq']])
            self.assertEqual(compacted.json()['open_calls'][0]['source'], call.json()['source'])
            self.assertEqual(datetime.fromisoformat(compacted.json()['checkpoint_expires_at']),
                             instant + timedelta(hours=24))
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE controlled_compact_clock.instant SET value=%s', (instant + timedelta(seconds=1),))
            with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': controlled}):
                restarted = TestClient(create_app())
            state_url = '/v1/sessions/' + sid + '/state'
            resumed = restarted.get(state_url, headers=headers, params={'checkpoint_id': checkpoint})
            self.assertEqual(resumed.status_code, 200, resumed.text)
            self.assertEqual(resumed.json()['summary'], compacted.json()['summary'])
            self.assertEqual(resumed.json()['open_calls'][0]['source'], call.json()['source'])
            small = restarted.get(state_url, headers=headers, params={'checkpoint_id': checkpoint, 'budget_tokens': 1})
            self.assertEqual((small.status_code, small.json()['code']), (422, 'budget_too_small'))
            forgotten = restarted.post('/v1/sessions/' + sid + '/commands', headers=headers |
                {'Idempotency-Key': 'forget'}, json={'op': 'forget', 'area': 'relation',
                'if_version': call.json()['stamp']['version'], 'target': {'source': first.json()['source']}})
            self.assertEqual(forgotten.status_code, 200, forgotten.text)
            stale = restarted.get(state_url, headers=headers, params={'checkpoint_id': checkpoint})
            self.assertEqual((stale.status_code, stale.json()['code']), (409, 'stale_context'))
            fresh = restarted.get(state_url, headers=headers)
            self.assertEqual(fresh.status_code, 200, fresh.text)
            self.assertNotIn('Первый разговор', fresh.text)
            self.assertEqual(fresh.json()['open_calls'][0]['source'], call.json()['source'])
        finally:
            with psycopg.connect(dsn) as db:
                db.execute('DROP SCHEMA controlled_compact_clock CASCADE')

    def test_live_typed_search_does_not_apply_expired_or_future_preferences(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        token = 'typed-preference-time'
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            register(db, {'app_id':token,'config_revision':1,'config':{'memory_mode':'standard'},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                'principal':'backend','permissions':['session.open','memory.write_explicit','memory.search'],
                'tenants':['studio']}})
            register_contact(db, {'app_id':token,'tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'pair','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u7'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        headers={'Authorization':'Bearer '+token}
        def post(path,body,key=None):
            return client.post('/v1/'+path,json=body,headers=headers | ({'Idempotency-Key':key} if key else {}))
        opened=post('sessions',{'client_session':'chat','select':{'user':'u7','persona':'mira',
            'channel':'web','audience':'private'}},'open').json()
        now=datetime.now(timezone.utc)
        for name,extra in [('active',{}), ('expired',{'effective_until':(now-timedelta(seconds=1)).isoformat(),
                                                     'review_after':(now-timedelta(days=1)).isoformat()}),
                           ('future',{'effective_at':(now+timedelta(days=1)).isoformat()})]:
            response=post('sessions/'+opened['session_id']+'/commands',{'op':'remember','area':'relation',
                'write_ref':opened['write_ref'],'fact':{'field':'style','kind':'stated_preference','value':name} | extra,
                'basis':{'inline':{'id':name,'rev':1,'speaker':'u7','origin':'form','at':now.isoformat(),
                                  'modality':'text','text':'style '+name}}},name)
            self.assertEqual(response.status_code,200,response.text)
        response=post('sessions/'+opened['session_id']+'/recall',{'lookup':{'query':'style'},
            'purpose':'direct_answer','filters':{'kinds':['stated_preference']}})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual([hit['text'] for hit in response.json()['hits']],['active'])
        history=post('sessions/'+opened['session_id']+'/recall',{'lookup':{'query':'style'},
            'purpose':'direct_answer','filters':{'kinds':['stated_preference']},
            'view':{'mode':'changes','since_version':0}})
        self.assertEqual(history.status_code,200,history.text)
        statuses={hit['text']:hit['time']['status'] for hit in history.json()['hits'] if hit.get('record_id')}
        self.assertEqual(statuses,{'active':'active','expired':'expired','future':'planned'})

    def test_tail_scans_past_undelivered_messages_in_live_and_known_views(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        token = 'temporal-tail-filter'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id':token, 'config_revision':1, 'config':{'memory_mode':'standard'},
                'tenants':['studio'], 'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                'principal':'backend', 'permissions':['session.open','event.write','memory.search','memory.context'],
                'tenants':['studio']}})
            register_contact(db, {'app_id':token, 'tenant':'studio', 'principal':'backend', 'user':'u7',
                'persona':'mira', 'relation':'pair', 'channel':'web', 'audience':'private',
                'speakers':[{'role':'user','id':'u7'}, {'role':'persona','id':'mira'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        headers = {'Authorization':'Bearer '+token}
        opened = client.post('/v1/sessions', headers=headers | {'Idempotency-Key':'open'},
            json={'client_session':'chat','select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}})
        self.assertEqual(opened.status_code,200,opened.text)
        session = opened.json()
        url = '/v1/sessions/'+session['session_id']
        base = {'write_ref':session['write_ref'], 'policy_epoch':session['stamp']['policy_epoch'],
                'branch_rev':session['stamp']['branch_rev']}
        now = datetime.now(timezone.utc).isoformat()
        def append(index, role, speaker, stage, text):
            name = 'tail-'+str(index)
            event = {'meta':{'event_id':name,'source_id':name,'source_rev':1,'turn_id':'t1',
                     'speaker':speaker,'role':role,'origin':'conversation','at':now,'modality':'text'},
                     'data':{'kind':'message','stage':stage,'text':text}}
            response = client.post(url+'/events',headers=headers | {'Idempotency-Key':name},json=base | {'event':event})
            self.assertEqual(response.status_code,200,response.text)
        append(-1,'user','u7','final_input','Первое видимое сообщение')
        append(0,'user','u7','final_input','Сообщение до недоставленных ответов')
        for index in range(1,129):
            append(index,'persona','mira','generated','Непоказанный ответ '+str(index))
        with psycopg.connect(dsn) as db:
            known = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        for view in ({'mode':'live'}, {'mode':'known','known_at':known}):
            response = client.post(url+'/context',headers=headers,json={'purpose':'direct_answer',
                'view':view,'budget':{'tokens':4096,'encoding':'o200k_base'}})
            self.assertEqual(response.status_code,200,response.text)
            self.assertIn('Сообщение до недоставленных ответов',response.json()['rendered'])
            self.assertLess(response.json()['rendered'].index('Первое видимое сообщение'),
                            response.json()['rendered'].index('Сообщение до недоставленных ответов'))
            self.assertNotIn('Непоказанный ответ',response.json()['rendered'])

    def test_knowledge_cutoff_does_not_include_uncommitted_write(self):
        """A cutoff before commit cannot include the subsequently published fact."""
        import psycopg
        from services.common.identity import PostgresCredentialRegistry
        from services.memory.records import write_record

        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        token = 'knowledge-commit-boundary'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id':token, 'config_revision':1, 'config':{'memory_mode':'standard'},
                'tenants':['studio'], 'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                'principal':'backend', 'permissions':['session.open','memory.write_explicit','memory.search','memory.context'],
                'tenants':['studio']}})
            register_contact(db, {'app_id':token,'tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'pair','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u7'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        headers = {'Authorization':'Bearer '+token, 'Idempotency-Key':'open'}
        opened = client.post('/v1/sessions', headers=headers, json={'client_session':'chat',
            'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}})
        self.assertEqual(opened.status_code,200,opened.text)
        session = opened.json()
        registry = PostgresCredentialRegistry(lambda: psycopg.connect(dsn))
        identity = registry.authenticate('Bearer '+token)
        now = datetime.now(timezone.utc).isoformat()
        with psycopg.connect(dsn) as writer:
            with writer.transaction():
                receipt = write_record(writer, identity, session['session_id'], {'op':'remember','area':'relation',
                    'write_ref':session['write_ref'],'fact':{'field':'race','kind':'stated_fact','value':'violet'},
                    'basis':{'inline':{'id':'race-source','rev':1,'speaker':'u7','origin':'form','at':now,
                                       'modality':'text','text':'violet'}}}, 'race-write')
                transaction_id = writer.execute('SELECT commit_transaction::text FROM memory_record_revisions '
                    'WHERE record_id=%s AND rev=1', (receipt['record_id'],)).fetchone()[0]
                self.assertEqual(writer.execute('SELECT commit_transaction::text FROM memory_event_revisions r '
                    'JOIN memory_event_sources s ON (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,'
                    's.scene_key,s.branch,s.source_id)=(r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,'
                    'r.scene_key,r.branch,r.source_id) WHERE s.service_id=%s',
                    (receipt['source']['id'],)).fetchone()[0], transaction_id)
                with psycopg.connect(dsn) as observer:
                    cutoff = observer.execute('SELECT clock_timestamp()').fetchone()[0]
                    self.assertIsNone(observer.execute('SELECT 1 FROM memory_commit_ledger '
                        'WHERE transaction_id=%s::xid8',(transaction_id,)).fetchone())
                self.assertLessEqual(datetime.fromisoformat(receipt['revised_at']),cutoff)
                # The write remains uncommitted until the writer context exits.
        response = client.post('/v1/sessions/'+session['session_id']+'/recall',
            headers={'Authorization':'Bearer '+token}, json={'lookup':{'query':'violet'},
            'purpose':'direct_answer','view':{'mode':'known','known_at':cutoff.isoformat()}})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['hits'],[],response.text)
        exact = client.post('/v1/sessions/'+session['session_id']+'/recall',
            headers={'Authorization':'Bearer '+token}, json={'lookup':{'by_refs':[receipt['source']]},
            'purpose':'direct_answer','view':{'mode':'known','known_at':cutoff.isoformat()}})
        self.assertEqual(exact.status_code,200,exact.text)
        self.assertEqual(exact.json()['hits'],[],exact.text)
        packet = client.post('/v1/sessions/'+session['session_id']+'/context',
            headers={'Authorization':'Bearer '+token}, json={'query':'violet', 'purpose':'direct_answer', 'turn_id':'race',
            'budget':{'tokens':1024,'encoding':'o200k_base'},
            'view':{'mode':'known','known_at':cutoff.isoformat()}})
        self.assertEqual(packet.status_code,200,packet.text)
        self.assertNotIn('violet',packet.json()['rendered'])
        current = client.post('/v1/sessions/'+session['session_id']+'/recall',
            headers={'Authorization':'Bearer '+token}, json={'lookup':{'query':'violet'},'purpose':'direct_answer'})
        self.assertEqual(current.status_code,200,current.text)
        self.assertTrue(current.json()['hits'],current.text)

    def test_local_midnight_with_controlled_database_clock(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        token = 'time-controlled-midnight'
        zone = ZoneInfo('Asia/Novosibirsk')
        actual = datetime.now(timezone.utc)
        local = actual.astimezone(zone)
        next_day = local.date() + timedelta(days=1)
        midnight = datetime.combine(next_day, datetime.min.time(), zone).astimezone(timezone.utc)
        if midnight - actual < timedelta(seconds=10):
            next_day += timedelta(days=1)
            midnight = datetime.combine(next_day, datetime.min.time(), zone).astimezone(timezone.utc)
        before = midnight - timedelta(seconds=3)
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1,
                'config': {'memory_mode': 'standard', 'timezone': 'Asia/Novosibirsk'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'memory.write_explicit', 'memory.search',
                'memory.context', 'context.read', 'owner.manage'], 'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}]})
            db.execute('CREATE SCHEMA controlled_memory_clock')
            db.execute('CREATE TABLE controlled_memory_clock.instant (value timestamptz NOT NULL)')
            db.execute('INSERT INTO controlled_memory_clock.instant VALUES (%s)', (before,))
            db.execute('''CREATE FUNCTION controlled_memory_clock.clock_timestamp() RETURNS timestamptz
                LANGUAGE sql STABLE AS 'SELECT value FROM controlled_memory_clock.instant' ''')
            db.execute('''CREATE FUNCTION controlled_memory_clock.memory_knowledge_time(xid8) RETURNS timestamptz
                LANGUAGE sql STABLE AS 'SELECT staged_at FROM public.memory_commit_ledger WHERE transaction_id=$1' ''')
            for table, column in (('memory_event_revisions', 'recorded_at'),
                                  ('memory_records', 'created_at'), ('memory_record_revisions', 'revised_at'),
                                  ('memory_commit_ledger', 'staged_at')):
                db.execute(f'ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT controlled_memory_clock.clock_timestamp()')
        controlled_dsn = dsn + '?options=' + quote('-c search_path=controlled_memory_clock,pg_catalog,public')
        try:
            with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': controlled_dsn}):
                client = TestClient(create_app())
            headers = {'Authorization': 'Bearer ' + token}
            def post(path, body, key=None):
                return client.post('/v1/' + path, json=body,
                    headers=headers | ({'Idempotency-Key': key} if key else {}))
            opened = post('sessions', {'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira',
                'channel': 'web', 'audience': 'private'}}, 'open')
            self.assertEqual(opened.status_code, 200, opened.text)
            session = opened.json()
            sid = session['session_id']
            saved = post('sessions/' + sid + '/commands', {'op': 'remember', 'area': 'relation',
                'write_ref': session['write_ref'], 'fact': {'field': 'reply_length', 'kind': 'stated_preference',
                'value': 'one_sentence', 'effective_until': midnight.isoformat()}, 'basis': {'inline': {
                'id': 'only-today', 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': actual.isoformat(),
                'modality': 'text', 'text': 'Сегодня отвечай кратко'}}}, 'today')
            self.assertEqual(saved.status_code, 200, saved.text)
            request = {'purpose': 'direct_answer', 'budget': {'tokens': 1024, 'encoding': 'o200k_base'},
                       'turn_id': 'midnight-test'}
            first = post('sessions/' + sid + '/context', request)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(datetime.fromisoformat(first.json()['clock']['as_of']), before)
            self.assertEqual(first.json()['clock']['zone'], 'Asia/Novosibirsk')
            self.assertEqual(first.json()['clock']['local_date'], (next_day - timedelta(days=1)).isoformat())
            self.assertEqual(datetime.fromisoformat(first.json()['expires_at']), midnight)
            self.assertTrue(any(item['use'] == 'apply_silently' for item in first.json()['blocks']))
            typed = post('sessions/' + sid + '/turn-inputs', {'turn_id': 'midnight-test',
                'packet_id': first.json()['packet_id']})
            self.assertEqual(typed.status_code, 200, typed.text)
            self.assertIn(('reply_length', 'one_sentence', 'apply_silently'),
                          [(item['field'], item['value'], item['use']) for item in typed.json()['inputs']])
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE controlled_memory_clock.instant SET value=%s', (midnight,))
            stale = post('sessions/' + sid + '/context', request | {'anchor_packet_id': first.json()['packet_id']})
            self.assertEqual((stale.status_code, stale.json()['code']), (409, 'stale_context'))
            second = post('sessions/' + sid + '/context', request)
            self.assertEqual(second.status_code, 200, second.text)
            self.assertEqual(datetime.fromisoformat(second.json()['clock']['as_of']), midnight)
            self.assertEqual(second.json()['clock']['local_date'], next_day.isoformat())
            self.assertEqual(second.json()['stamp']['version'], first.json()['stamp']['version'])
            self.assertFalse(any(item['use'] == 'apply_silently' for item in second.json()['blocks']))
            typed_after = post('sessions/' + sid + '/turn-inputs', {'turn_id': 'midnight-test',
                'packet_id': second.json()['packet_id']})
            self.assertEqual(typed_after.status_code, 200, typed_after.text)
            self.assertNotIn('reply_length', [item['field'] for item in typed_after.json()['inputs']])
            plan = post('sessions/' + sid + '/commands', {'op': 'remember', 'area': 'relation',
                'write_ref': session['write_ref'], 'fact': {'field': 'audition', 'kind': 'reported_plan',
                'value': 'прослушивание', 'outcome': 'planned', 'when': {'precision': 'day',
                'date': (next_day - timedelta(days=1)).isoformat(), 'zone': 'Asia/Novosibirsk'}},
                'basis': {'inline': {'id': 'audition-plan', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                'at': actual.isoformat(), 'modality': 'text', 'text': 'Запланировано прослушивание'}}}, 'plan')
            self.assertEqual(plan.status_code, 200, plan.text)
            query = post('sessions/' + sid + '/context', request | {'query': 'прослушивание'})
            self.assertEqual(query.status_code, 200, query.text)
            plan_blocks = [item for item in query.json()['blocks'] if item.get('record_id') == plan.json()['record_id']]
            self.assertEqual(len(plan_blocks), 1, query.text)
            self.assertEqual((plan_blocks[0]['time']['status'], plan_blocks[0]['use']), ('outcome_unknown', 'may_ask'))
            self.assertIn('outcome_unknown', plan_blocks[0]['text'])
            self.assertIn('outcome_unknown', query.json()['rendered'])
            knowledge_cutoff = midnight + timedelta(hours=5)
            corrected_at = midnight + timedelta(hours=9)
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE controlled_memory_clock.instant SET value=%s', (corrected_at,))
            correction = post('sessions/' + sid + '/commands', {'op': 'revise', 'area': 'relation',
                'write_ref': session['write_ref'], 'if_version': plan.json()['stamp']['version'],
                'record_id': plan.json()['record_id'], 'fact': {'field': 'audition', 'kind': 'reported_plan',
                'value': 'прослушивание отменено', 'outcome': 'cancelled',
                'review_after': (midnight + timedelta(hours=6)).isoformat(), 'when': {'precision': 'day',
                'date': (next_day - timedelta(days=1)).isoformat(), 'zone': 'Asia/Novosibirsk'}},
                'basis': {'inline': {'id': 'audition-cancel', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                'at': (midnight - timedelta(hours=2)).isoformat(), 'modality': 'text',
                'text': 'Прослушивание отменено ранее'}}}, 'cancel')
            self.assertEqual(correction.status_code, 200, correction.text)
            live = post('sessions/' + sid + '/context', request | {'query': 'прослушивание'})
            self.assertEqual(live.status_code, 200, live.text)
            self.assertEqual([(block['record_rev'], block['time']['status']) for block in live.json()['blocks']
                              if block.get('record_id') == plan.json()['record_id']], [(2, 'cancelled')], live.text)
            subject_at = (midnight - timedelta(hours=1)).isoformat()
            history = {'purpose': 'direct_answer', 'query': 'прослушивание',
                'budget': {'tokens': 1024, 'encoding': 'o200k_base'},
                'view': {'mode': 'at', 'valid_at': subject_at, 'known_at': knowledge_cutoff.isoformat()}}
            old = post('sessions/' + sid + '/context', history)
            self.assertEqual(old.status_code, 200, old.text)
            self.assertEqual([(block['record_rev'], block['time']['status']) for block in old.json()['blocks']
                              if block.get('record_id') == plan.json()['record_id']], [(1, 'planned')])
            current = post('sessions/' + sid + '/context', history | {'view': history['view'] |
                {'known_at': corrected_at.isoformat()}})
            self.assertEqual(current.status_code, 200, current.text)
            self.assertEqual([(block['record_rev'], block['time']['status']) for block in current.json()['blocks']
                              if block.get('record_id') == plan.json()['record_id']], [(2, 'cancelled')])
            changes = post('sessions/' + sid + '/recall', {'lookup': {'query': 'прослушивание'},
                'purpose': 'direct_answer', 'view': {'mode': 'changes',
                'since_version': plan.json()['stamp']['version']}})
            self.assertEqual(changes.status_code, 200, changes.text)
            self.assertEqual([(hit['record_rev'], hit['time']['status']) for hit in changes.json()['hits']
                              if hit.get('record_id') == plan.json()['record_id']], [(2, 'cancelled')])
            legacy_known = post('sessions/' + sid + '/recall', {'lookup': {'query': 'прослушивание'},
                'purpose': 'direct_answer', 'filters': {'known_at': knowledge_cutoff.isoformat()}})
            self.assertEqual(legacy_known.status_code, 200, legacy_known.text)
            self.assertEqual([(hit['record_rev'], hit['time']['status']) for hit in legacy_known.json()['hits']
                              if hit.get('record_id') == plan.json()['record_id']], [(1, 'outcome_unknown')])
            deleted = post('sessions/' + sid + '/commands', {'op': 'forget', 'area': 'relation',
                'if_version': correction.json()['stamp']['version'],
                'target': {'record_id': plan.json()['record_id']}}, 'forget-audition')
            self.assertEqual(deleted.status_code, 200, deleted.text)
            gone = post('sessions/' + sid + '/context', history)
            self.assertEqual(gone.status_code, 200, gone.text)
            self.assertNotIn('прослушивание', gone.json()['rendered'])
            gone_current = post('sessions/' + sid + '/context', history | {'view': history['view'] |
                {'known_at': corrected_at.isoformat()}})
            self.assertEqual(gone_current.status_code, 200, gone_current.text)
            self.assertNotIn('прослушивание', gone_current.json()['rendered'])
            future = post('sessions/' + sid + '/commands', {'op': 'remember', 'area': 'relation',
                'write_ref': session['write_ref'], 'fact': {'field': 'future-trip', 'kind': 'reported_plan',
                'value': 'поездка в Томск', 'outcome': 'planned', 'when': {'precision': 'day',
                'date': (next_day + timedelta(days=2)).isoformat(), 'zone': 'Asia/Novosibirsk'}},
                'basis': {'inline': {'id': 'future-trip', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                'at': corrected_at.isoformat(), 'modality': 'text', 'text': 'Поеду в Томск'}}}, 'future-trip')
            self.assertEqual(future.status_code, 200, future.text)
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE controlled_memory_clock.instant SET value=%s', (corrected_at + timedelta(hours=2),))
            known = post('sessions/' + sid + '/recall', {'lookup': {'query': 'поездка'},
                'purpose': 'direct_answer', 'view': {'mode': 'known',
                'known_at': (corrected_at + timedelta(hours=1)).isoformat()}})
            self.assertEqual(known.status_code, 200, known.text)
            self.assertEqual([(hit['record_id'], hit['record_rev'], hit['time']['status'])
                              for hit in known.json()['hits']], [(future.json()['record_id'], 1, 'planned')])
            self.assertEqual(known.json()['hits'][0]['time']['when']['date'],
                             (next_day + timedelta(days=2)).isoformat())
            revised_trip = post('sessions/' + sid + '/commands', {'op': 'revise', 'area': 'relation',
                'write_ref': session['write_ref'], 'if_version': future.json()['stamp']['version'],
                'record_id': future.json()['record_id'], 'fact': {'field': 'future-trip', 'kind': 'reported_plan',
                'value': 'поездка в Новосибирск', 'outcome': 'planned', 'when': {'precision': 'day',
                'date': (next_day + timedelta(days=2)).isoformat(), 'zone': 'Asia/Novosibirsk'}},
                'basis': {'inline': {'id': 'trip-changed', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                'at': corrected_at.isoformat(), 'modality': 'text', 'text': 'Я изменил место'}}}, 'trip-changed')
            self.assertEqual(revised_trip.status_code, 200, revised_trip.text)
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE controlled_memory_clock.instant SET value=%s',
                           (midnight + timedelta(days=4),))
            previous_trip = post('sessions/' + sid + '/recall', {'lookup': {'query': 'поездка'},
                'purpose': 'direct_answer', 'view': {'mode': 'known',
                'known_at': (corrected_at + timedelta(hours=1)).isoformat()}})
            self.assertEqual(previous_trip.status_code, 200, previous_trip.text)
            self.assertEqual([hit['text'] for hit in previous_trip.json()['hits']], ['поездка в Томск'])
            self.assertEqual(previous_trip.json()['hits'][0]['time']['status'], 'planned')
            known_packet = post('sessions/' + sid + '/context', {'query': 'поездка',
                'purpose': 'direct_answer', 'budget': {'tokens': 1024, 'encoding': 'o200k_base'},
                'view': {'mode': 'known', 'known_at': (corrected_at + timedelta(hours=1)).isoformat()}})
            self.assertEqual(known_packet.status_code, 200, known_packet.text)
            self.assertEqual([block['time']['status'] for block in known_packet.json()['blocks']
                              if block.get('record_id') == future.json()['record_id']], ['planned'])
            forgotten_trip = post('sessions/' + sid + '/commands', {'op': 'forget', 'area': 'relation',
                'if_version': revised_trip.json()['stamp']['version'],
                'target': {'record_id': future.json()['record_id']}}, 'forget-trip')
            self.assertEqual(forgotten_trip.status_code, 200, forgotten_trip.text)
            forgotten_known = post('sessions/' + sid + '/recall', {'lookup': {'query': 'поездка'},
                'purpose': 'direct_answer', 'view': {'mode': 'known',
                'known_at': (corrected_at + timedelta(hours=1)).isoformat()}})
            self.assertEqual(forgotten_known.status_code, 200, forgotten_known.text)
            self.assertEqual(forgotten_known.json()['hits'], [])
            written_at = midnight + timedelta(days=4)
            future_rule = post('sessions/' + sid + '/commands', {'op':'remember', 'area':'relation',
                'write_ref':session['write_ref'], 'fact':{'field':'length', 'kind':'stated_preference',
                'value':'detailed', 'effective_at':(written_at + timedelta(hours=2)).isoformat()},
                'basis':{'inline':{'id':'future-rule', 'rev':1, 'speaker':'u7', 'origin':'form',
                'at':written_at.isoformat(), 'modality':'text', 'text':'Позже отвечай подробнее'}}}, 'future-rule')
            self.assertEqual(future_rule.status_code,200,future_rule.text)
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE controlled_memory_clock.instant SET value=%s',
                           (written_at + timedelta(hours=3),))
            rule_snapshot = post('sessions/' + sid + '/recall', {'lookup':{'query':'detailed'},
                'purpose':'direct_answer', 'view':{'mode':'known',
                'known_at':(written_at + timedelta(hours=1)).isoformat()}})
            self.assertEqual(rule_snapshot.status_code,200,rule_snapshot.text)
            self.assertEqual([(hit['record_id'],hit['time']['status']) for hit in rule_snapshot.json()['hits']],
                             [(future_rule.json()['record_id'],'planned')])
            review_clock = written_at + timedelta(hours=3)
            review_at = review_clock + timedelta(seconds=30)
            review = post('sessions/' + sid + '/commands', {'op':'remember', 'area':'relation',
                'write_ref':session['write_ref'], 'fact':{'field':'address', 'kind':'stated_preference',
                'value':'вы', 'review_after':review_at.isoformat()},
                'basis':{'inline':{'id':'review-rule', 'rev':1, 'speaker':'u7', 'origin':'form',
                'at':review_clock.isoformat(), 'modality':'text', 'text':'Обращайся на вы'}}}, 'review-rule')
            self.assertEqual(review.status_code,200,review.text)
            req = {'purpose':'direct_answer','turn_id':'review-turn',
                   'budget':{'tokens':2048,'encoding':'o200k_base'}}
            before_review = post('sessions/' + sid + '/context',req)
            self.assertEqual(before_review.status_code,200,before_review.text)
            def block(response):
                return next(item for item in response.json()['blocks'] if item.get('record_id') == review.json()['record_id'])
            self.assertEqual((block(before_review)['time']['status'],block(before_review)['use']),
                             ('active','apply_silently'))
            review_inputs = post('sessions/' + sid + '/turn-inputs', {'turn_id': 'review-turn',
                'packet_id': before_review.json()['packet_id']})
            self.assertEqual(review_inputs.status_code, 200, review_inputs.text)
            self.assertIn(('address', 'вы', 'apply_silently'),
                          [(item['field'], item['value'], item['use']) for item in review_inputs.json()['inputs']])
            self.assertEqual(datetime.fromisoformat(before_review.json()['expires_at']),review_at)
            with psycopg.connect(dsn) as db:
                db.execute('UPDATE controlled_memory_clock.instant SET value=%s',(review_at,))
            stale = post('sessions/' + sid + '/context',req | {'anchor_packet_id':before_review.json()['packet_id']})
            self.assertEqual((stale.status_code,stale.json().get('code')),(409,'stale_context'))
            after_review = post('sessions/' + sid + '/context',req)
            self.assertEqual(after_review.status_code,200,after_review.text)
            self.assertEqual((block(after_review)['time']['status'],block(after_review)['use']),
                             ('needs_check','apply_silently'))
            allowed = post('sessions/' + sid + '/context',req | {'purpose':'initiative'})
            self.assertEqual(allowed.status_code,200,allowed.text)
            self.assertEqual((block(allowed)['time']['status'],block(allowed)['use']),('needs_check','may_ask'))
            historical_review = post('sessions/' + sid + '/context',req | {'view':{'mode':'known',
                'known_at':review_at.isoformat()}})
            self.assertEqual(historical_review.status_code,200,historical_review.text)
            self.assertEqual(block(historical_review)['time']['status'],'needs_check')
            denied = post('sessions/' + sid + '/commands', {'op':'set_mention','area':'relation',
                'if_version':review.json()['stamp']['version'],'record_id':review.json()['record_id'],
                'initiative':'deny'},'deny-review-initiative')
            self.assertEqual(denied.status_code,200,denied.text)
            initiative = post('sessions/' + sid + '/context',req | {'purpose':'initiative'})
            self.assertEqual(initiative.status_code,200,initiative.text)
            self.assertNotIn('Обращайся на вы',initiative.json()['rendered'])
        finally:
            with psycopg.connect(dsn) as db:
                for table, column in (('memory_event_revisions', 'recorded_at'),
                                      ('memory_records', 'created_at'), ('memory_record_revisions', 'revised_at'),
                                      ('memory_commit_ledger', 'staged_at')):
                    db.execute(f'ALTER TABLE {table} ALTER COLUMN {column} SET DEFAULT pg_catalog.clock_timestamp()')
                db.execute('DROP SCHEMA controlled_memory_clock CASCADE')

    def test_day_precision_across_dst_via_http(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        token = 'time-dst-http'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'memory.write_explicit', 'memory.search'],
                'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + token}
        def post(path, body, key=None):
            return client.post('/v1/' + path, json=body,
                headers=headers | ({'Idempotency-Key': key} if key else {}))
        response = post('sessions', {'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira',
            'channel': 'web', 'audience': 'private'}}, 'open')
        self.assertEqual(response.status_code, 200, response.text)
        opened = response.json()
        sid, now = opened['session_id'], datetime.now(timezone.utc).isoformat()
        for key, day in [('spring', '2027-03-28'), ('autumn', '2027-10-31')]:
            body = {'op': 'remember', 'area': 'relation', 'write_ref': opened['write_ref'],
                'fact': {'field': key, 'kind': 'reported_plan', 'value': key + 'meeting', 'outcome': 'planned',
                         'when': {'precision': 'day', 'date': day, 'zone': 'Europe/Berlin'}},
                'basis': {'inline': {'id': key, 'rev': 1, 'speaker': 'u7', 'origin': 'form', 'at': now,
                                     'modality': 'text', 'text': key + 'meeting'}}}
            saved = post('sessions/' + sid + '/commands', body, key)
            self.assertEqual(saved.status_code, 200, saved.text)
        def assert_at(key, at, expected):
            response = post('sessions/' + sid + '/recall', {'lookup': {'query': key + 'meeting'},
                'purpose': 'direct_answer', 'view': {'mode': 'at', 'valid_at': at}})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(bool(response.json()['hits']), expected, (key, at, response.text))
        for at, expected in [('2027-03-27T22:59:59Z', False), ('2027-03-27T23:00:00Z', True),
                             ('2027-03-28T21:59:59Z', True), ('2027-03-28T22:00:00Z', False)]:
            assert_at('spring', at, expected)
        for at, expected in [('2027-10-30T21:59:59Z', False), ('2027-10-30T22:00:00Z', True),
                             ('2027-10-31T00:30:00Z', True), ('2027-10-31T01:30:00Z', True),
                             ('2027-10-31T22:59:59Z', True), ('2027-10-31T23:00:00Z', False)]:
            assert_at('autumn', at, expected)

    def test_unresolved_after_event_is_stored_but_not_applied(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        token = 'time-unresolved'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id': token, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                'principal': 'backend', 'permissions': ['session.open', 'memory.write_explicit', 'memory.search',
                'memory.context', 'context.read', 'owner.manage', 'owner.read'], 'tenants': ['studio']}})
            register_contact(db, {'app_id': token, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u7'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn}):
            client = TestClient(create_app())
        headers = {'Authorization': 'Bearer ' + token}
        def post(path, body, key=None):
            return client.post('/v1/' + path, json=body,
                headers=headers | ({'Idempotency-Key': key} if key else {}))
        opened = post('sessions', {'client_session': 'chat', 'select': {'user': 'u7', 'persona': 'mira',
            'channel': 'web', 'audience': 'private'}}, 'open').json()
        sid, now = opened['session_id'], datetime.now(timezone.utc).isoformat()
        body = {'op': 'remember', 'area': 'relation', 'write_ref': opened['write_ref'],
            'fact': {'field': 'length', 'kind': 'stated_preference', 'value': 'short',
                     'when': {'precision': 'after_event'}},
            'basis': {'inline': {'id': 'after-unknown', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                                 'at': now, 'modality': 'text', 'text': 'После события отвечай кратко'}}}
        added = post('sessions/' + sid + '/commands', body, 'add')
        self.assertEqual(added.status_code, 200, added.text)
        owner = client.get('/v1/sessions/' + sid + '/records', headers=headers)
        self.assertEqual(owner.status_code, 200, owner.text)
        self.assertEqual(owner.json()['items'][0]['fact']['when'], {'precision': 'after_event'})
        packet = {'purpose': 'direct_answer', 'budget': {'tokens': 1024, 'encoding': 'o200k_base'}}
        for view in (None, {'mode': 'at', 'valid_at': now}):
            response = post('sessions/' + sid + '/context', packet | ({'view': view} if view else {}))
            self.assertEqual(response.status_code, 503, response.text)
        unknown = post('sessions/' + sid + '/recall', {'lookup': {'query': 'кратко'}, 'purpose': 'direct_answer',
            'view': {'mode': 'at', 'valid_at': now}})
        self.assertEqual(unknown.status_code, 200, unknown.text)
        self.assertEqual(unknown.json()['hits'], [])
        unsupported = body | {'fact': body['fact'] | {'when': {'precision': 'after_event',
            'trigger': {'authority': 'service', 'id': 'future-source', 'rev': 1}}}}
        self.assertEqual(post('sessions/' + sid + '/commands', unsupported, 'trigger').status_code, 403)
        revised = {'op': 'revise', 'area': 'relation', 'record_id': added.json()['record_id'],
            'if_version': added.json()['stamp']['version'], 'write_ref': opened['write_ref'],
            'fact': {'field': 'length', 'kind': 'stated_preference', 'value': 'short'},
            'basis': {'inline': {'id': 'after-confirmed', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                                 'at': now, 'modality': 'text', 'text': 'Теперь отвечай кратко'}}}
        fixed = post('sessions/' + sid + '/commands', revised, 'fixed')
        self.assertEqual(fixed.status_code, 200, fixed.text)
        response = post('sessions/' + sid + '/context', packet)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(any(block['use'] == 'apply_silently' for block in response.json()['blocks']))
        until = datetime.now(timezone.utc) + timedelta(seconds=6)
        expiring = revised | {'if_version': fixed.json()['stamp']['version'],
            'fact': revised['fact'] | {'effective_until': until.isoformat()},
            'basis': {'inline': {'id': 'until-clock', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                'at': now, 'modality': 'text', 'text': 'Временно отвечай кратко'}}}
        timed = post('sessions/' + sid + '/commands', expiring, 'expiring')
        self.assertEqual(timed.status_code, 200, timed.text)
        for index in range(2):
            another = body | {'fact': {'field': 'topic' + str(index), 'kind': 'stated_fact', 'value': 'value'},
                'basis': {'inline': {'id': 'other' + str(index), 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                                     'at': now, 'modality': 'text', 'text': 'Дополнительный факт'}}}
            response = post('sessions/' + sid + '/commands', another, 'other' + str(index))
            self.assertEqual(response.status_code, 200, response.text)
        future = body | {'fact': {'field': 'later', 'kind': 'stated_fact', 'value': 'future',
                                  'effective_at': until.isoformat()},
            'basis': {'inline': {'id': 'future', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                                 'at': now, 'modality': 'text', 'text': 'Будущий факт'}}}
        latest = post('sessions/' + sid + '/commands', future, 'future')
        self.assertEqual(latest.status_code, 200, latest.text)
        records_url = '/v1/sessions/' + sid + '/records'
        page = client.get(records_url, headers=headers, params={'limit': 1})
        self.assertEqual(page.status_code, 200, page.text)
        cursor = page.json()['next_cursor']
        self.assertIsNotNone(cursor)
        continuation = client.get(records_url, headers=headers, params={'limit': 1, 'cursor': cursor})
        self.assertEqual(continuation.status_code, 200, continuation.text)
        next_cursor = continuation.json()['next_cursor']
        self.assertIsNotNone(next_cursor)
        with psycopg.connect(dsn) as db:
            expirations = db.execute('''SELECT expires_at FROM memory_record_cursors
              WHERE cursor_id IN (%s,%s)''', (cursor, next_cursor)).fetchall()
            self.assertEqual(len(expirations), 2)
            self.assertEqual({entry[0] for entry in expirations}, {until})
        expiry_request = packet | {'turn_id': 'expiry-turn'}
        before = post('sessions/' + sid + '/context', expiry_request)
        self.assertEqual(before.status_code, 200, before.text)
        self.assertEqual(datetime.fromisoformat(before.json()['expires_at'].replace('Z', '+00:00')), until)
        self.assertTrue(any(block['use'] == 'apply_silently' for block in before.json()['blocks']))
        time.sleep(max(0, (until - datetime.now(timezone.utc)).total_seconds()) + .1)
        stale = post('sessions/' + sid + '/context', expiry_request | {'anchor_packet_id': before.json()['packet_id']})
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'stale_context'))
        stale_page = client.get(records_url, headers=headers, params={'limit': 1, 'cursor': cursor})
        self.assertEqual((stale_page.status_code, stale_page.json()['code']), (409, 'stale_context'))
        self.assertEqual(client.get(records_url, headers=headers,
                                    params={'limit': 1, 'cursor': next_cursor}).status_code, 409)
        current = client.get(records_url, headers=headers)
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual({item['fact']['field'] for item in current.json()['items']}, {'topic0', 'topic1', 'later'})
        after = post('sessions/' + sid + '/context', packet)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertEqual(after.json()['stamp']['version'], latest.json()['stamp']['version'])
        self.assertFalse(any(block['use'] == 'apply_silently' for block in after.json()['blocks']))
        def change_time(version, when, key):
            changed = revised | {'if_version':version,
                'fact':revised['fact'] | {'when':when},
                'basis':{'inline':{'id':key,'rev':1,'speaker':'u7','origin':'form',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'Уточнение времени'}}}
            response=post('sessions/'+sid+'/commands',changed,key)
            self.assertEqual(response.status_code,200,response.text)
            return response.json()['stamp']['version']
        version=change_time(latest.json()['stamp']['version'],{'precision':'unknown'},'unknown-clock')
        self.assertEqual(post('sessions/'+sid+'/context',packet).status_code,503)
        now_dt=datetime.now(timezone.utc)
        deadline=now_dt+timedelta(seconds=5)
        version=change_time(version,{'precision':'range','from':(now_dt-timedelta(seconds=1)).isoformat(),
                                    'before':deadline.isoformat()},'range-clock')
        request=packet | {'turn_id':'range-turn'}
        before=post('sessions/'+sid+'/context',request)
        self.assertEqual(before.status_code,200,before.text)
        self.assertTrue(any(b['use']=='apply_silently' for b in before.json()['blocks']))
        self.assertEqual(datetime.fromisoformat(before.json()['expires_at']),deadline)
        time.sleep(max(0,(deadline-datetime.now(timezone.utc)).total_seconds())+.1)
        self.assertEqual(post('sessions/'+sid+'/context',request |
            {'anchor_packet_id':before.json()['packet_id']}).status_code,409)
        after=post('sessions/'+sid+'/context',packet)
        self.assertEqual(after.status_code,200,after.text)
        self.assertFalse(any(b['use']=='apply_silently' for b in after.json()['blocks']))
        days=['MO','TU','WE','TH','FR','SA','SU']
        tomorrow=days[(datetime.now(timezone.utc).weekday()+1)%7]
        version=change_time(version,{'precision':'weekly','weekday':tomorrow,'zone':'UTC'},'weekly-tomorrow')
        after=post('sessions/'+sid+'/context',packet)
        self.assertEqual(after.status_code,200,after.text)
        self.assertFalse(any(b['use']=='apply_silently' for b in after.json()['blocks']))
        today=days[datetime.now(timezone.utc).weekday()]
        version=change_time(version,{'precision':'weekly','weekday':today,'zone':'UTC'},'weekly-today')
        after=post('sessions/'+sid+'/context',packet)
        self.assertEqual(after.status_code,200,after.text)
        self.assertTrue(any(b['use']=='apply_silently' for b in after.json()['blocks']))
        change_time(version,{'precision':'weekly','weekday':today,'zone':None},'weekly-no-zone')
        self.assertEqual(post('sessions/'+sid+'/context',packet).status_code,503)

    def test_subject_time_and_knowledge_time_respect_current_revocations(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db,'memory')
            for app in ('time-a','time-b'):
                register(db, {'app_id':app,'config_revision':1,'config':{'memory_mode':'standard'},
                    'tenants':['studio'],'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(),
                    'principal':'backend','permissions':['session.open','memory.write_explicit','memory.search','memory.context','context.read','owner.manage'],
                    'tenants':['studio']}})
                register_contact(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7',
                    'persona':'mira','relation':'pair','channel':'web','audience':'private',
                    'speakers':[{'role':'user','id':'u7'}]})
                register_contact(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7',
                    'persona':'mira','relation':'pair','channel':'web','audience':'private','scene':'story'})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        def post(app,path,body,key=None):
            headers={'Authorization':'Bearer '+app}
            if key:
                headers['Idempotency-Key']=key
            return client.post('/v1/'+path,json=body,headers=headers)
        def session(app):
            response=post(app,'sessions',{'client_session':'chat','select':{'user':'u7','persona':'mira',
                'channel':'web','audience':'private'}},'open')
            self.assertEqual(response.status_code,200,response.text)
            return response.json()
        one,other=session('time-a'),session('time-b')
        sid=one['session_id']
        now=datetime.now(timezone.utc).isoformat()
        when={'precision':'day','date':'2026-12-05','zone':'Asia/Novosibirsk'}
        basis=lambda ref,text: {'inline':{'id':ref,'rev':1,'speaker':'u7','origin':'form','at':now,
                                         'modality':'text','text':text}}
        remember={'op':'remember','area':'relation','write_ref':one['write_ref'],
                  'fact':{'field':'audition','kind':'reported_plan','value':'прослушивание запланировано',
                          'when':when,'outcome':'planned'},'basis':basis('plan','Прослушивание назначено на пятое')}
        saved=post('time-a','sessions/'+sid+'/commands',remember,'remember')
        self.assertEqual(saved.status_code,200,saved.text)
        with psycopg.connect(dsn) as db:
            prior=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        revise=remember | {'op':'revise','if_version':saved.json()['stamp']['version'],
            'record_id':saved.json()['record_id'],
            'fact':remember['fact'] | {'value':'прослушивание отменено','outcome':'cancelled'},
            'basis':basis('cancel','Прослушивание пятого отменено')}
        changed=post('time-a','sessions/'+sid+'/commands',revise,'revise')
        self.assertEqual(changed.status_code,200,changed.text)
        live_kind={'lookup':{'query':'прослушивание'},'purpose':'direct_answer',
                   'filters':{'kinds':['reported_plan']}}
        live=post('time-a','sessions/'+sid+'/recall',live_kind)
        self.assertEqual(live.status_code,200,live.text)
        self.assertEqual([(h['record_rev'],h['text']) for h in live.json()['hits']],
                         [(2,'прослушивание отменено')])
        live_ref=live_kind | {'lookup':{'by_refs':[changed.json()['source']]}}
        self.assertEqual(post('time-a','sessions/'+sid+'/recall',live_ref).json()['hits'][0]['record_rev'],2)
        wrong_kind=live_kind | {'filters':{'kinds':['stated_fact']}}
        self.assertEqual(post('time-a','sessions/'+sid+'/recall',wrong_kind).json()['hits'],[])
        self.assertEqual(post('time-b','sessions/'+other['session_id']+'/recall',live_kind).json()['hits'],[])
        with patch('services.memory.vector_search.semantic_references',return_value=[changed.json()['source']]):
            semantic=post('time-a','sessions/'+sid+'/recall',live_kind | {'lookup':{'query':'вокальный конкурс'}})
            self.assertEqual(semantic.status_code,200,semantic.text)
            self.assertEqual([(h['record_rev'],h['text']) for h in semantic.json()['hits']],
                             [(2,'прослушивание отменено')])
            self.assertEqual(post('time-b','sessions/'+other['session_id']+'/recall',
                live_kind | {'lookup':{'query':'вокальный конкурс'}}).json()['hits'],[])
        change_body={'purpose':'direct_answer','query':'прослушивание','turn_id':'changes-turn',
                     'view':{'mode':'changes','since_version':saved.json()['stamp']['version']},
                     'budget':{'tokens':1000,'encoding':'o200k_base'}}
        change_packet=post('time-a','sessions/'+sid+'/context',change_body)
        self.assertEqual(change_packet.status_code,200,change_packet.text)
        self.assertIn('прослушивание отменено',change_packet.json()['rendered'])
        self.assertNotIn('прослушивание запланировано',change_packet.json()['rendered'])
        self.assertEqual(change_packet.json()['blocks'][0]['time']['status'],'cancelled')
        present=post('time-a','sessions/'+sid+'/context',change_body |
                     {'already_present':[changed.json()['source']]})
        self.assertEqual(present.status_code,200,present.text)
        self.assertIn('прослушивание отменено',present.json()['rendered'])
        small=post('time-a','sessions/'+sid+'/context',change_body |
                   {'budget':{'tokens':1,'encoding':'o200k_base'}})
        self.assertEqual((small.status_code,small.json()['code']),(422,'budget_too_small'))
        inputs=post('time-a','sessions/'+sid+'/turn-inputs',
                    {'packet_id':change_packet.json()['packet_id'],'turn_id':'changes-turn'})
        self.assertEqual(inputs.status_code,200,inputs.text)
        self.assertEqual(inputs.json()['inputs'][0]['value'],'прослушивание отменено')
        resumed=post('time-a','sessions/'+sid+'/context',change_body |
                     {'anchor_packet_id':change_packet.json()['packet_id']})
        self.assertEqual(resumed.status_code,200,resumed.text)
        self.assertEqual(resumed.json()['clock']['as_of'],change_packet.json()['clock']['as_of'])
        foreign=post('time-b','sessions/'+other['session_id']+'/context',change_body |
                     {'anchor_packet_id':change_packet.json()['packet_id']})
        self.assertEqual(foreign.status_code,409,foreign.text)
        request={'lookup':{'query':'прослушивание'},'purpose':'direct_answer','view':{'mode':'between',
                 'from':'2026-12-04T17:00:00Z','before':'2026-12-05T17:00:00Z'}}
        def recall(app,s,body): return post(app,'sessions/'+s+'/recall',body)
        current=recall('time-a',sid,request)
        self.assertEqual(current.status_code,200,current.text)
        self.assertEqual([(h['record_rev'],h['time']['status'],h['text']) for h in current.json()['hits']],
                         [(2,'cancelled','прослушивание отменено')])
        old=request | {'view':request['view'] | {'known_at':prior}}
        previous=recall('time-a',sid,old)
        self.assertEqual(previous.status_code,200,previous.text)
        reference=datetime.fromisoformat(previous.json()['clock']['as_of'])
        expected_status='outcome_unknown' if reference >= datetime.fromisoformat('2026-12-05T17:00:00+00:00') else 'planned'
        self.assertEqual([(h['record_rev'],h['time']['status']) for h in previous.json()['hits']],[(1,expected_status)])
        context_body={'purpose':'direct_answer','query':'прослушивание','view':old['view'],
                      'turn_id':'historic-turn','budget':{'tokens':1000,'encoding':'o200k_base'}}
        packet=post('time-a','sessions/'+sid+'/context',context_body)
        self.assertEqual(packet.status_code,200,packet.text)
        self.assertIn('прослушивание запланировано',packet.json()['rendered'])
        self.assertNotIn('прослушивание отменено',packet.json()['rendered'])
        self.assertEqual(packet.json()['blocks'][0]['use'],'on_request')
        self.assertIn('Исторические сведения',packet.json()['instructions'])
        inputs=post('time-a','sessions/'+sid+'/turn-inputs',
                    {'packet_id':packet.json()['packet_id'],'turn_id':'historic-turn'})
        self.assertEqual(inputs.status_code,200,inputs.text)
        self.assertEqual(inputs.json()['inputs'][0]['value'],'прослушивание запланировано')
        continuation=post('time-a','sessions/'+sid+'/context',context_body |
                          {'anchor_packet_id':packet.json()['packet_id']})
        self.assertEqual(continuation.status_code,200,continuation.text)
        self.assertEqual(continuation.json()['clock']['as_of'],packet.json()['clock']['as_of'])
        altered=context_body | {'anchor_packet_id':packet.json()['packet_id'],
                                'view':context_body['view'] | {'known_at':now}}
        self.assertEqual(post('time-a','sessions/'+sid+'/context',altered).status_code,409)
        self.assertEqual(post('time-b','sessions/'+other['session_id']+'/turn-inputs',
                    {'packet_id':packet.json()['packet_id'],'turn_id':'historic-turn'}).status_code,409)
        at=request | {'view':{'mode':'at','valid_at':'2026-12-05T05:00:00Z'}}
        self.assertEqual(recall('time-a',sid,at).json()['hits'][0]['time']['status'],'cancelled')
        outside=request | {'view':{'mode':'at','valid_at':'2026-12-05T17:00:00Z'}}
        self.assertEqual(recall('time-a',sid,outside).json()['hits'],[])
        self.assertEqual(recall('time-b',other['session_id'],request).json()['hits'],[])
        ref=changed.json()['source']
        byref=request | {'lookup':{'by_refs':[ref]}}
        self.assertEqual(recall('time-a',sid,byref).json()['hits'][0]['record_rev'],2)
        self.assertEqual(recall('time-a',sid,request | {'filters':{'kinds':['stated_fact']}}).json()['hits'],[])
        forget={'op':'forget','area':'relation','if_version':changed.json()['stamp']['version'],
                'target':{'record_id':saved.json()['record_id']}}
        deleted=post('time-a','sessions/'+sid+'/commands',forget,'forget')
        self.assertEqual(deleted.status_code,200,deleted.text)
        self.assertEqual(post('time-a','sessions/'+sid+'/recall',live_kind).json()['hits'],[])
        self.assertEqual(post('time-a','sessions/'+sid+'/turn-inputs',
            {'packet_id':change_packet.json()['packet_id'],'turn_id':'changes-turn'}).status_code,409)
        after_changes=post('time-a','sessions/'+sid+'/context',change_body)
        self.assertEqual(after_changes.status_code,200,after_changes.text)
        self.assertNotIn('прослушивание отменено',after_changes.json()['rendered'])
        self.assertEqual(post('time-a','sessions/'+sid+'/turn-inputs',
                    {'packet_id':packet.json()['packet_id'],'turn_id':'historic-turn'}).status_code,409)
        self.assertNotIn('прослушивание запланировано',post('time-a','sessions/'+sid+'/context',context_body).json()['rendered'])
        self.assertEqual(recall('time-a',sid,old).json()['hits'],[])
        self.assertEqual(recall('time-a',sid,request).json()['hits'],[])
        timeless=remember | {'fact':{'field':'job','kind':'stated_fact','value':'архивист'},
                             'basis':basis('job','Я архивист')}
        timeless_saved=post('time-a','sessions/'+sid+'/commands',timeless,'job')
        self.assertEqual(timeless_saved.status_code,200,timeless_saved.text)
        lookup={'lookup':{'query':'архивист'},'purpose':'direct_answer',
                'view':{'mode':'at','valid_at':'2020-01-01T00:00:00Z'}}
        self.assertEqual(recall('time-a',sid,lookup).json()['hits'],[])
        lookup['view']['valid_at']=now
        self.assertEqual(len(recall('time-a',sid,lookup).json()['hits']),1)
        lookup['view']['valid_at']='2999-01-01T00:00:00Z'
        self.assertEqual(recall('time-a',sid,lookup).json()['hits'],[])
        barrier=timeless_saved.json()['stamp']['version']
        changes=[]
        for number in range(3):
            body=remember | {'fact':{'field':'hobby'+str(number),'kind':'stated_fact',
                                      'value':'увлечение '+str(number)},
                             'basis':basis('hobby'+str(number),'Моё увлечение '+str(number))}
            added=post('time-a','sessions/'+sid+'/commands',body,'hobby'+str(number))
            self.assertEqual(added.status_code,200,added.text)
            changes.append(added.json())
        changes_request={'lookup':{'query':'увлечение'},'purpose':'direct_answer','turn_id':'changes-paged','limit':1,
                         'view':{'mode':'changes','since_version':barrier}}
        page1=recall('time-a',sid,changes_request)
        self.assertEqual(page1.status_code,200,page1.text)
        self.assertEqual(page1.json()['hits'][0]['record_id'],changes[0]['record_id'])
        cursor=page1.json()['next_cursor']
        self.assertIsNotNone(cursor)
        next_request=changes_request | {'view':changes_request['view'] | {'cursor':cursor}}
        page2=recall('time-a',sid,next_request)
        self.assertEqual(page2.status_code,200,page2.text)
        self.assertEqual(page2.json()['hits'][0]['record_id'],changes[1]['record_id'])
        self.assertEqual(page1.json()['clock']['as_of'],page2.json()['clock']['as_of'])
        context_page={'query':'увлечение','purpose':'direct_answer','turn_id':'changes-paged',
                      'view':next_request['view'],'budget':{'tokens':1500,'encoding':'o200k_base'}}
        packet_page=post('time-a','sessions/'+sid+'/context',context_page)
        self.assertEqual(packet_page.status_code,200,packet_page.text)
        self.assertEqual(packet_page.json()['clock']['as_of'],page1.json()['clock']['as_of'])
        self.assertEqual([b['record_id'] for b in packet_page.json()['blocks']],
                         [changes[1]['record_id'],changes[2]['record_id']])
        continuation=post('time-a','sessions/'+sid+'/context',context_page |
                          {'anchor_packet_id':packet_page.json()['packet_id']})
        self.assertEqual(continuation.status_code,200,continuation.text)
        page3=recall('time-a',sid,changes_request | {'view':changes_request['view'] | {'cursor':page2.json()['next_cursor']}})
        self.assertEqual(page3.json()['hits'][0]['record_id'],changes[2]['record_id'])
        self.assertIsNone(page3.json()['next_cursor'])
        self.assertEqual(recall('time-a',sid,next_request | {'lookup':{'query':'архивист'}}).json()['code'],'stale_context')
        foreign=next_request | {'view':next_request['view'] | {'since_version':0}}
        self.assertEqual(recall('time-b',other['session_id'],foreign).json()['code'],'stale_context')
        with psycopg.connect(dsn) as db:
            db.execute("DELETE FROM memory_scope_grants WHERE app_id='time-a' AND scene_key='story'")
            register_contact(db, {'app_id':'time-a','tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'pair','channel':'web','audience':'private','scene':'story'})
        self.assertEqual(recall('time-a',sid,next_request).json()['code'],'stale_context')
        fresh_cursor=recall('time-a',sid,changes_request).json()['next_cursor']
        with psycopg.connect(dsn) as db:
            db.execute("UPDATE memory_changes_cursors SET as_of=clock_timestamp()-interval '2 minutes', "
                       "expires_at=clock_timestamp()-interval '1 minute' WHERE cursor_id=%s",(fresh_cursor,))
        expired_request=changes_request | {'view':changes_request['view'] | {'cursor':fresh_cursor}}
        self.assertEqual(recall('time-a',sid,expired_request).json()['code'],'stale_context')
        cursor=recall('time-a',sid,changes_request).json()['next_cursor']
        next_request=changes_request | {'view':changes_request['view'] | {'cursor':cursor}}
        revoked=post('time-a','sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':changes[-1]['stamp']['version'],'target':{'record_id':changes[0]['record_id']}},'forget-hobby')
        self.assertEqual(revoked.status_code,200,revoked.text)
        self.assertEqual(recall('time-a',sid,next_request).json()['code'],'stale_context')
        fresh=recall('time-a',sid,changes_request)
        self.assertEqual(fresh.json()['hits'][0]['record_id'],changes[1]['record_id'])
        bulk_barrier=revoked.json()['stamp']['version']
        bulk=[]
        for n in range(129):
            row=remember | {'fact':{'field':'bulk'+str(n),'kind':'stated_fact','value':'коллекция '+str(n)},
                            'basis':basis('bulk'+str(n),'Коллекция номер '+str(n))}
            created=post('time-a','sessions/'+sid+'/commands',row,'bulk'+str(n))
            self.assertEqual(created.status_code,200,created.text)
            bulk.append(created.json())
        revised=post('time-a','sessions/'+sid+'/commands',remember | {'op':'revise',
            'if_version':bulk[-1]['stamp']['version'],'record_id':bulk[0]['record_id'],
            'fact':{'field':'bulk0','kind':'stated_fact','value':'коллекция исправлена'},
            'basis':basis('bulk-corrected','Коллекция исправлена')},'bulk-corrected')
        self.assertEqual(revised.status_code,200,revised.text)
        bulk_request={'purpose':'direct_answer','query':'коллекция','turn_id':'bulk-turn',
                      'view':{'mode':'changes','since_version':bulk_barrier},
                      'budget':{'tokens':8192,'encoding':'o200k_base'}}
        bulk_packet=post('time-a','sessions/'+sid+'/context',bulk_request)
        self.assertEqual(bulk_packet.status_code,200,bulk_packet.text)
        self.assertIn('коллекция исправлена',bulk_packet.json()['rendered'])
        self.assertEqual(bulk_packet.json()['blocks'][0]['record_id'],bulk[0]['record_id'])
        self.assertLessEqual(len(bulk_packet.json()['blocks']),128)
        bulk_inputs=post('time-a','sessions/'+sid+'/turn-inputs',
            {'packet_id':bulk_packet.json()['packet_id'],'turn_id':'bulk-turn'})
        self.assertEqual(bulk_inputs.status_code,200,bulk_inputs.text)
        self.assertEqual(bulk_inputs.json()['inputs'][0]['value'],'коллекция исправлена')
