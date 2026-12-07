"""Capture shares normal event deduplication and transactional authority."""
from datetime import datetime, timezone
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.gateway_capture import capture_inputs, capture_output
from services.memory.gateway_models import GatewayRequest
from services.memory.register_contact import register_contact
from services.memory.scope import ContactNotAuthorized


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class GatewayCaptureTest(unittest.TestCase):
    def test_selected_sources_deduplicate_with_direct_api_and_batch_rolls_back(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        app = 'gateway-capture'
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            register(db, {'app_id':app, 'config_revision':1, 'config':{'memory_mode':'standard'}, 'tenants':['studio'],
                'credential':{'sha256':hashlib.sha256(app.encode()).hexdigest(), 'principal':'backend',
                              'permissions':['session.open','event.write'], 'tenants':['studio']}})
            register_contact(db, {'app_id':app, 'tenant':'studio', 'principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'},{'role':'persona','id':'p'}]})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':dsn}):
            client = TestClient(create_app())
        identity = client.app.state.credential_registry.authenticate('Bearer '+app)
        headers = {'Authorization':'Bearer '+app}
        opened = client.post('/v1/sessions', headers=headers | {'Idempotency-Key':'open'},
            json={'client_session':'chat','select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
        self.assertEqual(opened.status_code, 200, opened.text)
        session = opened.json(); sid = session['session_id']
        now = datetime.now(timezone.utc).isoformat()
        def meta(name, speaker='u', role='user'):
            return {'event_id':'event-'+name,'turn_id':'turn','source_id':'source-'+name,'source_rev':1,
                    'speaker':speaker,'role':role,'origin':'conversation','at':now,'modality':'text'}
        direct_body = {'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                       'branch_rev':session['stamp']['branch_rev'], 'event':{'meta':meta('one'),
                       'data':{'kind':'message','stage':'final_input','text':'first'}}}
        direct = client.post('/v1/sessions/'+sid+'/events', headers=headers | {'Idempotency-Key':'direct'}, json=direct_body)
        self.assertEqual(direct.status_code, 200, direct.text)
        request = {'model':'chat','messages':[{'role':'system','content':'instructions'},
                   {'role':'user','content':'first'},{'role':'user','content':'second'},
                   {'role':'user','content':'not selected'}], 'memory':{'capture':'selected','inject':'off',
                   'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                   'branch_rev':session['stamp']['branch_rev'], 'inputs':[
                       {'index':1,'selected':True,'meta':meta('one')},
                       {'index':2,'selected':True,'meta':meta('two')},
                       {'index':3,'selected':False,'meta':meta('three')}],
                   'output':{'selected':True,'meta':meta('out','p','persona')}}}
        parsed = GatewayRequest.model_validate(request)
        with psycopg.connect(dsn) as db:
            receipts = capture_inputs(db, identity, sid, parsed, 'attempt',
                                      profile_baseline=(app,'studio','u',1,7))
            self.assertEqual([r['applied'] for r in receipts], ['already_present','accepted'])
            self.assertEqual(receipts[0]['source'], direct.json()['source'])
            result = capture_output(db, identity, sid, parsed, 'attempt', 'reply')
            self.assertEqual(result['seq'], 3)
            # Reusing an old direct event must not give it a newer causal
            # version; only the genuinely new captured revision receives it.
            self.assertIsNone(db.execute('SELECT owner_version FROM memory_source_profile_baselines WHERE source_id=%s',
                                         (receipts[0]['source']['id'],)).fetchone())
            self.assertEqual(db.execute('SELECT owner_version FROM memory_source_profile_baselines WHERE source_id=%s',
                                        (receipts[1]['source']['id'],)).fetchone(),(7,))
        with psycopg.connect(dsn) as db:
            rows = db.execute('''SELECT r.event->'data'->>'text',r.event->'data'->>'stage'
              FROM memory_event_sources s JOIN memory_event_revisions r ON
              (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
              (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
              WHERE s.app_id=%s ORDER BY s.seq''', (app,)).fetchall()
            self.assertEqual(rows, [('first','final_input'),('second','final_input'),('reply','generated')])
        broken = request | {'messages':request['messages'][:1] + [{'role':'user','content':'new'},
                         {'role':'user','content':'unauthorized'}], 'memory':request['memory'] | {
                         'inputs':[{'index':1,'selected':True,'meta':meta('new')},
                                   {'index':2,'selected':True,'meta':meta('bad','stranger')}],
                         'output':{'selected':False,'meta':meta('unused','p','persona')}}}
        with psycopg.connect(dsn) as db:
            with self.assertRaises(ContactNotAuthorized):
                capture_inputs(db, identity, sid, GatewayRequest.model_validate(broken), 'broken')
        with psycopg.connect(dsn) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memory_event_sources WHERE app_id=%s', (app,)).fetchone()[0], 3)
