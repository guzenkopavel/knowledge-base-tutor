"""Profile-backed Memory packets over real HTTP and isolated databases."""
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Barrier, Thread, local
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import requests
import uvicorn

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.memory.register_contact import register_contact
from services.memory.register_profile_notifier import register_notifier
from services.user_profile.register_projection import register_projection


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileContextIntegrationTest(unittest.TestCase):
    def test_profile_snapshot_and_revocation_through_network(self):
        import psycopg
        port = os.environ['TEST_PG_PORT']
        md = f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        pd = f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        app, memory_token, profile_token = 'profile-context', 'memory-context-token', 'profile-context-token'
        tenant_memory,tenant_profile='tenant-memory-token','tenant-profile-token'
        other, other_memory, other_profile = 'profile-context-other', 'other-memory-token', 'other-profile-token'
        def credential(token, permissions):
            return {'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'backend',
                    'tenants':['studio'],'permissions':permissions}
        with psycopg.connect(md) as db:
            migrate(db,'memory')
            register(db, {'app_id':app,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','profile_integration':True},
                'credential':credential(memory_token,['session.open','memory.context','context.read','memory.search','model.proxy','event.write',
                                                       'memory.write_explicit','owner.manage','product.dispatch'])})
            register_contact(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7','persona':'mira',
                'relation':'r1','channel':'web','audience':'private','speakers':[{'role':'user','id':'u7'}]})
            register(db, {'app_id':app,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','profile_integration':True},
                'credential':{'sha256':hashlib.sha256(b'profile-notifier-token').hexdigest(),
                              'principal':'profile-notifier','tenants':['studio'],'permissions':['profile.invalidate']}})
            register_notifier(db,{'app_id':app,'tenant':'studio','principal':'profile-notifier','user':'u7'})
            register(db, {'app_id':app,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','profile_integration':True},
                'credential':credential('profile-readonly-token',['session.open','memory.search'])})
            for persona,relation,channel in [('mira','r1','telegram'),('vera','r2','web')]:
                register_contact(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7',
                    'persona':persona,'relation':relation,'channel':channel,'audience':'private',
                    'speakers':[{'role':'user','id':'u7'}]})
            register(db, {'app_id':app,'config_revision':1,'tenants':['studio','second'],
                'config':{'memory_mode':'standard','profile_integration':True},
                'credential':credential(tenant_memory,['session.open','memory.context','memory.search']) | {'tenants':['second']}})
            register_contact(db, {'app_id':app,'tenant':'second','principal':'backend','user':'u7','persona':'mira',
                'relation':'r1','channel':'web','audience':'private','speakers':[{'role':'user','id':'u7'}]})
            register(db, {'app_id':other,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','profile_integration':True},
                'credential':credential(other_memory,['session.open','memory.context','context.read','memory.search',
                                                       'memory.write_explicit','owner.manage'])})
            register_contact(db, {'app_id':other,'tenant':'studio','principal':'backend','user':'u7','persona':'mira',
                'relation':'r1','channel':'web','audience':'private','speakers':[{'role':'user','id':'u7'}]})
        with psycopg.connect(pd) as db:
            migrate(db,'user-profile')
            register(db, {'app_id':app,'config_revision':1,'tenants':['studio'],'config':{},
                'credential':credential(profile_token,['profile.write','profile.manage','profile.project','profile.delegate'])})
            register_subject(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7'})
            register_projection(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7','persona':'mira',
                'relation':'r1','channel':'web','audience':'private','scene':None,'branch':'main','allow_initiative':False})
            for persona,relation,channel in [('mira','r1','telegram'),('vera','r2','web')]:
                register_projection(db, {'app_id':app,'tenant':'studio','principal':'backend','user':'u7',
                    'persona':persona,'relation':relation,'channel':channel,'audience':'private',
                    'scene':None,'branch':'main','allow_initiative':False})
            register(db, {'app_id':app,'config_revision':1,'tenants':['studio','second'],'config':{},
                'credential':credential(tenant_profile,['profile.write','profile.manage','profile.project']) | {'tenants':['second']}})
            register_subject(db, {'app_id':app,'tenant':'second','principal':'backend','user':'u7'})
            register_projection(db, {'app_id':app,'tenant':'second','principal':'backend','user':'u7','persona':'mira',
                'relation':'r1','channel':'web','audience':'private','scene':None,'branch':'main','allow_initiative':False})
            register(db, {'app_id':other,'config_revision':1,'tenants':['studio'],'config':{},
                'credential':credential(other_profile,['profile.write','profile.manage','profile.project','profile.delegate'])})
            register_subject(db, {'app_id':other,'tenant':'studio','principal':'backend','user':'u7'})
            register_projection(db, {'app_id':other,'tenant':'studio','principal':'backend','user':'u7','persona':'mira',
                'relation':'r1','channel':'web','audience':'private','scene':None,'branch':'main','allow_initiative':False})
        with patch.dict(os.environ, {'COMPANION_SERVICE':'user-profile','DATABASE_URL':pd}):
            profile_app = create_app()
        with patch.dict(os.environ, {'COMPANION_SERVICE':'memory','DATABASE_URL':md}):
            memory = TestClient(create_app())
        profile = TestClient(profile_app)
        hp = {'Authorization':'Bearer '+profile_token}
        hm = {'Authorization':'Bearer '+memory_token}
        added = profile.post('/v1/users/u7/claims', headers=hp | {'Idempotency-Key':'add'}, json={
            'expected_profile_version':0,'input':{'fact':{'field':'human.length','value':'compact',
            'kind':'stated_preference'},'basis':{'type':'setting','form_id':'f'}}})
        self.assertEqual(added.status_code,201,added.text)
        other_added = profile.post('/v1/users/u7/claims', headers={'Authorization':'Bearer '+other_profile,
            'Idempotency-Key':'add'}, json={'expected_profile_version':0,'input':{'fact':{'field':'human.length',
            'value':'detailed','kind':'stated_preference'},'basis':{'type':'setting','form_id':'f'}}})
        self.assertEqual(other_added.status_code,201,other_added.text)
        tenant_added=profile.post('/v1/users/u7/claims',headers={'Authorization':'Bearer '+tenant_profile,
            'Idempotency-Key':'add'},json={'expected_profile_version':0,'input':{'fact':{'field':'human.length',
            'value':'detailed','kind':'stated_preference'},'basis':{'type':'setting','form_id':'f'}}})
        self.assertEqual(tenant_added.status_code,201,tenant_added.text)
        opened = memory.post('/v1/sessions', headers=hm | {'Idempotency-Key':'open'}, json={'client_session':'chat',
            'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}})
        self.assertEqual(opened.status_code,200,opened.text)
        from services.memory.profile_intentions import stage
        from services.memory.sessions import IdempotencyConflict
        from services.memory.policies import VersionConflict
        memory_identity=memory.app.state.credential_registry.authenticate('Bearer '+memory_token)
        pending_command={'op':'revise','area':'profile','record_id':'c1','if_version':opened.json()['stamp']['version'],
                         'write_ref':opened.json()['write_ref'],
                         'fact':{'field':'human.length','kind':'stated_preference','value':'compact'},
                         'basis':{'refs':[{'authority':'service','id':'s1','rev':1}]}}
        with psycopg.connect(md) as db:
            first=stage(db,memory_identity,opened.json()['session_id'],pending_command,'intent',owner_version=7,
                        owner_claim_id='c1',owner_revision=3,proof_ids=('proof1',))
        with psycopg.connect(md) as db:
            recovered=stage(db,memory_identity,opened.json()['session_id'],pending_command,'intent',owner_version=9,
                            owner_claim_id='c1',owner_revision=4,proof_ids=('proof2',))
            self.assertEqual(first,recovered)
            with self.assertRaises(IdempotencyConflict):
                stage(db,memory_identity,opened.json()['session_id'],pending_command | {
                    'fact':pending_command['fact'] | {'value':'detailed'}},'intent',owner_version=7)
            with self.assertRaises(VersionConflict):
                stage(db,memory_identity,opened.json()['session_id'],pending_command | {'if_version':999},
                      'new-intent',owner_version=7)
            stored=db.execute('''SELECT owner_version,owner_revision,proof_ids FROM memory_profile_delegation_intents
              WHERE app_id=%s AND client_key='intent' ''',(app,)).fetchone()
            self.assertEqual(stored,(7,3,['proof1']))
            db.execute('''UPDATE memory_profile_delegation_intents SET created_at=clock_timestamp()-interval '25 hours'
              WHERE app_id=%s AND client_key='intent' ''',(app,))
            aged=stage(db,memory_identity,opened.json()['session_id'],pending_command,'intent',owner_version=9)
            self.assertFalse(aged['reconciliation_required'])
            self.assertEqual(aged['owner_key'],first['owner_key'])
            db.execute("UPDATE memory_profile_delegation_intents SET owner_protocol='legacy' WHERE app_id=%s AND client_key='intent'",(app,))
            legacy=stage(db,memory_identity,opened.json()['session_id'],pending_command,'intent',owner_version=9)
            self.assertTrue(legacy['reconciliation_required'])
        url = '/v1/sessions/' + opened.json()['session_id']
        other_headers={'Authorization':'Bearer '+other_memory}
        other_open=memory.post('/v1/sessions',headers=other_headers | {'Idempotency-Key':'open'},json={
            'client_session':'chat','select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}})
        self.assertEqual(other_open.status_code,200,other_open.text)
        other_url='/v1/sessions/'+other_open.json()['session_id']
        other_identity=memory.app.state.credential_registry.authenticate('Bearer '+other_memory)
        with psycopg.connect(md) as db:
            isolated=stage(db,other_identity,other_open.json()['session_id'],pending_command | {
                'write_ref':other_open.json()['write_ref'],'if_version':other_open.json()['stamp']['version']},
                'intent',owner_version=11,owner_claim_id='c1',owner_revision=3,proof_ids=('proof1',))
            self.assertNotEqual(first['owner_key'],isolated['owner_key'])
            self.assertEqual(isolated['owner_version'],11)
        sock=socket.socket()
        sock.bind(('127.0.0.1',0))
        sock.listen(10)
        server=uvicorn.Server(uvicorn.Config(profile_app,log_level='error'))
        thread=Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.02)
            self.assertTrue(server.started)
            profile_url=f'http://127.0.0.1:{sock.getsockname()[1]}/v1/users/u7/claims'
            other_auth={'Authorization':'Bearer '+other_profile,'Idempotency-Key':'add',
                        'X-Expected-App':other,'X-Expected-Tenant':'studio'}
            other_command={'expected_profile_version':0,'input':{'fact':{'field':'human.length',
                'value':'detailed','kind':'stated_preference'},'basis':{'type':'setting','form_id':'f'}}}
            replay=requests.post(profile_url,headers=other_auth,json=other_command,timeout=5)
            self.assertEqual(replay.status_code,201,replay.text)
            self.assertEqual(replay.json()['claim_id'],other_added.json()['claim_id'])
            wrong_app=requests.post(profile_url,headers=other_auth | {'X-Expected-App':app},json=other_command,timeout=5)
            self.assertEqual(wrong_app.status_code,403,wrong_app.text)
            wrong_tenant=requests.post(profile_url,headers=other_auth | {'X-Expected-Tenant':'elsewhere'},
                                       json=other_command,timeout=5)
            self.assertEqual(wrong_tenant.status_code,403,wrong_tenant.text)
            wrong_change=requests.post(profile_url+'/'+other_added.json()['claim_id']+'/changes',
                headers=other_auth | {'X-Expected-App':app,'Idempotency-Key':'bad-change'},
                json={'action':'forget','expected_profile_version':1,'expected_revision':1},timeout=5)
            self.assertEqual(wrong_change.status_code,403,wrong_change.text)
            with tempfile.TemporaryDirectory() as tmp:
                routes=Path(tmp)/'routes.json'
                routes.write_text(json.dumps({app:{'studio':profile_token,'second':tenant_profile},other:{'studio':other_profile}}))
                env={'USER_PROFILE_API_URL':f'http://127.0.0.1:{sock.getsockname()[1]}',
                     'MEMORY_PROFILE_ROUTES_FILE':str(routes)}
                with patch.dict(os.environ,env):
                    # Exercise the dispatcher's initiative authority against
                    # the real Profile HTTP server and its own database.
                    from services.memory.occurrence_dispatch import poll as poll_occurrences
                    from services.memory.profile_projection_client import ProfileUnavailable, fetch as profile_fetch
                    grant={'app_id':app,'tenant':'studio','principal':'backend','user':'u7','persona':'mira',
                           'relation':'r1','channel':'web','audience':'private','scene':None,'branch':'main',
                           'allow_initiative':True}
                    with psycopg.connect(pd) as db:
                        register_projection(db,grant)
                    with psycopg.connect(md) as db:
                        self.assertEqual(poll_occurrences(db,memory_identity,opened.json()['session_id'])['items'],[])
                    with psycopg.connect(pd) as db:
                        register_projection(db,grant | {'allow_initiative':False})
                    with psycopg.connect(md) as db, self.assertRaises(ProfileUnavailable):
                        poll_occurrences(db,memory_identity,opened.json()['session_id'])
                    with psycopg.connect(pd) as db:
                        register_projection(db,grant)
                    def revoke_before_recheck(*args,**kwargs):
                        with psycopg.connect(pd) as db:
                            register_projection(db,grant | {'allow_initiative':False})
                        return profile_fetch(*args,**kwargs)
                    from services.memory.events import StaleContext
                    with patch('services.memory.occurrence_dispatch.fetch',side_effect=revoke_before_recheck):
                        with psycopg.connect(md) as db, self.assertRaises((ProfileUnavailable,StaleContext)):
                            poll_occurrences(db,memory_identity,opened.json()['session_id'])
                    # A distinct application exercises the same race with an
                    # actual due reminder before a reservation is committed.
                    from services.memory.records import write_record
                    from services.memory.occurrence_dispatch import claim as claim_occurrence
                    reminder_app='profile-dispatch-race'
                    reminder_memory='profile-dispatch-memory-token'
                    reminder_profile='profile-dispatch-profile-token'
                    clock=datetime.now(timezone.utc)
                    quiet=(clock.hour+12)%24
                    reminder_config={'memory_mode':'standard','profile_integration':True,
                        'allowed_memory_policies':['standard','reminders'],
                        'memory_policies':{'reminders':{'mode':'standard','reminders':{'create':True,
                            'dispatch':True,'channels':['web'],'quiet_hours':{'zone':'UTC',
                            'start':f'{quiet:02}:00','end':f'{(quiet+1)%24:02}:00'}}}}}
                    with psycopg.connect(md) as db:
                        register(db,{'app_id':reminder_app,'config_revision':1,'tenants':['studio'],
                            'config':reminder_config,'credential':credential(reminder_memory,
                                ['session.open','memory.write_explicit','product.policy','product.dispatch'])})
                        register_contact(db,{'app_id':reminder_app,'tenant':'studio','principal':'backend',
                            'user':'u7','persona':'mira','relation':'r1','channel':'web','audience':'private',
                            'speakers':[{'role':'user','id':'u7'}]})
                    reminder_grant=grant | {'app_id':reminder_app}
                    with psycopg.connect(pd) as db:
                        register(db,{'app_id':reminder_app,'config_revision':1,'tenants':['studio'],'config':{},
                            'credential':credential(reminder_profile,['profile.project'])})
                        register_subject(db,{'app_id':reminder_app,'tenant':'studio','principal':'backend','user':'u7'})
                        register_projection(db,reminder_grant)
                    routes.write_text(json.dumps({app:{'studio':profile_token,'second':tenant_profile},
                        other:{'studio':other_profile},reminder_app:{'studio':reminder_profile}}))
                    rh={'Authorization':'Bearer '+reminder_memory}
                    rs=memory.post('/v1/sessions',headers=rh | {'Idempotency-Key':'open'},json={
                        'client_session':'chat','select':{'user':'u7','persona':'mira','channel':'web',
                                                          'audience':'private'}})
                    self.assertEqual(rs.status_code,200,rs.text)
                    rid=rs.json()['session_id']
                    policy=memory.post('/v1/sessions/'+rid+'/commands',headers=rh | {'Idempotency-Key':'policy'},
                        json={'op':'set_policy','policy_ref':'reminders','if_version':0})
                    self.assertEqual(policy.status_code,200,policy.text)
                    rem_identity=memory.app.state.credential_registry.authenticate('Bearer '+reminder_memory)
                    saved_response=memory.post('/v1/sessions/'+rid+'/commands',headers=rh | {'Idempotency-Key':'remember'},json={'op':'remember','area':'relation',
                            'write_ref':policy.json()['write_ref'],'fact':{'field':'reminder',
                            'kind':'reminder_request','value':'private reminder text','outcome':'planned',
                            'when':{'precision':'instant','at':(clock-timedelta(seconds=5)).isoformat(),'zone':'UTC'},
                            'deliver_before':(clock+timedelta(minutes=5)).isoformat()},'basis':{'inline':{
                            'id':'explicit','rev':1,'speaker':'u7','origin':'form','at':clock.isoformat(),
                            'modality':'text','text':'Remind me'}}})
                    self.assertEqual(saved_response.status_code,200,saved_response.text)
                    saved=saved_response.json()
                    endpoint='/v1/sessions/'+rid+'/occurrences'
                    due_response=memory.post(endpoint,headers=rh,json={'action':'poll'})
                    self.assertEqual(due_response.status_code,200,due_response.text)
                    due=due_response.json()['items']
                    self.assertEqual(len(due),1)
                    self.assertEqual(due[0]['record_rev'],saved['record_rev'])
                    def revoke_claim_profile(*args,**kwargs):
                        with psycopg.connect(pd) as db:
                            register_projection(db,reminder_grant | {'allow_initiative':False})
                        return profile_fetch(*args,**kwargs)
                    with patch('services.memory.occurrence_dispatch.fetch',side_effect=revoke_claim_profile):
                        denied=memory.post(endpoint,headers=rh,json={'action':'claim','occurrence_id':due[0]['occurrence_id'],
                            'record_rev':saved['record_rev'],'attempt_id':'attempt'})
                        self.assertIn(denied.status_code,(409,503),denied.text)
                    with psycopg.connect(md) as db:
                        self.assertIsNone(db.execute('''SELECT state FROM memory_occurrence_attempts
                            WHERE app_id=%s AND attempt_id='attempt' ''',(reminder_app,)).fetchone())
                    with psycopg.connect(pd) as db:
                        register_projection(db,reminder_grant)
                    start_claims=Barrier(2)
                    def concurrent_claim(attempt_id):
                        start_claims.wait(timeout=10)
                        return memory.post(endpoint,headers=rh,json={'action':'claim',
                            'occurrence_id':due[0]['occurrence_id'],
                            'record_rev':saved['record_rev'],'attempt_id':attempt_id})
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        replies=list(pool.map(concurrent_claim,('attempt','competing')))
                    self.assertEqual(sorted(reply.status_code for reply in replies),[200,409],
                                     [reply.text for reply in replies])
                    winner=('attempt','competing')[next(i for i,reply in enumerate(replies)
                                                       if reply.status_code==200)]
                    claimed=next(reply for reply in replies if reply.status_code==200)
                    self.assertNotIn('private reminder text',next(reply.text for reply in replies
                                                                  if reply.status_code==409))
                    recovered=claimed.json()
                    self.assertEqual(recovered['content'],'private reminder text')
                    competing=memory.post(endpoint,headers=rh,json={'action':'claim',
                        'occurrence_id':due[0]['occurrence_id'],'record_rev':saved['record_rev'],
                        'attempt_id':'third-attempt'})
                    self.assertEqual(competing.status_code,409,competing.text)
                    foreign=memory.post(endpoint,headers=hm,json={'action':'claim',
                        'occurrence_id':due[0]['occurrence_id'],'record_rev':saved['record_rev'],
                        'attempt_id':'foreign'})
                    self.assertEqual(foreign.status_code,403,foreign.text)
                    self.assertNotIn('private reminder text',foreign.text)
                    # Revoking initiative after handoff must prevent replaying
                    # the content, but a real channel receipt can still
                    # reconcile an already sent attempt without reopening it.
                    with psycopg.connect(pd) as db:
                        register_projection(db,reminder_grant | {'allow_initiative':False})
                    replay=memory.post(endpoint,headers=rh,json={'action':'claim','occurrence_id':due[0]['occurrence_id'],
                        'record_rev':saved['record_rev'],'attempt_id':winner})
                    self.assertEqual(replay.status_code,503,replay.text)
                    delivered=memory.post(endpoint,headers=rh,json={'action':'ack','occurrence_id':due[0]['occurrence_id'],
                        'attempt_id':winner,'outcome':'delivered','channel_receipt':'channel-receipt'})
                    self.assertEqual(delivered.status_code,200,delivered.text)
                    self.assertEqual(delivered.json()['state'],'delivered')
                    with psycopg.connect(pd) as db:
                        register_projection(db,reminder_grant)
                    after=memory.post(endpoint,headers=rh,json={'action':'poll'})
                    self.assertEqual(after.status_code,200,after.text)
                    self.assertEqual(after.json()['items'],[])
                    from services.memory.profile_mutation_client import MutationRejected, submit
                    receipt=submit(other,'studio','u7',other_command,'add')
                    self.assertEqual(receipt['claim_id'],other_added.json()['claim_id'])
                    routes.write_text(json.dumps({app:{'studio':other_profile},other:{'studio':other_profile}}))
                    with self.assertRaises(MutationRejected):
                        submit(app,'studio','u7',other_command,'add')
                    routes.write_text(json.dumps({app:{'studio':profile_token,'second':tenant_profile},other:{'studio':other_profile}}))
                    request={'purpose':'direct_answer','turn_id':'turn1','budget':{'tokens':1024,'encoding':'o200k_base'}}
                    mira_phone=memory.post('/v1/sessions',headers=hm | {'Idempotency-Key':'mira-phone'},json={
                        'client_session':'phone','select':{'user':'u7','persona':'mira','channel':'telegram','audience':'private'}})
                    vera=memory.post('/v1/sessions',headers=hm | {'Idempotency-Key':'vera-web'},json={
                        'client_session':'literary','select':{'user':'u7','persona':'vera','channel':'web','audience':'private'}})
                    self.assertEqual(mira_phone.status_code,200,mira_phone.text)
                    self.assertEqual(vera.status_code,200,vera.text)
                    event=memory.post(url+'/events',headers=hm | {'Idempotency-Key':'pair-secret'},json={
                        'write_ref':opened.json()['write_ref'],'policy_epoch':opened.json()['stamp']['policy_epoch'],
                        'branch_rev':opened.json()['stamp']['branch_rev'],'event':{'meta':{
                        'event_id':'pair-secret','turn_id':'pair-secret','source_id':'pair-secret','source_rev':1,
                        'role':'user','speaker':'u7','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),
                        'modality':'text'},'data':{'kind':'message','stage':'final_input','text':'личный секрет миры'}}})
                    self.assertEqual(event.status_code,200,event.text)
                    lookup={'lookup':{'by_refs':[event.json()['source']]},'purpose':'direct_answer'}
                    phone_url='/v1/sessions/'+mira_phone.json()['session_id']
                    vera_url='/v1/sessions/'+vera.json()['session_id']
                    same_pair=memory.post(phone_url+'/recall',headers=hm,json=lookup)
                    other_pair=memory.post(vera_url+'/recall',headers=hm,json=lookup)
                    other_app=memory.post(other_url+'/recall',headers=other_headers,json=lookup)
                    tenant_headers={'Authorization':'Bearer '+tenant_memory}
                    tenant_open=memory.post('/v1/sessions',headers=tenant_headers | {'Idempotency-Key':'open'},json={
                        'client_session':'chat','select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}})
                    self.assertEqual(tenant_open.status_code,200,tenant_open.text)
                    self.assertNotEqual(tenant_open.json()['session_id'],opened.json()['session_id'])
                    reopened=memory.post('/v1/sessions',headers=tenant_headers | {'Idempotency-Key':'open'},json={
                        'client_session':'chat','select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}})
                    self.assertEqual(reopened.status_code,200,reopened.text)
                    self.assertEqual(reopened.json()['session_id'],tenant_open.json()['session_id'])
                    foreign_session=memory.post(url+'/context',headers=tenant_headers,json=request)
                    self.assertEqual(foreign_session.status_code,403,foreign_session.text)
                    tenant_url='/v1/sessions/'+tenant_open.json()['session_id']
                    other_tenant=memory.post(tenant_url+'/recall',headers=tenant_headers,json=lookup)
                    self.assertEqual(same_pair.status_code,200,same_pair.text)
                    self.assertEqual(other_pair.status_code,200,other_pair.text)
                    self.assertEqual(other_app.status_code,200,other_app.text)
                    self.assertEqual(other_tenant.status_code,200,other_tenant.text)
                    self.assertEqual(len(same_pair.json()['hits']),1)
                    self.assertEqual(other_pair.json()['hits'],[])
                    self.assertEqual(other_app.json()['hits'],[])
                    self.assertEqual(other_tenant.json()['hits'],[])
                    tenant_packet=memory.post(tenant_url+'/context',headers=tenant_headers,json=request | {'turn_id':'tenant'})
                    self.assertEqual(tenant_packet.status_code,200,tenant_packet.text)
                    self.assertIn('detailed',tenant_packet.json()['rendered'])
                    self.assertNotIn('compact',tenant_packet.json()['rendered'])
                    for path in (phone_url,vera_url):
                        shared=memory.post(path+'/context',headers=hm,json=request | {'turn_id':'shared-profile'})
                        self.assertEqual(shared.status_code,200,shared.text)
                        self.assertIn('compact',shared.json()['rendered'])
                        self.assertNotIn('личный секрет миры',shared.json()['rendered'])
                    result=memory.post(url+'/context',headers=hm,json=request)
                    self.assertEqual(result.status_code,200,result.text)
                    packet=result.json()
                    blocks=[b for b in packet['blocks'] if b['area']=='profile']
                    self.assertEqual(len(blocks),1,packet)
                    self.assertEqual(blocks[0]['use'],'apply_silently')
                    self.assertIn('compact',blocks[0]['text'])
                    other_result=memory.post(other_url+'/context',headers=other_headers,json=request)
                    self.assertEqual(other_result.status_code,200,other_result.text)
                    self.assertIn('detailed',other_result.json()['rendered'])
                    self.assertNotIn('compact',other_result.json()['rendered'])
                    self.assertEqual(blocks[0]['evidence'][0]['citation'],'value_only')
                    self.assertEqual(datetime.fromisoformat(blocks[0]['evidence'][0]['recorded_at']),
                                     datetime.fromisoformat(added.json()['revised_at']))
                    self.assertEqual(blocks[0]['evidence'][0]['at'],blocks[0]['evidence'][0]['recorded_at'])
                    # A new query on an existing profile snapshot can rank
                    # optional features, but an invalid turn must be rejected
                    # before any values reach the embedding provider.
                    with patch('services.memory.profile_vector_search.matching_indices', return_value=set()) as rank:
                        anchored_context = memory.post(url+'/context', headers=hm, json=request | {
                            'anchor_packet_id':packet['packet_id'], 'query':'new topic'})
                        self.assertEqual(anchored_context.status_code,200,anchored_context.text)
                        self.assertEqual(anchored_context.json()['clock']['as_of'],packet['clock']['as_of'])
                        rank.assert_called_once()
                        rank.reset_mock()
                        invalid_context = memory.post(url+'/context', headers=hm, json=request | {
                            'anchor_packet_id':packet['packet_id'], 'turn_id':'different', 'query':'new topic'})
                        self.assertEqual(invalid_context.status_code,409,invalid_context.text)
                        rank.assert_not_called()
                        future_context = memory.post(url+'/context', headers=hm, json=request | {
                            'anchor_packet_id':packet['packet_id'], 'min_version':packet['stamp']['version']+1,
                            'query':'new topic'})
                        self.assertEqual(future_context.status_code,503,future_context.text)
                        rank.assert_not_called()
                    profile_query={'purpose':'direct_answer','lookup':{'query':'compact'},'filters':{'area':'profile'}}
                    found=memory.post(url+'/recall',headers=hm,json=profile_query)
                    self.assertEqual(found.status_code,200,found.text)
                    self.assertEqual(len(found.json()['hits']),1,found.text)
                    hit=found.json()['hits'][0]
                    self.assertEqual(hit['evidence'],blocks[0]['evidence'][0])
                    # A semantic candidate is still drawn from the authorized
                    # projection, filtered and revalidated by its owner.
                    semantic_query=profile_query | {'lookup':{'query':'briefness'}}
                    from services.memory.profile_vector_search import matching_indices as real_semantic
                    from services.memory.embeddings import Embeddings
                    semantic_config={'embeddings':{'enabled':True,'profile_enabled':True,
                        'model_revision':'test','dimensions':2,'min_similarity':0.8}}
                    with patch('services.memory.profile_vector_search.matching_indices',
                               side_effect=lambda config,query,texts: real_semantic(semantic_config,query,texts)) as semantic, \
                         patch.dict(os.environ,{'MEMORY_EMBEDDINGS_URL':'http://test','MEMORY_EMBEDDINGS_KEY':'test'}), \
                         patch.object(Embeddings,'embed_many',side_effect=lambda texts,model,dimensions:
                                      [[1,0] for _ in texts]):
                        semantic_hit=memory.post(url+'/recall',headers=hm,json=semantic_query)
                        self.assertEqual(semantic_hit.status_code,200,semantic_hit.text)
                        self.assertEqual(semantic_hit.json()['hits'][0]['evidence'],hit['evidence'])
                        semantic.reset_mock()
                        constrained=profile_query | {'lookup':{'query':'compact -compact'}}
                        denied=memory.post(url+'/recall',headers=hm,json=constrained)
                        self.assertEqual(denied.status_code,200,denied.text)
                        self.assertEqual(denied.json()['hits'],[])
                        semantic.assert_not_called()
                        with patch('services.memory.engine_search.search_hindsight') as engine, \
                             patch('services.memory.vector_search.semantic_references') as vectors:
                            mixed=memory.post(url+'/recall',headers=hm,json={
                                'purpose':'direct_answer','lookup':{'query':'compact -compact'}})
                            self.assertEqual(mixed.status_code,200,mixed.text)
                            self.assertEqual(mixed.json()['hits'],[])
                            engine.assert_not_called()
                            vectors.assert_not_called()
                            semantic.assert_not_called()
                        historical=memory.post(url+'/recall',headers=hm,json=semantic_query | {
                            'view':{'mode':'known','known_at':datetime.now(timezone.utc).isoformat()}})
                        self.assertEqual(historical.status_code,200,historical.text)
                        self.assertEqual(historical.json()['hits'][0]['evidence'],hit['evidence'])
                        filtered=memory.post(url+'/recall',headers=hm,json=semantic_query | {
                            'filters':{'area':'profile','kinds':['stated_fact']}})
                        self.assertEqual(filtered.status_code,200,filtered.text)
                        self.assertEqual(filtered.json()['hits'],[])
                        self.assertEqual(semantic.call_args.args[2],[])
                        with patch('services.memory.profile_recall.fetch',side_effect=StaleContext):
                            stale_semantic=memory.post(url+'/recall',headers=hm,json=semantic_query)
                        self.assertEqual(stale_semantic.status_code,409,stale_semantic.text)
                        self.assertNotIn('compact',stale_semantic.text)
                        with patch('services.memory.profile_recall.fetch',side_effect=StaleContext):
                            stale_history=memory.post(url+'/recall',headers=hm,json=semantic_query | {
                                'view':{'mode':'known','known_at':datetime.now(timezone.utc).isoformat()}})
                        self.assertEqual(stale_history.status_code,409,stale_history.text)
                        self.assertNotIn('compact',stale_history.text)
                    implicit_query={'purpose':'direct_answer','lookup':{'query':'compact'}}
                    mixed_query=memory.post(url+'/recall',headers=hm,json=implicit_query)
                    self.assertEqual(mixed_query.status_code,200,mixed_query.text)
                    self.assertIn('profile',[x['area'] for x in mixed_query.json()['hits']])
                    typed=memory.post(url+'/recall',headers=hm,json=implicit_query | {
                        'filters':{'kinds':['stated_preference']}})
                    self.assertEqual(typed.status_code,200,typed.text)
                    self.assertIn('profile',[x['area'] for x in typed.json()['hits']])
                    wrong_kind=memory.post(url+'/recall',headers=hm,json=implicit_query | {
                        'filters':{'kinds':['stated_fact']}})
                    self.assertEqual(wrong_kind.status_code,200,wrong_kind.text)
                    self.assertNotIn('compact',wrong_kind.text)
                    typed_profile=memory.post(url+'/recall',headers=hm,json=profile_query | {
                        'filters':{'area':'profile','kinds':['stated_preference']}})
                    self.assertEqual(typed_profile.status_code,200,typed_profile.text)
                    self.assertEqual(len(typed_profile.json()['hits']),1,typed_profile.text)
                    from dataclasses import replace
                    from services.memory.profile_recall import capture as real_capture
                    def old_projection(*args,**kwargs):
                        value=real_capture(*args,**kwargs)
                        return replace(value,features=tuple({k:v for k,v in item.items() if k!='kind'}
                                                            for item in value.features))
                    with patch('services.memory.profile_recall.capture',side_effect=old_projection):
                        no_kind=memory.post(url+'/recall',headers=hm,json=profile_query | {
                            'filters':{'area':'profile','kinds':['stated_preference']}})
                    self.assertEqual(no_kind.status_code,503,no_kind.text)
                    local_query={'purpose':'direct_answer','lookup':{'query':'секрет'}}
                    mixed_local=memory.post(url+'/recall',headers=hm,json=local_query)
                    self.assertEqual(mixed_local.status_code,200,mixed_local.text)
                    self.assertIn('личный секрет миры',mixed_local.text)
                    foreign_query=memory.post(other_url+'/recall',headers=other_headers,json=implicit_query)
                    self.assertEqual(foreign_query.status_code,200,foreign_query.text)
                    self.assertNotIn('compact',foreign_query.text)
                    anchored_query=implicit_query | {'anchor_packet_id':packet['packet_id'],'turn_id':'turn1'}
                    anchored_search=memory.post(url+'/recall',headers=hm,json=anchored_query)
                    self.assertEqual(anchored_search.status_code,200,anchored_search.text)
                    self.assertEqual(anchored_search.json()['clock']['as_of'],packet['clock']['as_of'])
                    self.assertIn('compact',anchored_search.text)
                    # Emulate an old packet with a semantic reference retained
                    # for a query whose exclusion the old code did not enforce.
                    from psycopg.types.json import Jsonb
                    from services.memory.packets import vector_query_digest
                    constrained_query='секрет -секрет'
                    with psycopg.connect(md) as db:
                        db.execute('''UPDATE memory_context_packets SET vector_query_digest=%s,vector_refs=%s
                          WHERE packet_id=%s''',(vector_query_digest(packet['packet_id'],constrained_query),
                          Jsonb([event.json()['source']]),packet['packet_id']))
                    constrained_anchor=memory.post(url+'/recall',headers=hm,json=anchored_query | {
                        'lookup':{'query':constrained_query}})
                    self.assertEqual(constrained_anchor.status_code,200,constrained_anchor.text)
                    self.assertNotIn('личный секрет миры',constrained_anchor.text)
                    owner_anchor=memory.post(url+'/recall',headers=hm,json=anchored_query | {'purpose':'owner_view'})
                    self.assertEqual((owner_anchor.status_code,owner_anchor.json()['code']),(409,'stale_context'))
                    self.assertNotIn('compact',owner_anchor.text)
                    bad_turn=memory.post(url+'/recall',headers=hm,json=anchored_query | {'turn_id':'different'})
                    self.assertEqual(bad_turn.status_code,409,bad_turn.text)
                    anchored_reference=memory.post(url+'/recall',headers=hm,json={
                        'purpose':'direct_answer','lookup':{'by_refs':[hit['evidence']['ref']]},
                        'anchor_packet_id':packet['packet_id'],'turn_id':'turn1'})
                    self.assertEqual(anchored_reference.status_code,200,anchored_reference.text)
                    self.assertEqual(anchored_reference.json()['hits'][0]['evidence'],hit['evidence'])
                    reference={'purpose':'direct_answer','lookup':{'by_refs':[hit['evidence']['ref']]},
                               'filters':{'area':'profile'}}
                    reopened_profile=memory.post(url+'/recall',headers=hm,json=reference)
                    self.assertEqual(reopened_profile.status_code,200,reopened_profile.text)
                    self.assertEqual(reopened_profile.json()['hits'][0]['text'],hit['text'])
                    implicit=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer',
                        'lookup':{'by_refs':[hit['evidence']['ref']]}})
                    self.assertEqual(implicit.status_code,200,implicit.text)
                    self.assertEqual(implicit.json()['hits'][0]['text'],hit['text'])
                    mixed=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer','limit':1,
                        'lookup':{'by_refs':[hit['evidence']['ref'],event.json()['source']]}})
                    self.assertEqual(mixed.status_code,200,mixed.text)
                    self.assertEqual([x['area'] for x in mixed.json()['hits']],['profile'])
                    mixed_both=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer',
                        'lookup':{'by_refs':[event.json()['source'],hit['evidence']['ref']]}})
                    self.assertEqual(mixed_both.status_code,200,mixed_both.text)
                    self.assertEqual([x['area'] for x in mixed_both.json()['hits']],['relation','profile'])
                    other_profile_hit=memory.post(other_url+'/recall',headers=other_headers,json=profile_query)
                    self.assertEqual(other_profile_hit.status_code,200,other_profile_hit.text)
                    self.assertEqual(other_profile_hit.json()['hits'],[])
                    other_reference=memory.post(other_url+'/recall',headers=other_headers,json=reference)
                    self.assertEqual(other_reference.status_code,200,other_reference.text)
                    self.assertEqual(other_reference.json()['hits'],[])
                    foreign_implicit=memory.post(other_url+'/recall',headers=other_headers,
                        json={'purpose':'direct_answer','lookup':{'by_refs':[hit['evidence']['ref']]}})
                    self.assertEqual(foreign_implicit.status_code,200,foreign_implicit.text)
                    self.assertEqual(foreign_implicit.json()['hits'],[])
                    inputs=memory.post(url+'/turn-inputs',headers=hm,json={'turn_id':'turn1','packet_id':packet['packet_id']})
                    self.assertEqual(inputs.status_code,200,inputs.text)
                    self.assertEqual([(x['field'],x['value']) for x in inputs.json()['inputs']], [('human.length','compact')])
                    self.assertIsNotNone(inputs.json()['profile_snapshot'])
                    with psycopg.connect(pd) as db:
                        cutoff=db.execute('SELECT clock_timestamp()').fetchone()[0]
                    instant=cutoff.isoformat()
                    for view in ({'mode':'known','known_at':instant},
                                 {'mode':'at','valid_at':instant,'known_at':instant},
                                 {'mode':'between','from':instant,
                                  'before':(cutoff+timedelta(seconds=1)).isoformat(),'known_at':instant}):
                        historical=memory.post(url+'/context',headers=hm,json=request | {'turn_id':'historical', 'view':view})
                        self.assertEqual(historical.status_code,200,historical.text)
                        self.assertIn('compact',historical.json()['rendered'])
                        historical_search=memory.post(url+'/recall',headers=hm,json=profile_query | {'view':view})
                        self.assertEqual(historical_search.status_code,200,historical_search.text)
                        self.assertEqual(len(historical_search.json()['hits']),1,historical_search.text)
                        anchored_historical=memory.post(url+'/recall',headers=hm,json=profile_query | {
                            'view':view,'turn_id':'historical','anchor_packet_id':historical.json()['packet_id']})
                        self.assertEqual(anchored_historical.status_code,200,anchored_historical.text)
                        self.assertEqual(anchored_historical.json()['clock']['as_of'],historical.json()['clock']['as_of'])
                        self.assertEqual(len(anchored_historical.json()['hits']),1,anchored_historical.text)
                        old_inputs=memory.post(url+'/turn-inputs',headers=hm,json={
                            'turn_id':'historical','packet_id':historical.json()['packet_id']})
                        self.assertEqual(old_inputs.status_code,200,old_inputs.text)
                        self.assertEqual(old_inputs.json()['inputs'][0]['value'],'compact')
                        historical_anchor=memory.post(url+'/context',headers=hm,json=request | {
                            'turn_id':'historical','view':view,'anchor_packet_id':historical.json()['packet_id']})
                        self.assertEqual(historical_anchor.status_code,200,historical_anchor.text)
                        self.assertEqual(historical_anchor.json()['clock']['as_of'],historical.json()['clock']['as_of'])
                        if view['mode'] != 'known':
                            self.assertEqual(old_inputs.json()['inputs'][0]['use'],'on_request')
                    future=memory.post(url+'/context',headers=hm,json=request | {'turn_id':'future',
                        'view':{'mode':'known','known_at':(cutoff+timedelta(days=1)).isoformat()}})
                    self.assertEqual(future.status_code,422,future.text)
                    with psycopg.connect(md) as db:
                        stored=db.execute('''SELECT profile_request,profile_snapshot,profile_value_hash
                          FROM memory_context_packets WHERE packet_id=%s''',(packet['packet_id'],)).fetchone()
                        self.assertNotIn('compact',json.dumps(stored[0]))
                        self.assertIsNotNone(stored[1])
                        self.assertEqual(len(stored[2]),32)
                    anchored=memory.post(url+'/context',headers=hm,json=request | {'anchor_packet_id':packet['packet_id']})
                    self.assertEqual(anchored.status_code,200,anchored.text)
                    foreign_turn=memory.post(url+'/context',headers=hm,json=request | {
                        'anchor_packet_id':packet['packet_id'],'turn_id':'other'})
                    self.assertEqual(foreign_turn.status_code,409,foreign_turn.text)
                    routes.write_text(json.dumps({app:{'studio':'wrong-token'},other:{'studio':other_profile}}))
                    local_when_owner_down=memory.post(url+'/recall',headers=hm,json=lookup)
                    self.assertEqual(local_when_owner_down.status_code,200,local_when_owner_down.text)
                    self.assertEqual(len(local_when_owner_down.json()['hits']),1)
                    profile_when_owner_down=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer',
                        'lookup':{'by_refs':[hit['evidence']['ref']]}})
                    self.assertEqual(profile_when_owner_down.status_code,503,profile_when_owner_down.text)
                    relation_when_owner_down=memory.post(url+'/recall',headers=hm,
                        json=local_query | {'filters':{'area':'relation'}})
                    self.assertEqual(relation_when_owner_down.status_code,200,relation_when_owner_down.text)
                    self.assertIn('личный секрет миры',relation_when_owner_down.text)
                    implicit_when_owner_down=memory.post(url+'/recall',headers=hm,json=implicit_query)
                    self.assertEqual(implicit_when_owner_down.status_code,503,implicit_when_owner_down.text)
                    unavailable=memory.post(url+'/context',headers=hm,json=request | {'turn_id':'bad-route'})
                    self.assertEqual(unavailable.status_code,503,unavailable.text)
                    routes.write_text(json.dumps({app:{'studio':other_profile},other:{'studio':other_profile}}))
                    crossed=memory.post(url+'/context',headers=hm,json=request | {'turn_id':'crossed-route'})
                    self.assertEqual(crossed.status_code,503,crossed.text)
                    self.assertNotIn('detailed',crossed.text)
                    other_still=memory.post(other_url+'/context',headers=other_headers,json=request | {'turn_id':'other'})
                    self.assertEqual(other_still.status_code,200,other_still.text)
                    routes.write_text(json.dumps({app:{'studio':profile_token},other:{'studio':other_profile}}))
                    gateway_routes=Path(tmp)/'gateway.json'
                    gateway_routes.write_text(json.dumps({app:{'studio':{'chat':{'url':'http://127.0.0.1:1/chat',
                        'token':'unused','model':'test'}}}}))
                    gateway_env={'MEMORY_GATEWAY_ROUTES_FILE':str(gateway_routes),
                                 'MEMORY_GATEWAY_HASH_KEY':'test-profile-gateway-hmac-key-32-bytes'}
                    gateway_context=memory.post(url+'/context',headers=hm,json=request | {'turn_id':'gateway-profile-turn'})
                    self.assertEqual(gateway_context.status_code,200,gateway_context.text)
                    gateway_packet=gateway_context.json()
                    gateway_body={'model':'chat','messages':[{'role':'user','content':'question'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':gateway_packet['stamp']['policy_epoch'],
                            'branch_rev':gateway_packet['stamp']['branch_rev'],'client_packet_id':gateway_packet['packet_id'],
                            'write_ref':opened.json()['write_ref'],'inputs':[{'index':0,'selected':True,'meta':{
                            'event_id':'gateway-profile-event','turn_id':'gateway-profile-turn',
                            'source_id':'gateway-profile-source','source_rev':1,'role':'user','speaker':'u7',
                            'origin':'conversation','at':instant,'modality':'text'}}]}}
                    gateway_headers=hm | {'X-Memory-Session':opened.json()['session_id'],'Idempotency-Key':'profile-packet'}
                    changed=None
                    def correction_during_model(*_args):
                        nonlocal changed
                        changed=profile.post('/v1/users/u7/claims/'+added.json()['claim_id']+'/changes',
                            headers=hp | {'Idempotency-Key':'change'},json={'action':'replace','expected_profile_version':1,
                            'expected_revision':1,'input':{'fact':{'field':'human.length','value':'detailed',
                            'kind':'stated_preference'},'basis':{'type':'setting','form_id':'f2'}}})
                        return {'secret':'old reply'}
                    with patch.dict(os.environ,gateway_env), patch('services.memory.gateway_transit.invoke',
                            side_effect=correction_during_model) as invoke:
                        routes.write_text(json.dumps({app:{'studio':'wrong-token'},other:{'studio':other_profile}}))
                        unavailable=memory.post('/v1/gateway/chat/completions',headers=gateway_headers,json=gateway_body)
                        self.assertEqual(unavailable.status_code,503,unavailable.text)
                        self.assertEqual(invoke.call_count,0)
                        routes.write_text(json.dumps({app:{'studio':profile_token},other:{'studio':other_profile}}))
                        blocked=memory.post('/v1/gateway/chat/completions',headers=gateway_headers,json=gateway_body)
                        self.assertEqual((blocked.status_code,blocked.json()['code']),(409,'stale_context'))
                        self.assertNotIn('old reply',blocked.text)
                        self.assertEqual(invoke.call_count,1)
                    self.assertEqual(changed.status_code,200,changed.text)
                    historical_again=memory.post(url+'/context',headers=hm,json=request | {'turn_id':'after-correction',
                        'view':{'mode':'at','valid_at':instant,'known_at':instant}})
                    self.assertEqual(historical_again.status_code,200,historical_again.text)
                    self.assertNotIn('compact',historical_again.json()['rendered'])
                    with psycopg.connect(md) as db:
                        self.assertEqual(db.execute('''SELECT max(profile_version) FROM memory_profile_observations
                          WHERE app_id=%s AND tenant_id='studio' AND user_id='u7' ''',(app,)).fetchone()[0],1)
                    stale=memory.post(url+'/turn-inputs',headers=hm,json={'turn_id':'turn1','packet_id':packet['packet_id']})
                    self.assertEqual(stale.status_code,409,stale.text)
                    stale_historical=memory.post(url+'/turn-inputs',headers=hm,json={'turn_id':'historical',
                        'packet_id':historical.json()['packet_id']})
                    self.assertEqual(stale_historical.status_code,409,stale_historical.text)
                    changes_request=request | {'turn_id':'changes',
                        'view':{'mode':'changes','since_version':packet['stamp']['version']}}
                    changes=memory.post(url+'/context',headers=hm,json=changes_request)
                    self.assertEqual(changes.status_code,200,changes.text)
                    self.assertIn('detailed',changes.json()['rendered'])
                    self.assertGreater(changes.json()['stamp']['version'],packet['stamp']['version'])
                    changes_inputs=memory.post(url+'/turn-inputs',headers=hm,json={
                        'turn_id':'changes','packet_id':changes.json()['packet_id']})
                    self.assertEqual(changes_inputs.status_code,200,changes_inputs.text)
                    self.assertEqual(changes_inputs.json()['inputs'][0]['value'],'detailed')
                    changes_again=memory.post(url+'/context',headers=hm,json=changes_request | {'view':{
                        'mode':'changes','since_version':changes.json()['stamp']['version']}})
                    self.assertEqual(changes_again.status_code,200,changes_again.text)
                    self.assertNotIn('detailed',changes_again.json()['rendered'])
                    initial=memory.post(url+'/context',headers=hm,json=changes_request | {'view':{
                        'mode':'changes','since_version':0}})
                    self.assertEqual(initial.status_code,200,initial.text)
                    self.assertIn('detailed',initial.json()['rendered'])
                    future_version=memory.post(url+'/context',headers=hm,json=changes_request | {'view':{
                        'mode':'changes','since_version':changes.json()['stamp']['version']+999}})
                    self.assertEqual(future_version.status_code,503,future_version.text)
                    with psycopg.connect(md) as db:
                        observations=db.execute('''SELECT memory_version,profile_version FROM memory_profile_observations
                          WHERE app_id=%s AND tenant_id='studio' AND user_id='u7' ORDER BY memory_version''',(app,)).fetchall()
                        self.assertEqual([v for _,v in observations], [1,1,2])
                        self.assertGreater(observations[-1][0],observations[-2][0])
                    stale_search=memory.post(url+'/recall',headers=hm,json=profile_query)
                    self.assertEqual(stale_search.status_code,200,stale_search.text)
                    self.assertEqual(stale_search.json()['hits'],[])
                    stale_anchor=memory.post(url+'/recall',headers=hm,json=anchored_query)
                    self.assertEqual(stale_anchor.status_code,409,stale_anchor.text)
                    self.assertNotIn('compact',stale_anchor.text)
                    stale_mixed=memory.post(url+'/recall',headers=hm,json=implicit_query)
                    self.assertEqual(stale_mixed.status_code,200,stale_mixed.text)
                    self.assertNotIn('compact',stale_mixed.text)
                    new_search=memory.post(url+'/recall',headers=hm,json=profile_query | {'lookup':{'query':'detailed'}})
                    self.assertEqual(new_search.status_code,200,new_search.text)
                    self.assertEqual(len(new_search.json()['hits']),1,new_search.text)
                    old_reference=memory.post(url+'/recall',headers=hm,json=reference)
                    self.assertEqual(old_reference.status_code,200,old_reference.text)
                    self.assertEqual(old_reference.json()['hits'],[])
                    old_implicit=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer',
                        'lookup':{'by_refs':[hit['evidence']['ref']]}})
                    self.assertEqual(old_implicit.status_code,200,old_implicit.text)
                    self.assertEqual(old_implicit.json()['hits'],[])
                    updated=memory.post(url+'/context',headers=hm,json=request | {'turn_id':'turn2'})
                    self.assertEqual(updated.status_code,200,updated.text)
                    self.assertIn('detailed',updated.json()['rendered'])
                    self.assertNotIn('compact',updated.json()['rendered'])
                    mention={'op':'set_mention','area':'profile','if_version':updated.json()['stamp']['version'],
                             'record_id':added.json()['claim_id'],'initiative':'deny'}
                    mention_headers=hm | {'Idempotency-Key':'mention-profile'}
                    with patch('services.memory.profile_delegation.complete',
                               side_effect=psycopg.OperationalError('simulated crash')):
                        mention_lost=memory.post(url+'/commands',headers=mention_headers,json=mention)
                    self.assertEqual(mention_lost.status_code,503,mention_lost.text)
                    mentioned=memory.post(url+'/commands',headers=mention_headers,json=mention)
                    self.assertEqual(mentioned.status_code,200,mentioned.text)
                    self.assertEqual(mentioned.json()['record_rev'],3)
                    self.assertIn('revised_at',mentioned.json())
                    with psycopg.connect(pd) as db:
                        committed=db.execute('''SELECT l.committed_at FROM user_profile_claim_revisions r
                          JOIN user_profile_commit_ledger l ON l.transaction_id=r.commit_transaction
                          WHERE r.claim_id=%s AND r.revision=3''',(added.json()['claim_id'],)).fetchone()[0]
                        self.assertEqual(datetime.fromisoformat(mentioned.json()['revised_at']),committed)
                    self.assertEqual(memory.post(url+'/commands',headers=mention_headers,json=mention).json(),mentioned.json())
                    forget={'op':'forget','area':'profile','if_version':mentioned.json()['stamp']['version'],
                            'target':{'record_id':added.json()['claim_id']}}
                    forget_headers=hm | {'Idempotency-Key':'forget-profile'}
                    with patch('services.memory.profile_delegation.complete',
                               side_effect=psycopg.OperationalError('simulated crash')):
                        lost=memory.post(url+'/commands',headers=forget_headers,json=forget)
                    self.assertEqual(lost.status_code,503,lost.text)
                    with psycopg.connect(pd) as db:
                        owner=db.execute('''SELECT r.state,r.revision FROM user_profile_claims c
                          JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
                          WHERE c.claim_id=%s''',(added.json()['claim_id'],)).fetchone()
                        self.assertEqual(owner,('forgotten',4))
                    recovered=memory.post(url+'/commands',headers=forget_headers,json=forget)
                    self.assertEqual(recovered.status_code,200,recovered.text)
                    self.assertEqual(memory.post(url+'/commands',headers=forget_headers,json=forget).json(),recovered.json())
                    conflicting=memory.post(url+'/commands',headers=forget_headers,json=forget | {
                        'target':{'record_id':'different'}})
                    self.assertEqual(conflicting.status_code,409,conflicting.text)
                    self.assertGreater(recovered.json()['stamp']['version'],updated.json()['stamp']['version'])
                    no_old=memory.post(url+'/turn-inputs',headers=hm,json={
                        'turn_id':'turn2','packet_id':updated.json()['packet_id']})
                    self.assertEqual(no_old.status_code,409,no_old.text)
                    empty=memory.post(url+'/context',headers=hm,json=request | {'turn_id':'after-forget'})
                    self.assertEqual(empty.status_code,200,empty.text)
                    self.assertNotIn('detailed',empty.json()['rendered'])
                    forgotten_search=memory.post(url+'/recall',headers=hm,json=profile_query | {'lookup':{'query':'detailed'}})
                    self.assertEqual(forgotten_search.status_code,200,forgotten_search.text)
                    self.assertEqual(forgotten_search.json()['hits'],[])
                    forgotten_history=memory.post(url+'/recall',headers=hm,json=profile_query | {
                        'view':{'mode':'known','known_at':instant}})
                    self.assertEqual(forgotten_history.status_code,200,forgotten_history.text)
                    self.assertEqual(forgotten_history.json()['hits'],[])
                    other_unaffected=memory.post(other_url+'/context',headers=other_headers,json=request | {'turn_id':'still-other'})
                    self.assertEqual(other_unaffected.status_code,200,other_unaffected.text)
                    self.assertIn('detailed',other_unaffected.json()['rendered'])
                    with psycopg.connect(pd) as db:
                        owner_version=db.execute('''SELECT profile_version FROM user_profile_state
                          WHERE (app_id,tenant_id,user_id)=(%s,'studio','u7')''',(app,)).fetchone()[0]
                    race_fact=profile.post('/v1/users/u7/claims',headers=hp | {'Idempotency-Key':'race-add'},
                        json={'expected_profile_version':owner_version,'input':{'fact':{
                            'field':'human.length','value':'compact','kind':'stated_preference'},
                            'basis':{'type':'setting','form_id':'race'}}})
                    self.assertEqual(race_fact.status_code,201,race_fact.text)
                    from services.memory.profile_recall import fetch as real_fetch
                    def revise_before_reopen(*args,**kwargs):
                        changed_now=profile.post('/v1/users/u7/claims/'+race_fact.json()['claim_id']+'/changes',
                            headers=hp | {'Idempotency-Key':'race-change'},json={'action':'replace',
                                'expected_profile_version':race_fact.json()['profile_version'],'expected_revision':1,
                                'input':{'fact':{'field':'human.length','value':'detailed','kind':'stated_preference'},
                                         'basis':{'type':'setting','form_id':'race-new'}}})
                        self.assertEqual(changed_now.status_code,200,changed_now.text)
                        return real_fetch(*args,**kwargs)
                    with patch('services.memory.profile_recall.fetch',side_effect=revise_before_reopen):
                        race=memory.post(url+'/recall',headers=hm,json=profile_query)
                    self.assertEqual(race.status_code,409,race.text)
                    self.assertNotIn('compact',race.text)
                    with psycopg.connect(pd) as db:
                        version=db.execute('''SELECT profile_version FROM user_profile_state
                          WHERE (app_id,tenant_id,user_id)=(%s,'studio','u7')''',(app,)).fetchone()[0]
                    name=profile.post('/v1/users/u7/claims',headers=hp | {'Idempotency-Key':'changes-name'},
                        json={'expected_profile_version':version,'input':{'fact':{'field':'human.name',
                            'value':'Лина','kind':'stated_fact'},'basis':{'type':'setting','form_id':'name-form'}}})
                    self.assertEqual(name.status_code,201,name.text)
                    for purpose in ('direct_answer','owner_view'):
                        for view in (None,{'mode':'changes','since_version':0}):
                            body={'purpose':purpose,'lookup':{'query':'Лины'},'filters':{'area':'profile'}}
                            if view is not None:
                                body['view']=view
                            inflected=memory.post(url+'/recall',headers=hm,json=body)
                            self.assertEqual(inflected.status_code,200,inflected.text)
                            self.assertTrue(any('Лина' in item['text'] for item in inflected.json()['hits']),
                                            inflected.text)
                    available=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer',
                        'lookup':{'query':'human'},'filters':{'area':'profile'}})
                    self.assertEqual(available.status_code,200,available.text)
                    profile_refs=[item['evidence']['ref'] for item in available.json()['hits']]
                    self.assertGreaterEqual(len(profile_refs),2)
                    for refs in (profile_refs, list(reversed(profile_refs))):
                        exact=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer',
                            'lookup':{'by_refs':refs},'filters':{'area':'profile'},'limit':1})
                        self.assertEqual(exact.status_code,200,exact.text)
                        self.assertEqual(exact.json()['hits'][0]['evidence']['ref'],refs[0])
                    owner_available=memory.post(url+'/recall',headers=hm,json={'purpose':'owner_view',
                        'lookup':{'query':'human'},'filters':{'area':'profile'}})
                    self.assertEqual(owner_available.status_code,200,owner_available.text)
                    owner_refs=[item['evidence']['ref'] for item in owner_available.json()['hits']]
                    self.assertGreaterEqual(len(owner_refs),2)
                    from services.memory.profile_vector_search import owner_matching_indices as real_owner_semantic
                    owner_config={'embeddings':{'enabled':True,'owner_profile_enabled':True,
                        'model_revision':'test','dimensions':2,'min_similarity':0.8}}
                    owner_semantic_query={'purpose':'owner_view','lookup':{'query':'несовпадающийтермин'},
                                          'filters':{'area':'profile','kinds':['stated_fact']}}
                    with patch('services.memory.profile_vector_search.owner_matching_indices',
                               side_effect=lambda config,query,texts: real_owner_semantic(owner_config,query,texts)) as owner_match, \
                         patch.dict(os.environ,{'MEMORY_EMBEDDINGS_URL':'http://test','MEMORY_EMBEDDINGS_KEY':'test'}), \
                         patch.object(Embeddings,'embed_many',side_effect=lambda texts,model,dimensions:
                                      [[1,0] for _ in texts]):
                        semantic_owner=memory.post(url+'/recall',headers=hm,json=owner_semantic_query)
                        self.assertEqual(semantic_owner.status_code,200,semantic_owner.text)
                        self.assertIn('Лина',semantic_owner.text)
                        owner_history=memory.post(url+'/recall',headers=hm,json=owner_semantic_query | {
                            'view':{'mode':'known','known_at':datetime.now(timezone.utc).isoformat()}})
                        self.assertEqual(owner_history.status_code,200,owner_history.text)
                        self.assertIn('Лина',owner_history.text)
                        self.assertTrue(all(json.loads(text)['claim_kind']=='stated_fact'
                                            for text in owner_match.call_args.args[2]))
                        before_creation=memory.post(url+'/recall',headers=hm,json=owner_semantic_query | {
                            'view':{'mode':'at','valid_at':'2000-01-01T00:00:00Z',
                                    'known_at':datetime.now(timezone.utc).isoformat()}})
                        self.assertEqual(before_creation.status_code,200,before_creation.text)
                        self.assertEqual(before_creation.json()['hits'],[])
                        self.assertEqual(owner_match.call_args.args[2],[])
                        unauthorized=memory.post(url+'/recall',headers={'Authorization':'Bearer profile-readonly-token'},
                                                 json=owner_semantic_query)
                        self.assertEqual(unauthorized.status_code,403,unauthorized.text)
                        other_owner=memory.post(other_url+'/recall',headers=other_headers,json=owner_semantic_query)
                        self.assertEqual(other_owner.status_code,200,other_owner.text)
                        self.assertNotIn('Лина',other_owner.text)
                    for refs in (owner_refs, list(reversed(owner_refs))):
                        exact=memory.post(url+'/recall',headers=hm,json={'purpose':'owner_view',
                            'lookup':{'by_refs':refs},'filters':{'area':'profile'},'limit':1})
                        self.assertEqual(exact.status_code,200,exact.text)
                        self.assertEqual(exact.json()['hits'][0]['evidence']['ref'],refs[0])
                    change_search={'purpose':'direct_answer','lookup':{'query':'human'},'limit':1,
                        'filters':{'area':'profile'},'view':{'mode':'changes','since_version':0}}
                    first_page=memory.post(url+'/recall',headers=hm,json=change_search)
                    self.assertEqual(first_page.status_code,200,first_page.text)
                    self.assertEqual(len(first_page.json()['hits']),1)
                    page_cursor=first_page.json()['next_cursor']
                    self.assertIsNotNone(page_cursor)
                    next_query=change_search | {'view':change_search['view'] | {'cursor':page_cursor}}
                    second_page=memory.post(url+'/recall',headers=hm,json=next_query)
                    self.assertEqual(second_page.status_code,200,second_page.text)
                    self.assertEqual(len(second_page.json()['hits']),1)
                    self.assertIsNone(second_page.json()['next_cursor'])
                    self.assertNotEqual(first_page.json()['hits'][0]['record_id'],second_page.json()['hits'][0]['record_id'])
                    self.assertEqual(first_page.json()['clock']['as_of'],second_page.json()['clock']['as_of'])
                    semantic_changes=change_search | {'lookup':{'query':'несовпадающийтермин'}}
                    with patch('services.memory.profile_vector_search.matching_indices',
                               side_effect=lambda config,query,texts: set(range(len(texts)))) as semantic_pages:
                        semantic_first=memory.post(url+'/recall',headers=hm,json=semantic_changes)
                        self.assertEqual(semantic_first.status_code,200,semantic_first.text)
                        self.assertEqual(len(semantic_first.json()['hits']),1)
                        semantic_cursor=semantic_first.json()['next_cursor']
                        self.assertIsNotNone(semantic_cursor)
                        semantic_second=memory.post(url+'/recall',headers=hm,json=semantic_changes | {
                            'view':semantic_changes['view'] | {'cursor':semantic_cursor}})
                        self.assertEqual(semantic_second.status_code,200,semantic_second.text)
                        self.assertEqual(len(semantic_second.json()['hits']),1)
                        self.assertNotEqual(semantic_first.json()['hits'][0]['record_id'],
                                            semantic_second.json()['hits'][0]['record_id'])
                        self.assertEqual(semantic_pages.call_count,1)
                    # Simulate a cursor issued by the earlier implementation,
                    # which retained semantic matches despite an exclusion.
                    constrained_changes=change_search | {'lookup':{'query':'human -human'}}
                    with patch('services.memory.lexical_query.has_websearch_constraints',return_value=False), \
                         patch('services.memory.profile_vector_search.matching_indices',
                               side_effect=lambda config,query,texts: set(range(len(texts)))):
                        old_page=memory.post(url+'/recall',headers=hm,json=constrained_changes)
                    self.assertEqual(old_page.status_code,200,old_page.text)
                    old_cursor=old_page.json()['next_cursor']
                    self.assertIsNotNone(old_cursor)
                    with patch('services.memory.profile_vector_search.matching_indices',
                               side_effect=AssertionError('operator query called provider')):
                        safe_page=memory.post(url+'/recall',headers=hm,json=constrained_changes | {
                            'view':constrained_changes['view'] | {'cursor':old_cursor}})
                    self.assertEqual(safe_page.status_code,200,safe_page.text)
                    self.assertEqual(safe_page.json()['hits'],[])
                    with psycopg.connect(md) as db:
                        ids=db.execute('''SELECT semantic_matches FROM memory_profile_changes_cursors
                          WHERE cursor_id=%s''',(semantic_cursor,)).fetchone()[0]
                        self.assertGreaterEqual(len(ids),2)
                        self.assertNotIn('Лина',json.dumps(ids,ensure_ascii=False))
                        # Legacy cursors were issued with lexical matching;
                        # introducing the feature must not change that page.
                        db.execute('''UPDATE memory_profile_changes_cursors SET semantic_matches=NULL
                          WHERE cursor_id=%s''',(semantic_cursor,))
                    with patch('services.memory.profile_vector_search.matching_indices',
                               side_effect=AssertionError('legacy cursor called provider')):
                        legacy=memory.post(url+'/recall',headers=hm,json=semantic_changes | {
                            'view':semantic_changes['view'] | {'cursor':semantic_cursor}})
                        self.assertEqual(legacy.status_code,200,legacy.text)
                        self.assertEqual(legacy.json()['hits'],[])
                    with psycopg.connect(md) as db:
                        db.execute('''UPDATE memory_profile_changes_cursors SET semantic_matches='["unknown-view"]'::jsonb
                          WHERE cursor_id=%s''',(semantic_cursor,))
                    invalid_semantic=memory.post(url+'/recall',headers=hm,json=semantic_changes | {
                        'view':semantic_changes['view'] | {'cursor':semantic_cursor}})
                    self.assertEqual((invalid_semantic.status_code,invalid_semantic.json()['code']),
                                     (409,'stale_context'))
                    self.assertNotIn('Лина',invalid_semantic.text)
                    caught_up=memory.post(url+'/recall',headers=hm,json=change_search | {'view':{
                        'mode':'changes','since_version':first_page.json()['stamp']['version']}})
                    self.assertEqual(caught_up.status_code,200,caught_up.text)
                    self.assertEqual(caught_up.json()['hits'],[])
                    altered_cursor=memory.post(url+'/recall',headers=hm,json=next_query | {'lookup':{'query':'name'}})
                    self.assertEqual(altered_cursor.status_code,409,altered_cursor.text)
                    future_cursor=memory.post(url+'/recall',headers=hm,json=next_query | {
                        'min_version':first_page.json()['stamp']['version']+100})
                    self.assertEqual(future_cursor.status_code,503,future_cursor.text)
                    foreign_cursor=memory.post(other_url+'/recall',headers=other_headers,json=next_query)
                    self.assertEqual(foreign_cursor.status_code,409,foreign_cursor.text)
                    with psycopg.connect(md) as db:
                        stored_cursor=db.execute('''SELECT owner_request,clock FROM memory_profile_changes_cursors
                          WHERE cursor_id=%s''',(page_cursor,)).fetchone()
                        self.assertNotIn('Лина',json.dumps(stored_cursor,ensure_ascii=False))
                        db.execute('UPDATE memory_profile_changes_cursors SET expires_at=clock_timestamp()-interval \'1 second\' WHERE cursor_id=%s',
                                   (page_cursor,))
                    expired=memory.post(url+'/recall',headers=hm,json=next_query)
                    self.assertEqual(expired.status_code,409,expired.text)
                    new_page=memory.post(url+'/recall',headers=hm,json=change_search)
                    self.assertEqual(new_page.status_code,200,new_page.text)
                    next_query=change_search | {'view':change_search['view'] | {'cursor':new_page.json()['next_cursor']}}
                    combined={'purpose':'direct_answer','lookup':{'by_refs':[event.json()['source'],
                        {'authority':'service','id':race_fact.json()['claim_id'],'rev':2},
                        {'authority':'service','id':name.json()['claim_id'],'rev':1}]},'limit':1,
                        'view':{'mode':'changes','since_version':0}}
                    combined_hits=[]
                    combined_clock=None
                    combined_first_cursor=None
                    for _ in range(4):
                        page=memory.post(url+'/recall',headers=hm,json=combined)
                        self.assertEqual(page.status_code,200,page.text)
                        if combined_clock is None:
                            combined_clock=page.json()['clock']['as_of']
                        self.assertEqual(page.json()['clock']['as_of'],combined_clock)
                        combined_hits.extend(page.json()['hits'])
                        if page.json()['next_cursor'] is None:
                            break
                        if combined_first_cursor is None:
                            combined_first_cursor=page.json()['next_cursor']
                        combined=combined | {'view':{'mode':'changes','since_version':0,
                                                     'cursor':page.json()['next_cursor']}}
                    self.assertEqual([x['area'] for x in combined_hits],['relation','profile','profile'])
                    self.assertEqual(len({x['evidence']['ref']['id'] for x in combined_hits}),3)
                    changed_name=profile.post('/v1/users/u7/claims/'+name.json()['claim_id']+'/changes',
                        headers=hp | {'Idempotency-Key':'changes-name-edit'},json={'action':'replace',
                            'expected_profile_version':name.json()['profile_version'],'expected_revision':1,
                            'input':{'fact':{'field':'human.name','value':'Ира','kind':'stated_fact'},
                                     'basis':{'type':'setting','form_id':'name-form-new'}}})
                    self.assertEqual(changed_name.status_code,200,changed_name.text)
                    revised_at=changed_name.json()['revised_at']
                    next_instant=(datetime.fromisoformat(revised_at)+timedelta(microseconds=1)).isoformat()
                    for mode in ('live','changes'):
                        for area in (None,'profile'):
                            base={'purpose':'direct_answer','lookup':{'query':'human.name'},
                                  'view':{'mode':mode} if mode=='live' else {'mode':'changes','since_version':0}}
                            for bound,expected in (({'event_from':revised_at},1),
                                                   ({'event_before':revised_at},0),
                                                   ({'event_from':next_instant},0),
                                                   ({'event_before':next_instant},1)):
                                filters=bound | ({'area':area} if area else {})
                                filtered=memory.post(url+'/recall',headers=hm,json=base | {'filters':filters})
                                self.assertEqual(filtered.status_code,200,filtered.text)
                                self.assertEqual(len(filtered.json()['hits']),expected,(mode,area,bound,filtered.text))
                    combined_stale=memory.post(url+'/recall',headers=hm,json=combined | {
                        'view':{'mode':'changes','since_version':0,'cursor':combined_first_cursor}})
                    self.assertEqual(combined_stale.status_code,409,combined_stale.text)
                    self.assertNotIn('Лина',combined_stale.text)
                    stale_page=memory.post(url+'/recall',headers=hm,json=next_query)
                    self.assertEqual(stale_page.status_code,409,stale_page.text)
                    self.assertNotIn('Лина',stale_page.text)
                    baseline=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer',
                        'lookup':{'query':'human.name'},'filters':{'area':'profile'}})
                    self.assertEqual(baseline.status_code,200,baseline.text)
                    owner_version=changed_name.json()['profile_version']
                    delayed=[]
                    for index,(field,value) in enumerate((('human.interest','астрономия'),('music.instrument','арфа'))):
                        added_late=profile.post('/v1/users/u7/claims',headers=hp | {'Idempotency-Key':f'late-{index}'},
                            json={'expected_profile_version':owner_version+index,'input':{'fact':{
                                'field':field,'value':value,'kind':'stated_fact'},
                                'basis':{'type':'setting','form_id':f'late-{index}'}}})
                        self.assertEqual(added_late.status_code,201,added_late.text)
                        delayed.append(added_late.json())
                    for index in (1,0):
                        notice=memory.post('/v1/internal/profile-changes',headers={
                            'Authorization':'Bearer profile-notifier-token','Idempotency-Key':f'notice-{index}'},
                            json={'event_id':f'late-event-{index}','user':'u7',
                                  'profile_version':delayed[index]['profile_version']})
                        self.assertEqual(notice.status_code,200,notice.text)
                        changes=memory.post(url+'/recall',headers=hm,json={'purpose':'direct_answer',
                            'lookup':{'by_refs':[{'authority':'service','id':item['claim_id'],'rev':1} for item in delayed]},
                            'view':{'mode':'changes','since_version':baseline.json()['stamp']['version']}})
                        self.assertEqual(changes.status_code,200,changes.text)
                        self.assertEqual({hit['record_id'] for hit in changes.json()['hits']},
                                         {item['claim_id'] for item in delayed})
                    for i in range(35):
                        key=f'bulk-{i}'
                        added_event=memory.post(url+'/events',headers=hm | {'Idempotency-Key':key},json={
                            'write_ref':opened.json()['write_ref'],'policy_epoch':opened.json()['stamp']['policy_epoch'],
                            'branch_rev':opened.json()['stamp']['branch_rev'],'event':{'meta':{
                            'event_id':key,'turn_id':key,'source_id':key,'source_rev':1,'role':'user',
                            'speaker':'u7','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),
                            'modality':'text'},'data':{'kind':'message','stage':'final_input','text':'human bulk'}}})
                        self.assertEqual(added_event.status_code,200,added_event.text)
                    bulk_query={'purpose':'direct_answer','lookup':{'query':'human'},'limit':7,
                                'view':{'mode':'changes','since_version':0}}
                    bulk_hits=[]
                    bulk_clock=None
                    for _ in range(10):
                        page=memory.post(url+'/recall',headers=hm,json=bulk_query)
                        self.assertEqual(page.status_code,200,page.text)
                        if bulk_clock is None:
                            bulk_clock=page.json()['clock']['as_of']
                        self.assertEqual(page.json()['clock']['as_of'],bulk_clock)
                        bulk_hits.extend(page.json()['hits'])
                        cursor=page.json()['next_cursor']
                        if cursor is None:
                            break
                        bulk_query=bulk_query | {'view':{'mode':'changes','since_version':0,'cursor':cursor}}
                    else:
                        self.fail('Combined changes pagination did not terminate')
                    self.assertEqual(len(bulk_hits),38)
                    self.assertEqual(sum(hit['area']=='relation' for hit in bulk_hits),35)
                    self.assertEqual(sum(hit['area']=='profile' for hit in bulk_hits),3)
                    self.assertEqual(len({(hit['area'],hit['evidence']['ref']['id']) for hit in bulk_hits}),38)
                    owner_bulk_query={'purpose':'owner_view','lookup':{'query':'human'},'limit':7,
                                      'view':{'mode':'changes','since_version':0}}
                    owner_bulk_hits=[]
                    owner_bulk_clock=None
                    for _ in range(10):
                        page=memory.post(url+'/recall',headers=hm,json=owner_bulk_query)
                        self.assertEqual(page.status_code,200,page.text)
                        if owner_bulk_clock is None:
                            owner_bulk_clock=page.json()['clock']['as_of']
                        self.assertEqual(page.json()['clock']['as_of'],owner_bulk_clock)
                        owner_bulk_hits.extend(page.json()['hits'])
                        cursor=page.json()['next_cursor']
                        if cursor is None:
                            break
                        owner_bulk_query=owner_bulk_query | {'view':{'mode':'changes','since_version':0,'cursor':cursor}}
                    else:
                        self.fail('Owner changes pagination did not terminate')
                    self.assertEqual(len(owner_bulk_hits),38)
                    self.assertEqual(sum(hit['area']=='relation' for hit in owner_bulk_hits),35)
                    self.assertEqual(sum(hit['area']=='profile' for hit in owner_bulk_hits),3)
                    self.assertEqual(len({(hit['area'],hit['evidence']['ref']['id']) for hit in owner_bulk_hits}),38)
                    owner_query={'purpose':'owner_view','lookup':{'query':'human.name'},'filters':{'area':'profile'}}
                    owner=memory.post(url+'/recall',headers=hm,json=owner_query)
                    self.assertEqual(owner.status_code,200,owner.text)
                    self.assertEqual(len(owner.json()['hits']),1)
                    self.assertIn('Ира',owner.json()['hits'][0]['text'])
                    exact_owner=memory.post(url+'/recall',headers=hm,json=owner_query | {'lookup':{'by_refs':[
                        {'authority':'service','id':name.json()['claim_id'],'rev':2}]}})
                    self.assertEqual(exact_owner.status_code,200,exact_owner.text)
                    self.assertEqual(exact_owner.json()['hits'][0]['record_id'],name.json()['claim_id'])
                    hidden_other=memory.post(other_url+'/recall',headers=other_headers,json=owner_query)
                    self.assertEqual(hidden_other.status_code,200,hidden_other.text)
                    self.assertEqual(hidden_other.json()['hits'],[])
                    other_edit=profile.post('/v1/users/u7/claims/'+other_added.json()['claim_id']+'/changes',
                        headers={'Authorization':'Bearer '+other_profile,'Idempotency-Key':'owner-barrier-edit'},
                        json={'action':'replace','expected_profile_version':other_added.json()['profile_version'],
                              'expected_revision':1,'input':{'fact':{'field':'human.length','value':'compact',
                              'kind':'stated_preference'},'basis':{'type':'setting','form_id':'owner-barrier-edit'}}})
                    self.assertEqual(other_edit.status_code,200,other_edit.text)
                    from services.memory.profile_owner_recall import _owner_snapshot as parallel_snapshot
                    barrier=Barrier(2,timeout=10)
                    calls_by_thread=local()
                    def synchronize_first_owner_read(*args):
                        snapshot=parallel_snapshot(*args)
                        count=getattr(calls_by_thread,'count',0)
                        calls_by_thread.count=count+1
                        if count==0:
                            barrier.wait()
                        return snapshot
                    def parallel_owner_read():
                        return memory.post(other_url+'/recall',headers=other_headers,json=owner_query | {
                            'lookup':{'query':'human.length'}})
                    with patch('services.memory.profile_owner_recall._owner_snapshot',side_effect=synchronize_first_owner_read):
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            concurrent=list(pool.map(lambda _: parallel_owner_read(),range(2)))
                    self.assertTrue(all(result.status_code in (200,409) for result in concurrent),
                                    [(result.status_code,result.text) for result in concurrent])
                    successes=[result for result in concurrent if result.status_code==200]
                    self.assertTrue(successes)
                    other_fresh=successes[0]
                    self.assertEqual(other_fresh.status_code,200,other_fresh.text)
                    self.assertEqual(other_fresh.json()['stamp']['version'],hidden_other.json()['stamp']['version']+1)
                    self.assertTrue(all(result.json()['stamp']['version']==other_fresh.json()['stamp']['version']
                                        for result in successes))
                    self.assertIn('compact',other_fresh.json()['hits'][0]['text'])
                    earlier=memory.post(url+'/recall',headers=hm,json=owner_query | {'filters':{
                        'area':'profile','event_before':changed_name.json()['revised_at']}})
                    self.assertEqual(earlier.status_code,200,earlier.text)
                    self.assertEqual(earlier.json()['hits'],[])
                    forbidden=memory.post(url+'/recall',headers={'Authorization':'Bearer profile-readonly-token'},
                                          json=owner_query)
                    self.assertEqual(forbidden.status_code,403,forbidden.text)
                    mixed_owner=memory.post(url+'/recall',headers=hm,json=owner_query | {'filters':{}})
                    self.assertEqual(mixed_owner.status_code,200,mixed_owner.text)
                    self.assertEqual(len(mixed_owner.json()['hits']),1)
                    from services.memory.profile_owner_recall import _owner_snapshot as owner_snapshot
                    calls=[]
                    def change_between_owner_reads(*args):
                        if calls:
                            revised=profile.post('/v1/users/u7/claims/'+name.json()['claim_id']+'/changes',
                                headers=hp | {'Idempotency-Key':'owner-read-race'},json={'action':'replace',
                                  'expected_profile_version':delayed[-1]['profile_version'],'expected_revision':2,
                                  'input':{'fact':{'field':'human.name','value':'Нина','kind':'stated_fact'},
                                           'basis':{'type':'setting','form_id':'owner-read-race'}}})
                            self.assertEqual(revised.status_code,200,revised.text)
                        calls.append(1)
                        return owner_snapshot(*args)
                    with patch('services.memory.profile_owner_recall._owner_snapshot',side_effect=change_between_owner_reads):
                        raced=memory.post(url+'/recall',headers=hm,json=owner_query)
                    self.assertEqual(raced.status_code,409,raced.text)
                    self.assertNotIn('Ира',raced.text)
                    policy=profile.put('/v1/users/u7/access',headers=hp | {'Idempotency-Key':'hide-owner-name'},json={
                        'expected_profile_version':delayed[-1]['profile_version']+1,
                        'access':{'readers':{'mode':'product_policy'},'allow_group':False,
                                  'excluded_fields':['human.name']}})
                    self.assertEqual(policy.status_code,200,policy.text)
                    direct=memory.post(url+'/recall',headers=hm,json=owner_query | {'purpose':'direct_answer'})
                    self.assertEqual(direct.status_code,200,direct.text)
                    self.assertEqual(direct.json()['hits'],[])
                    owner_hidden=memory.post(url+'/recall',headers=hm,json=owner_query)
                    self.assertEqual(owner_hidden.status_code,200,owner_hidden.text)
                    self.assertIn('Нина',owner_hidden.json()['hits'][0]['text'])
                    from services.memory.profile_owner_recall import owner_pages as real_owner_pages
                    def old_owner(*args,**kwargs):
                        for version,items in real_owner_pages(*args,**kwargs):
                            yield version,[{k:v for k,v in item.items() if k!='revised_at'} for item in items]
                    with patch('services.memory.profile_owner_recall.owner_pages',side_effect=old_owner):
                        legacy=memory.post(url+'/recall',headers=hm,json=owner_query)
                    self.assertEqual(legacy.status_code,503,legacy.text)
                    self.assertNotIn('Нина',legacy.text)
                    erased=profile.post('/v1/users/u7/claims/'+name.json()['claim_id']+'/changes',
                        headers=hp | {'Idempotency-Key':'owner-forget'},json={'action':'forget',
                            'expected_profile_version':policy.json()['profile_version'],'expected_revision':3})
                    self.assertEqual(erased.status_code,200,erased.text)
                    forgotten=memory.post(url+'/recall',headers=hm,json=owner_query)
                    self.assertEqual(forgotten.status_code,200,forgotten.text)
                    self.assertEqual(forgotten.json()['hits'],[])
                    from services.user_profile.publish_dictionary import publish_dictionary
                    with psycopg.connect(pd) as db:
                        revision,fields=db.execute('''SELECT revision,fields FROM profile_dictionary_revisions
                            WHERE app_id=%s AND is_current''',(app,)).fetchone()
                        fields=[field | {'accept_hypothesis':True} if field['field']=='human.goal' else field
                                for field in fields]
                        publish_dictionary(db,{'app_id':app,'expected_revision':revision,'fields':fields})
                    candidate=profile.post('/v1/users/u7/claims',headers=hp | {'Idempotency-Key':'owner-candidate'},
                        json={'expected_profile_version':erased.json()['profile_version'],'input':{'fact':{
                            'field':'human.goal','value':'астробиология','kind':'hypothesis'},
                            'basis':{'type':'setting','form_id':'candidate'}}})
                    self.assertEqual(candidate.status_code,201,candidate.text)
                    self.assertEqual(candidate.json()['state'],'candidate')
                    candidate_query={'purpose':'owner_view','lookup':{'query':'астробиология'},
                                     'filters':{'area':'profile','kinds':['hypothesis']}}
                    owner_candidate=memory.post(url+'/recall',headers=hm,json=candidate_query)
                    self.assertEqual(owner_candidate.status_code,200,owner_candidate.text)
                    claim=json.loads(owner_candidate.json()['hits'][0]['text'])
                    self.assertEqual((claim['state'],claim['claim_kind']),('candidate','hypothesis'))
                    agent_candidate=memory.post(url+'/recall',headers=hm,json=candidate_query | {'purpose':'direct_answer'})
                    self.assertEqual(agent_candidate.status_code,200,agent_candidate.text)
                    self.assertEqual(agent_candidate.json()['hits'],[])
                    historic_query=candidate_query | {'view':{'mode':'known','known_at':candidate.json()['revised_at']}}
                    historic_owner=memory.post(url+'/recall',headers=hm,json=historic_query)
                    self.assertEqual(historic_owner.status_code,200,historic_owner.text)
                    self.assertEqual(json.loads(historic_owner.json()['hits'][0]['text'])['state'],'candidate')
                    before_candidate=(datetime.fromisoformat(candidate.json()['revised_at'])-
                                      timedelta(microseconds=1)).isoformat()
                    before=memory.post(url+'/recall',headers=hm,json=candidate_query | {
                        'view':{'mode':'known','known_at':before_candidate}})
                    self.assertEqual(before.status_code,200,before.text)
                    self.assertEqual(before.json()['hits'],[])
                    instant=datetime.fromisoformat(candidate.json()['revised_at'])
                    at_query=candidate_query | {'view':{'mode':'at','valid_at':instant.isoformat(),
                                                        'known_at':instant.isoformat()}}
                    at=memory.post(url+'/recall',headers=hm,json=at_query)
                    self.assertEqual(at.status_code,200,at.text)
                    self.assertEqual(len(at.json()['hits']),1)
                    prior=memory.post(url+'/recall',headers=hm,json=candidate_query | {'view':{
                        'mode':'at','valid_at':(instant-timedelta(seconds=10)).isoformat(),'known_at':instant.isoformat()}})
                    self.assertEqual(prior.status_code,200,prior.text)
                    self.assertEqual(prior.json()['hits'],[])
                    between_query=candidate_query | {'view':{'mode':'between','from':before_candidate,
                        'before':(instant+timedelta(seconds=1)).isoformat(),'known_at':instant.isoformat()}}
                    between=memory.post(url+'/recall',headers=hm,json=between_query)
                    self.assertEqual(between.status_code,200,between.text)
                    self.assertEqual(len(between.json()['hits']),1)
                    removed_candidate=profile.post('/v1/users/u7/claims/'+candidate.json()['claim_id']+'/changes',
                        headers=hp | {'Idempotency-Key':'forget-owner-candidate'},json={'action':'forget',
                            'expected_profile_version':candidate.json()['profile_version'],'expected_revision':1})
                    self.assertEqual(removed_candidate.status_code,200,removed_candidate.text)
                    revoked_historic=memory.post(url+'/recall',headers=hm,json=historic_query)
                    self.assertEqual(revoked_historic.status_code,200,revoked_historic.text)
                    self.assertEqual(revoked_historic.json()['hits'],[])
                    for query in (at_query,between_query):
                        revoked=memory.post(url+'/recall',headers=hm,json=query)
                        self.assertEqual(revoked.status_code,200,revoked.text)
                        self.assertEqual(revoked.json()['hits'],[])
                    start=datetime.now(timezone.utc)+timedelta(days=1)
                    end=start+timedelta(days=1)
                    timed=profile.post('/v1/users/u7/claims',headers=hp | {'Idempotency-Key':'owner-timed'},
                        json={'expected_profile_version':removed_candidate.json()['profile_version'],'input':{'fact':{
                            'field':'human.goal','value':'временнаяцель','kind':'stated_fact',
                            'effective_at':start.isoformat(),'effective_until':end.isoformat()},
                            'basis':{'type':'setting','form_id':'timed'}}})
                    self.assertEqual(timed.status_code,201,timed.text)
                    timed_query={'purpose':'owner_view','lookup':{'query':'временнаяцель'},
                                 'filters':{'area':'profile'}}
                    def timed_at(when):
                        response=memory.post(url+'/recall',headers=hm,json=timed_query | {'view':{
                            'mode':'at','valid_at':when.isoformat(),'known_at':timed.json()['revised_at']}})
                        self.assertEqual(response.status_code,200,response.text)
                        return response.json()['hits']
                    self.assertEqual(timed_at(start-timedelta(microseconds=1)),[])
                    self.assertEqual(len(timed_at(start)),1)
                    self.assertEqual(timed_at(end),[])
                    def timed_between(lower,upper):
                        response=memory.post(url+'/recall',headers=hm,json=timed_query | {'view':{
                            'mode':'between','from':lower.isoformat(),'before':upper.isoformat(),
                            'known_at':timed.json()['revised_at']}})
                        self.assertEqual(response.status_code,200,response.text)
                        return response.json()['hits']
                    self.assertEqual(timed_between(start-timedelta(seconds=1),start),[])
                    self.assertEqual(len(timed_between(start,end)),1)
                    self.assertEqual(timed_between(end,end+timedelta(seconds=1)),[])
                    correction=profile.post('/v1/users/u7/claims/'+timed.json()['claim_id']+'/changes',
                        headers=hp | {'Idempotency-Key':'owner-timed-correction'},json={'action':'replace',
                            'expected_profile_version':timed.json()['profile_version'],'expected_revision':1,
                            'input':{'fact':{'field':'human.goal','value':'новаяцель','kind':'stated_fact',
                                'effective_at':start.isoformat(),'effective_until':end.isoformat()},
                                'basis':{'type':'setting','form_id':'timed-corrected'}}})
                    self.assertEqual(correction.status_code,200,correction.text)
                    self.assertEqual(timed_at(start),[])
                    self.assertEqual(timed_between(start,end),[])
                    corrected=memory.post(url+'/recall',headers=hm,json={'purpose':'owner_view',
                        'lookup':{'query':'новаяцель'},'filters':{'area':'profile'},'view':{
                            'mode':'at','valid_at':start.isoformat(),'known_at':correction.json()['revised_at']}})
                    self.assertEqual(corrected.status_code,200,corrected.text)
                    self.assertEqual(len(corrected.json()['hits']),1)
                    owner_changes={'purpose':'owner_view','lookup':{'query':'human.'},
                        'filters':{'area':'profile'},'limit':1,'view':{'mode':'changes','since_version':0}}
                    first_owner_page=memory.post(url+'/recall',headers=hm,json=owner_changes)
                    self.assertEqual(first_owner_page.status_code,200,first_owner_page.text)
                    owner_cursor=first_owner_page.json()['next_cursor']
                    self.assertIsNotNone(owner_cursor)
                    second_owner_page=memory.post(url+'/recall',headers=hm,json=owner_changes | {'view':{
                        'mode':'changes','since_version':0,'cursor':owner_cursor}})
                    self.assertEqual(second_owner_page.status_code,200,second_owner_page.text)
                    self.assertNotEqual(first_owner_page.json()['hits'][0]['record_id'],
                                        second_owner_page.json()['hits'][0]['record_id'])
                    self.assertEqual(first_owner_page.json()['clock']['as_of'],second_owner_page.json()['clock']['as_of'])
                    after_barrier=memory.post(url+'/recall',headers=hm,json=owner_changes | {'view':{
                        'mode':'changes','since_version':first_owner_page.json()['stamp']['version']}})
                    self.assertEqual(after_barrier.status_code,200,after_barrier.text)
                    self.assertEqual(after_barrier.json()['hits'],[])
                    combined_owner=memory.post(url+'/recall',headers=hm,json={
                        'purpose':'owner_view','lookup':{'query':'human.'},'limit':1,
                        'view':{'mode':'changes','since_version':0}})
                    self.assertEqual(combined_owner.status_code,200,combined_owner.text)
                    self.assertTrue(combined_owner.json()['hits'])
                    self.assertIsNotNone(combined_owner.json()['next_cursor'])
                    changed_query=memory.post(url+'/recall',headers=hm,json=owner_changes | {
                        'lookup':{'query':'цель'},'view':{'mode':'changes','since_version':0,'cursor':owner_cursor}})
                    self.assertEqual(changed_query.status_code,409,changed_query.text)
                    foreign_cursor=memory.post(other_url+'/recall',headers=other_headers,json=owner_changes | {'view':{
                        'mode':'changes','since_version':0,'cursor':owner_cursor}})
                    self.assertEqual(foreign_cursor.status_code,409,foreign_cursor.text)
                    from services.memory.profile_owner_changes import _owner_snapshot as owner_changes_snapshot
                    snapshot_calls=[]
                    def revoke_during_owner_changes(*args):
                        if snapshot_calls:
                            removal=profile.post('/v1/users/u7/claims/'+timed.json()['claim_id']+'/changes',
                                headers=hp | {'Idempotency-Key':'owner-timed-forget'},json={'action':'forget',
                                    'expected_profile_version':correction.json()['profile_version'],'expected_revision':2})
                            self.assertEqual(removal.status_code,200,removal.text)
                        snapshot_calls.append(1)
                        return owner_changes_snapshot(*args)
                    with patch('services.memory.profile_owner_changes._owner_snapshot',side_effect=revoke_during_owner_changes):
                        raced=memory.post(url+'/recall',headers=hm,json=owner_changes)
                    self.assertEqual(raced.status_code,409,raced.text)
                    self.assertNotIn('новаяцель',raced.text)
                    stale=memory.post(url+'/recall',headers=hm,json=owner_changes | {'view':{
                        'mode':'changes','since_version':0,'cursor':owner_cursor}})
                    self.assertEqual(stale.status_code,409,stale.text)
        finally:
            server.should_exit=True
            thread.join(timeout=5)
            sock.close()
