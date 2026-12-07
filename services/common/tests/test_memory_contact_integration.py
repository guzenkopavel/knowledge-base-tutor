from datetime import datetime, timedelta, timezone
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ContactIntegrationTest(unittest.TestCase):
    def test_previous_contact_precedes_start_of_current_turn(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        token = 'contact-turn-boundary'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id':token,'config_revision':1,'config':{'memory_mode':'standard'},
                'tenants':['studio'],'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),
                'principal':'backend','permissions':['session.open','event.write','memory.search','memory.context','memory.write_explicit',
                'owner.manage'],'tenants':['studio']}})
            register_contact(db, {'app_id':token,'tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'pair','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u7'}]})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        headers = {'Authorization':'Bearer '+token}
        def post(path, body, key=None):
            return client.post('/v1/'+path,json=body,headers=headers | ({'Idempotency-Key':key} if key else {}))
        opened = post('sessions',{'client_session':'chat','select':{'user':'u7','persona':'mira',
            'channel':'web','audience':'private'}},'open').json()
        sid = opened['session_id']
        write = {'write_ref':opened['write_ref'],'policy_epoch':opened['stamp']['policy_epoch'],
                 'branch_rev':opened['stamp']['branch_rev']}
        now = datetime.now(timezone.utc)
        def append(name, turn, at):
            event = {'meta':{'event_id':name,'source_id':name,'source_rev':1,'turn_id':turn,
                'role':'user','speaker':'u7','origin':'conversation','at':at.isoformat(),'modality':'text'},
                'data':{'kind':'message','stage':'final_input','text':name}}
            result = post('sessions/'+sid+'/events',write | {'event':event},name)
            self.assertEqual(result.status_code,200,result.text)
            return result.json()
        earlier = now - timedelta(minutes=3)
        current = now - timedelta(minutes=2)
        later = now - timedelta(minutes=1)
        old = append('earlier','old-turn',earlier)
        current_source = append('current','current-turn',current)
        last = append('later','later-turn',later)
        def recall(turn, view=None):
            body = {'lookup':{'query':'earlier'},'purpose':'direct_answer','turn_id':turn}
            if view:
                body['view'] = view
            response = post('sessions/'+sid+'/recall',body)
            self.assertEqual(response.status_code,200,response.text)
            return response.json()['clock']['previous_contact_at']
        self.assertEqual(datetime.fromisoformat(recall('current-turn')),earlier)
        self.assertEqual(datetime.fromisoformat(recall('new-turn')),later)
        with psycopg.connect(dsn) as db:
            known = db.execute('SELECT clock_timestamp()').fetchone()[0]
        self.assertEqual(datetime.fromisoformat(recall('current-turn',{'mode':'known','known_at':known.isoformat()})),earlier)
        packet = post('sessions/'+sid+'/context',{'purpose':'direct_answer','turn_id':'current-turn',
            'budget':{'tokens':1024,'encoding':'o200k_base'}})
        self.assertEqual(packet.status_code,200,packet.text)
        self.assertEqual(datetime.fromisoformat(packet.json()['clock']['previous_contact_at']),earlier)
        forgotten = post('sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':last['stamp']['version'],'target':{'source':old['source']}},'forget')
        self.assertEqual(forgotten.status_code,200,forgotten.text)
        self.assertIsNone(recall('current-turn'))
        saved = post('sessions/'+sid+'/commands',{'op':'remember','area':'relation',
            'write_ref':opened['write_ref'],'fact':{'field':'current-topic','kind':'stated_fact','value':'current'},
            'basis':{'refs':[current_source['source']]}},'remember-current')
        self.assertEqual(saved.status_code,200,saved.text)
        denied = post('sessions/'+sid+'/commands',{'op':'set_mention','area':'relation',
            'if_version':saved.json()['stamp']['version'],'record_id':saved.json()['record_id'],
            'initiative':'deny'},'deny-current')
        self.assertEqual(denied.status_code,200,denied.text)
        restricted = post('sessions/'+sid+'/recall',{'lookup':{'query':'earlier'},
            'purpose':'initiative','turn_id':'current-turn'})
        self.assertEqual(restricted.status_code,200,restricted.text)
        self.assertIsNone(restricted.json()['clock']['previous_contact_at'])
        forgotten_current = post('sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':denied.json()['stamp']['version'],'target':{'source':current_source['source']}},'forget-current')
        self.assertEqual(forgotten_current.status_code,200,forgotten_current.text)
        self.assertIsNone(recall('current-turn'))

    def test_previous_contact_obeys_delivery_time_scope_and_revocation(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for name in ('contact-a', 'contact-b'):
                register(db, {'app_id': name, 'config_revision': 1, 'config': {'memory_mode': 'standard'},
                    'tenants': ['studio'], 'credential': {'sha256': hashlib.sha256(name.encode()).hexdigest(),
                        'principal': 'backend', 'permissions': ['session.open','event.write','memory.search',
                            'memory.context','owner.manage'], 'tenants': ['studio']}})
                register_contact(db, {'app_id': name, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                    'persona': 'mira', 'relation': 'pair', 'channel': 'web', 'audience': 'private',
                    'speakers': [{'role':'user','id':'u7'}, {'role':'persona','id':'mira'},
                                 {'role':'agent','id':'app'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        def post(app,path,body,key=None):
            return client.post('/v1/'+path,json=body,headers={'Authorization':'Bearer '+app} |
                               ({'Idempotency-Key':key} if key else {}))
        def session(app):
            result = post(app,'sessions',{'client_session':'chat','select':{'user':'u7','persona':'mira',
                'channel':'web','audience':'private'}},'open')
            self.assertEqual(result.status_code,200,result.text)
            return result.json()
        first,second = session('contact-a'),session('contact-b')
        sid = first['session_id']
        base = {'write_ref':first['write_ref'],'policy_epoch':first['stamp']['policy_epoch'],
                'branch_rev':first['stamp']['branch_rev']}
        now = datetime.now(timezone.utc)
        old = now - timedelta(minutes=3)
        generated_at = now - timedelta(minutes=2)
        delivered_at = now - timedelta(minutes=1)
        current_at = now - timedelta(seconds=5)
        def append(name,turn,role,speaker,at,data):
            result = post('contact-a','sessions/'+sid+'/events',base | {'event':{'meta':{'event_id':name,
                'source_id':name,'source_rev':1,'turn_id':turn,'role':role,'speaker':speaker,
                'origin':'conversation','at':at.isoformat(),'modality':'text'},'data':data}},name)
            self.assertEqual(result.status_code,200,result.text)
            return result.json()
        incoming = append('old','t-old','user','u7',old,
                          {'kind':'message','stage':'final_input','text':'Привет'})
        generated = append('answer','t-old','persona','mira',generated_at,
                           {'kind':'message','stage':'generated','text':'Здравствуйте'})
        with psycopg.connect(dsn) as db:
            before_delivery = db.execute('SELECT clock_timestamp()').fetchone()[0]
        delivery = append('delivery','t-old','agent','app',delivered_at,
                          {'kind':'delivery','target':generated['source'],'confirmed':'shown','prefix_chars':5})
        current = append('current','t-current','user','u7',current_at,
                         {'kind':'message','stage':'final_input','text':'Новый вопрос'})
        def recall(app,session_id,view=None,turn='t-current'):
            body = {'lookup':{'query':'привет'},'purpose':'direct_answer','turn_id':turn}
            if view:
                body['view'] = view
            result = post(app,'sessions/'+session_id+'/recall',body)
            self.assertEqual(result.status_code,200,result.text)
            return result.json()['clock']['previous_contact_at']
        self.assertEqual(datetime.fromisoformat(recall('contact-a',sid)),delivered_at)
        self.assertIsNone(recall('contact-b',second['session_id']))
        self.assertEqual(datetime.fromisoformat(recall('contact-a',sid,
            {'mode':'known','known_at':before_delivery.isoformat()})),old)
        self.assertEqual(datetime.fromisoformat(recall('contact-a',sid,
            {'mode':'at','valid_at':generated_at.isoformat()})),old)
        self.assertEqual(datetime.fromisoformat(recall('contact-a',sid,{'mode':'between',
            'from':(old-timedelta(seconds=1)).isoformat(),'before':delivered_at.isoformat()})),old)
        self.assertEqual(datetime.fromisoformat(recall('contact-a',sid,turn='another-turn')),current_at)
        without_turn = post('contact-a','sessions/'+sid+'/recall',
                            {'lookup':{'query':'привет'},'purpose':'direct_answer'})
        self.assertIsNone(without_turn.json()['clock']['previous_contact_at'])
        context = post('contact-a','sessions/'+sid+'/context',{'purpose':'direct_answer','turn_id':'t-current',
            'budget':{'tokens':1024,'encoding':'o200k_base'}})
        self.assertEqual(context.status_code,200,context.text)
        self.assertEqual(datetime.fromisoformat(context.json()['clock']['previous_contact_at']),delivered_at)
        self.assertIn(delivered_at.isoformat(),context.json()['instructions'])
        self.assertIn('История контактов может быть неполной',context.json()['instructions'])
        forgotten = post('contact-a','sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':current['stamp']['version'],'target':{'source':generated['source']}},'forget')
        self.assertEqual(forgotten.status_code,200,forgotten.text)
        self.assertEqual(datetime.fromisoformat(recall('contact-a',sid)),old)
        forgotten = post('contact-a','sessions/'+sid+'/commands',{'op':'forget','area':'relation',
            'if_version':forgotten.json()['stamp']['version'],'target':{'source':incoming['source']}},'forget-old')
        self.assertEqual(forgotten.status_code,200,forgotten.text)
        self.assertIsNone(recall('contact-a',sid))
