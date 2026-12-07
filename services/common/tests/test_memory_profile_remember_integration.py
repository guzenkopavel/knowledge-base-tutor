"""Profile remember through both real HTTP authorities and independent databases."""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import uvicorn
import requests

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.memory.register_contact import register_contact
from services.user_profile.register_projection import register_projection


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileRememberIntegrationTest(unittest.TestCase):
    def test_remember_recovery_and_revoked_source(self):
        import psycopg
        port=os.environ['TEST_PG_PORT']
        md=f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        pd=f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        app='profile-remember'; token='profile-remember-token'
        credential={'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'backend','tenants':['studio']}
        with psycopg.connect(md) as db:
            migrate(db,'memory')
            register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','profile_integration':True,'profile_evidence':{'enabled':True}},
                'credential':credential | {'permissions':['session.open','event.write','memory.context',
                    'context.read','memory.write_explicit','owner.manage','profile.evidence']}})
            register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u7','persona':'mira',
                'relation':'r1','channel':'web','audience':'private','speakers':[{'role':'user','id':'u7'}]})
        with psycopg.connect(pd) as db:
            migrate(db,'user-profile')
            register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],'config':{},
                'credential':credential | {'permissions':['profile.write','profile.manage','profile.project','memory.invalidate','profile.delegate','profile.erase']}})
            register_subject(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u7'})
            register_projection(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u7',
                'persona':'mira','relation':'r1','channel':'web','audience':'private','scene':None,
                'branch':'main','allow_initiative':False})
            other_token='profile-other-token'
            register(db,{'app_id':'profile-other','config_revision':1,'tenants':['studio'],'config':{},
                'credential':{'sha256':hashlib.sha256(other_token.encode()).hexdigest(), 'principal':'backend',
                              'tenants':['studio'],'permissions':['profile.write','profile.manage','memory.invalidate']}})
            register_subject(db,{'app_id':'profile-other','tenant':'studio','principal':'backend','user':'u7'})
        with patch.dict(os.environ,{'COMPANION_SERVICE':'memory','DATABASE_URL':md}):
            memory=create_app()
        with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':pd}):
            profile=create_app()
        client=TestClient(memory)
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
                routes=Path(tmp)/'routes.json'; routes.write_text(json.dumps({app:{'studio':token}}))
                env={'MEMORY_API_URL':f'http://127.0.0.1:{servers[0][2].getsockname()[1]}',
                     'USER_PROFILE_API_URL':f'http://127.0.0.1:{servers[1][2].getsockname()[1]}',
                     'PROFILE_MEMORY_ROUTES_FILE':str(routes),'MEMORY_PROFILE_ROUTES_FILE':str(routes)}
                with patch.dict(os.environ,env):
                    h={'Authorization':'Bearer '+token}
                    opened=client.post('/v1/sessions',headers=h | {'Idempotency-Key':'open'},json={
                        'client_session':'c','select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}})
                    self.assertEqual(opened.status_code,200,opened.text)
                    session=opened.json(); url='/v1/sessions/'+session['session_id']
                    event=client.post(url+'/events',headers=h | {'Idempotency-Key':'event'},json={
                        'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                        'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e','turn_id':'t',
                        'source_id':'s','source_rev':1,'role':'user','speaker':'u7','origin':'conversation',
                        'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                        'data':{'kind':'message','stage':'final_input','text':'Я играю на альте'}}})
                    self.assertEqual(event.status_code,200,event.text)
                    ref=event.json()['source']
                    command={'op':'remember','area':'profile','write_ref':session['write_ref'],
                        'fact':{'field':'music.instrument','kind':'stated_fact','value':'альт'},'basis':{'refs':[ref]}}
                    headers=h | {'Idempotency-Key':'remember'}
                    # The owner's real HTTP response is dropped only after its
                    # 201 commit; Memory must recover the same durable intention.
                    from services.common.tests.drop_response_proxy import drop_first_response
                    owner_root=env['USER_PROFILE_API_URL']
                    memory_root=env['MEMORY_API_URL']
                    with drop_first_response(owner_root, '/v1/internal/users/u7/delegated-claims', 201) as (proxy, dropped):
                        with patch.dict(os.environ, {'USER_PROFILE_API_URL':proxy}):
                            lost=requests.post(memory_root+url+'/commands',headers=headers,json=command,timeout=20)
                        self.assertEqual(dropped,[201])
                    self.assertEqual(lost.status_code,503,lost.text)
                    with psycopg.connect(md) as db:
                        db.execute("UPDATE memory_profile_delegation_intents SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s AND client_key='remember'",(app,))
                    with psycopg.connect(pd) as db:
                        db.execute("UPDATE user_profile_intentions SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s AND operation='addUserClaim'",(app,))
                    recovered=requests.post(memory_root+url+'/commands',headers=headers,json=command,timeout=20)
                    self.assertEqual(recovered.status_code,200,recovered.text)
                    self.assertEqual(client.post(url+'/commands',headers=headers,json=command).json(),recovered.json())
                    with psycopg.connect(md) as db:
                        intents=db.execute('''SELECT owner_key FROM memory_profile_delegation_intents
                          WHERE app_id=%s AND client_key='remember' ''',(app,)).fetchall()
                        self.assertEqual(len(intents),1)
                    with psycopg.connect(pd) as db:
                        self.assertEqual(db.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s',(app,)).fetchone()[0],1)
                        receipts=db.execute('''SELECT intention_key,response FROM user_profile_delegated_receipts
                          WHERE app_id=%s AND operation='addUserClaim' ''',(app,)).fetchall()
                        self.assertEqual(len(receipts),1)
                        self.assertEqual(receipts[0][0],intents[0][0])
                        self.assertEqual(receipts[0][1]['claim_id'],recovered.json()['record_id'])
                    # A committed pre-extract-v1 operation is discoverable
                    # through the new fence without issuing a second write.
                    from services.memory.profile_mutation_client import fence_extraction
                    resolution=fence_extraction(app,'studio','u7',intents[0][0],protocol='durable-v1')
                    self.assertEqual(resolution['state'],'committed')
                    self.assertEqual(resolution['receipt']['claim_id'],recovered.json()['record_id'])
                    ctx=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t2',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(ctx.status_code,200,ctx.text)
                    self.assertIn('альт',ctx.json()['rendered'])
                    event2=client.post(url+'/events',headers=h | {'Idempotency-Key':'event2'},json={
                        'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                        'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e2','turn_id':'t2',
                        'source_id':'s2','source_rev':1,'role':'user','speaker':'u7','origin':'conversation',
                        'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                        'data':{'kind':'message','stage':'final_input','text':'Поправка: я играю на виолончели'}}})
                    self.assertEqual(event2.status_code,200,event2.text)
                    ref2=event2.json()['source']
                    revision={'op':'revise','area':'profile','if_version':event2.json()['stamp']['version'],
                        'record_id':recovered.json()['record_id'],'write_ref':session['write_ref'],
                        'fact':{'field':'music.instrument','kind':'stated_fact','value':'виолончель'},'basis':{'refs':[ref2]}}
                    revise_headers=h | {'Idempotency-Key':'revise'}
                    with patch('services.memory.profile_delegation.complete',side_effect=psycopg.OperationalError('crash')):
                        lost_revision=client.post(url+'/commands',headers=revise_headers,json=revision)
                    self.assertEqual(lost_revision.status_code,503,lost_revision.text)
                    with psycopg.connect(md) as db:
                        db.execute("UPDATE memory_profile_delegation_intents SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s AND client_key='revise'",(app,))
                    with psycopg.connect(pd) as db:
                        db.execute("UPDATE user_profile_intentions SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s AND operation LIKE 'changeUserClaim:%%'",(app,))
                    revised=client.post(url+'/commands',headers=revise_headers,json=revision)
                    self.assertEqual(revised.status_code,200,revised.text)
                    self.assertEqual(revised.json()['record_id'],recovered.json()['record_id'])
                    self.assertEqual(revised.json()['record_rev'],2)
                    self.assertEqual(client.post(url+'/commands',headers=revise_headers,json=revision).json(),revised.json())
                    stale=client.post(url+'/commands',headers=h | {'Idempotency-Key':'stale-revise'},json=revision)
                    self.assertEqual(stale.status_code,409,stale.text)
                    old_packet=client.post(url+'/turn-inputs',headers=h,json={
                        'turn_id':'t2','packet_id':ctx.json()['packet_id']})
                    self.assertEqual(old_packet.status_code,409,old_packet.text)
                    corrected=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t3',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(corrected.status_code,200,corrected.text)
                    profile_blocks=[block['text'] for block in corrected.json()['blocks'] if block['area']=='profile']
                    self.assertTrue(any('виолончель' in block for block in profile_blocks),profile_blocks)
                    self.assertFalse(any('альт' in block for block in profile_blocks),profile_blocks)
                    forgotten=client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-source'},json={
                        'op':'forget','if_version':corrected.json()['stamp']['version'],'area':'relation','target':{'source':ref}})
                    self.assertEqual(forgotten.status_code,200,forgotten.text)
                    replay=client.post(url+'/commands',headers=headers,json=command)
                    self.assertIn(replay.status_code,(403,409),replay.text)
                    after_old=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t4',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(after_old.status_code,200,after_old.text)
                    self.assertTrue(any('виолончель' in b['text'] for b in after_old.json()['blocks'] if b['area']=='profile'))
                    forgotten2=client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-source2'},json={
                        'op':'forget','if_version':after_old.json()['stamp']['version'],'area':'relation','target':{'source':ref2}})
                    self.assertEqual(forgotten2.status_code,200,forgotten2.text)
                    stale_revision=client.post(url+'/commands',headers=revise_headers,json=revision)
                    self.assertIn(stale_revision.status_code,(403,409),stale_revision.text)
                    current=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t5',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(current.status_code,200,current.text)
                    self.assertNotIn('альт',current.json()['rendered'])
                    self.assertNotIn('виолончель',current.json()['rendered'])
                    # A private owner setting is manageable even when it is
                    # excluded from all conversational projections.
                    owner=TestClient(profile)
                    claims='/v1/users/u7/claims'
                    listed=owner.get(claims,headers=h)
                    self.assertEqual(listed.status_code,200,listed.text)
                    wrong=owner.get(claims,headers=h | {'X-Expected-App':'other','X-Expected-Tenant':'studio'})
                    self.assertEqual(wrong.status_code,403,wrong.text)
                    created=owner.post(claims,headers=h | {'Idempotency-Key':'hidden-create'},json={
                        'expected_profile_version':listed.json()['profile_version'],
                        'input':{'fact':{'field':'music.instrument','kind':'stated_fact','value':'флейта'},
                                 'basis':{'type':'setting','form_id':'hidden-form'}}})
                    self.assertEqual(created.status_code,201,created.text)
                    access=owner.put('/v1/users/u7/access',headers=h | {'Idempotency-Key':'hide'},json={
                        'expected_profile_version':created.json()['profile_version'],
                        'access':{'readers':{'mode':'product_policy'},'allow_group':False,
                                  'excluded_fields':['music.instrument']}})
                    self.assertEqual(access.status_code,200,access.text)
                    hidden=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t6',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(hidden.status_code,200,hidden.text)
                    self.assertNotIn('флейта',hidden.json()['rendered'])
                    mention=client.post(url+'/commands',headers=h | {'Idempotency-Key':'hidden-mention'},json={
                        'op':'set_mention','if_version':hidden.json()['stamp']['version'],'area':'profile',
                        'record_id':created.json()['claim_id'],'initiative':'allow'})
                    self.assertEqual(mention.status_code,200,mention.text)
                    event3=client.post(url+'/events',headers=h | {'Idempotency-Key':'hidden-event'},json={
                        'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                        'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e3','turn_id':'t7',
                        'source_id':'s3','source_rev':1,'role':'user','speaker':'u7','origin':'conversation',
                        'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                        'data':{'kind':'message','stage':'final_input','text':'Я играю на кларнете'}}})
                    self.assertEqual(event3.status_code,200,event3.text)
                    hidden_revision=client.post(url+'/commands',headers=h | {'Idempotency-Key':'hidden-revise'},json={
                        'op':'revise','area':'profile','if_version':event3.json()['stamp']['version'],
                        'record_id':created.json()['claim_id'],'write_ref':session['write_ref'],
                        'fact':{'field':'music.instrument','kind':'stated_fact','value':'кларнет'},
                        'basis':{'refs':[event3.json()['source']]}})
                    self.assertEqual(hidden_revision.status_code,200,hidden_revision.text)
                    self.assertEqual(hidden_revision.json()['record_rev'],3)
                    hidden_again=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t8',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(hidden_again.status_code,200,hidden_again.text)
                    self.assertFalse(any('кларнет' in b['text'] for b in hidden_again.json()['blocks'] if b['area']=='profile'))
                    remove_hidden={'op':'forget','if_version':hidden_again.json()['stamp']['version'],'area':'profile',
                                   'target':{'record_id':created.json()['claim_id']}}
                    with patch('services.memory.profile_delegation.complete',side_effect=psycopg.OperationalError('crash')):
                        lost_hidden=client.post(url+'/commands',headers=h | {'Idempotency-Key':'hidden-forget'},json=remove_hidden)
                    self.assertEqual(lost_hidden.status_code,503,lost_hidden.text)
                    removed=client.post(url+'/commands',headers=h | {'Idempotency-Key':'hidden-forget'},json=remove_hidden)
                    self.assertEqual(removed.status_code,200,removed.text)
                    self.assertEqual(client.post(url+'/commands',headers=h | {'Idempotency-Key':'hidden-forget'},json=remove_hidden).json(),removed.json())
                    self.assertNotIn(created.json()['claim_id'],[item['claim_id'] for item in owner.get(claims,headers=h).json()['items']])
                    owner_version=owner.get(claims,headers=h).json()['profile_version']
                    restored_access=owner.put('/v1/users/u7/access',headers=h | {'Idempotency-Key':'show'},json={
                        'expected_profile_version':owner_version,
                        'access':{'readers':{'mode':'product_policy'},'allow_group':False,'excluded_fields':[]}})
                    self.assertEqual(restored_access.status_code,200,restored_access.text)
                    inline={'id':'inline1','rev':1,'speaker':'u7','origin':'form',
                            'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'Я играю на флейте'}
                    inline_command={'op':'remember','area':'profile','write_ref':session['write_ref'],
                        'fact':{'field':'music.instrument','kind':'stated_fact','value':'флейта'},
                        'basis':{'inline':inline}}
                    with patch('services.memory.profile_delegation.attach_inline_proof',side_effect=psycopg.OperationalError('crash')):
                        interrupted=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-remember'},json=inline_command)
                    self.assertEqual(interrupted.status_code,503,interrupted.text)
                    conflicting=inline_command | {'fact':{'field':'music.instrument','kind':'stated_fact','value':'арфа'}}
                    conflict=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-remember'},json=conflicting)
                    self.assertEqual(conflict.status_code,409,conflict.text)
                    with patch('services.memory.profile_delegation.complete',side_effect=psycopg.OperationalError('crash')):
                        owner_committed=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-remember'},json=inline_command)
                    self.assertEqual(owner_committed.status_code,503,owner_committed.text)
                    inline_saved=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-remember'},json=inline_command)
                    self.assertEqual(inline_saved.status_code,200,inline_saved.text)
                    self.assertEqual(inline_saved.json()['source']['rev'],1)
                    self.assertEqual(client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-remember'},json=inline_command).json(),inline_saved.json())
                    before_inline=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t9',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(before_inline.status_code,200,before_inline.text)
                    self.assertTrue(any('флейта' in b['text'] for b in before_inline.json()['blocks'] if b['area']=='profile'))
                    disallowed=inline_command | {'basis':{'inline':inline | {'id':'import1','origin':'import'}}}
                    denied=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-import'},json=disallowed)
                    self.assertEqual(denied.status_code,403,denied.text)
                    inline2=inline | {'rev':2,'origin':'conversation','text':'Поправка: я играю на кларнете'}
                    corrected_inline={'op':'revise','area':'profile','if_version':before_inline.json()['stamp']['version'],
                        'record_id':inline_saved.json()['record_id'],'write_ref':session['write_ref'],
                        'fact':{'field':'music.instrument','kind':'stated_fact','value':'кларнет'},
                        'basis':{'inline':inline2}}
                    inline_revised=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-revise'},json=corrected_inline)
                    self.assertEqual(inline_revised.status_code,200,inline_revised.text)
                    self.assertEqual(inline_revised.json()['source']['id'],inline_saved.json()['source']['id'])
                    self.assertEqual(inline_revised.json()['source']['rev'],2)
                    self.assertIn(client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-remember'},json=inline_command).status_code,(403,409))
                    after_inline=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t10',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(after_inline.status_code,200,after_inline.text)
                    profile_text=' '.join(b['text'] for b in after_inline.json()['blocks'] if b['area']=='profile')
                    self.assertIn('кларнет',profile_text)
                    self.assertNotIn('флейта',profile_text)
                    inline_forgot=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-forget'},json={
                        'op':'forget','area':'relation','if_version':after_inline.json()['stamp']['version'],
                        'target':{'source':inline_revised.json()['source']}})
                    self.assertEqual(inline_forgot.status_code,200,inline_forgot.text)
                    self.assertIn(client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-revise'},json=corrected_inline).status_code,(403,409))
                    after_forget=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t11',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(after_forget.status_code,200,after_forget.text)
                    self.assertFalse(any('кларнет' in b['text'] for b in after_forget.json()['blocks'] if b['area']=='profile'))
                    race_command=inline_command | {'basis':{'inline':inline | {'id':'inline-race'}}}
                    with psycopg.connect(pd) as db:
                        count_before=db.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s',(app,)).fetchone()[0]
                    with patch('services.memory.profile_delegation.attach_inline_proof',side_effect=psycopg.OperationalError('crash')):
                        staged=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-race'},json=race_command)
                    self.assertEqual(staged.status_code,503,staged.text)
                    with psycopg.connect(md) as db:
                        staged_ref=db.execute('SELECT service_id,current_rev FROM memory_event_sources WHERE app_id=%s AND source_id=%s',
                                              (app,'inline-race')).fetchone()
                        staged_version=db.execute('SELECT version FROM memory_subject_versions WHERE app_id=%s AND user_id=%s',
                                                  (app,'u7')).fetchone()[0]
                    revoked=client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-race-revoke'},json={
                        'op':'forget','area':'relation','if_version':staged_version,
                        'target':{'source':{'authority':'service','id':staged_ref[0],'rev':staged_ref[1]}}})
                    self.assertEqual(revoked.status_code,200,revoked.text)
                    self.assertIn(client.post(url+'/commands',headers=h | {'Idempotency-Key':'inline-race'},json=race_command).status_code,(403,409))
                    with psycopg.connect(pd) as db:
                        self.assertEqual(db.execute('SELECT count(*) FROM user_profile_claims WHERE app_id=%s',(app,)).fetchone()[0],count_before)
                    refs=[]
                    for number in (4,5):
                        item=client.post(url+'/events',headers=h | {'Idempotency-Key':f'pair-event-{number}'},json={
                            'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                            'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':f'e{number}',
                            'turn_id':f't{number+10}','source_id':f's{number}','source_rev':1,'role':'user',
                            'speaker':'u7','origin':'conversation','at':datetime.now(timezone.utc).isoformat(),
                            'modality':'text'},'data':{'kind':'message','stage':'final_input',
                            'text':'Я играю на фаготе'}}})
                        self.assertEqual(item.status_code,200,item.text)
                        refs.append(item.json()['source'])
                    pair=client.post(url+'/commands',headers=h | {'Idempotency-Key':'pair-remember'},json={
                        'op':'remember','area':'profile','write_ref':session['write_ref'],
                        'fact':{'field':'music.instrument','kind':'stated_fact','value':'фагот'},'basis':{'refs':refs}})
                    self.assertEqual(pair.status_code,200,pair.text)
                    snapshot_body={'purpose':'direct_answer','turn_id':'pair-snapshot',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}}
                    old_snapshot=client.post(url+'/context',headers=h,json=snapshot_body)
                    self.assertEqual(old_snapshot.status_code,200,old_snapshot.text)
                    self.assertTrue(any('фагот' in b['text'] for b in old_snapshot.json()['blocks']
                                        if b['area']=='profile'))
                    one={'op':'forget','area':'profile','if_version':pair.json()['stamp']['version'],'target':{'source':refs[0]}}
                    from services.memory.profile_source_forget import send_notice as real_send
                    def lost_notice(*args):
                        real_send(*args)
                        raise requests.ReadTimeout('lost after owner commit')
                    with patch('services.memory.profile_source_forget.send_notice',side_effect=lost_notice):
                        uncertain=client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-profile-source-1'},json=one)
                    self.assertEqual(uncertain.status_code,503,uncertain.text)
                    stale=client.post(url+'/context',headers=h,json=snapshot_body | {
                        'anchor_packet_id':old_snapshot.json()['packet_id']})
                    self.assertEqual((stale.status_code,stale.json()['code']),(409,'stale_context'))
                    with psycopg.connect(md) as db:
                        db.execute("UPDATE memory_intentions SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s AND key=%s",(app,'forget-profile-source-1'))
                        db.execute("UPDATE memory_profile_source_forget_intents SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s AND client_key=%s",(app,'forget-profile-source-1'))
                    with psycopg.connect(pd) as db:
                        db.execute("UPDATE user_profile_intentions SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s AND operation='invalidateSource'",(app,))
                    still=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t20',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(still.status_code,200,still.text)
                    self.assertTrue(any('фагот' in b['text'] for b in still.json()['blocks'] if b['area']=='profile'))
                    first_removed=client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-profile-source-1'},json=one)
                    self.assertEqual(first_removed.status_code,200,first_removed.text)
                    with patch('services.memory.profile_source_forget.send_notice',side_effect=requests.ConnectionError('owner down')):
                        self.assertEqual(client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-profile-source-1'},json=one).json(),first_removed.json())
                    with psycopg.connect(pd) as db:
                        before_second=db.execute('SELECT count(*) FROM user_profile_source_events WHERE app_id=%s',(app,)).fetchone()[0]
                    two={'op':'forget','area':'profile','if_version':still.json()['stamp']['version'],'target':{'source':refs[1]}}
                    second_removed=client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-profile-source-2'},json=two)
                    self.assertEqual(second_removed.status_code,200,second_removed.text)
                    stale_second=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t20',
                        'budget':{'tokens':1024,'encoding':'o200k_base'},'anchor_packet_id':still.json()['packet_id']})
                    self.assertEqual((stale_second.status_code,stale_second.json()['code']),(409,'stale_context'))
                    with psycopg.connect(pd) as db:
                        self.assertEqual(db.execute('SELECT count(*) FROM user_profile_source_events WHERE app_id=%s',(app,)).fetchone()[0],before_second+1)
                    gone=client.post(url+'/context',headers=h,json={'purpose':'direct_answer','turn_id':'t21',
                        'budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(gone.status_code,200,gone.text)
                    self.assertNotIn('фагот',gone.json()['rendered'])
                    no_proof=client.post(url+'/events',headers=h | {'Idempotency-Key':'no-proof-event'},json={
                        'write_ref':session['write_ref'],'policy_epoch':session['stamp']['policy_epoch'],
                        'branch_rev':session['stamp']['branch_rev'],'event':{'meta':{'event_id':'e6','turn_id':'t22',
                        'source_id':'s6','source_rev':1,'role':'user','speaker':'u7','origin':'conversation',
                        'at':datetime.now(timezone.utc).isoformat(),'modality':'text'},
                        'data':{'kind':'message','stage':'final_input','text':'Временная заметка'}}})
                    self.assertEqual(no_proof.status_code,200,no_proof.text)
                    empty_command={'op':'forget','area':'profile','if_version':no_proof.json()['stamp']['version'],
                                   'target':{'source':no_proof.json()['source']}}
                    routes.write_text(json.dumps({app:{'studio':other_token}}))
                    wrong_route=client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-empty-profile-source'},json=empty_command)
                    self.assertEqual(wrong_route.status_code,503,wrong_route.text)
                    routes.write_text(json.dumps({app:{'studio':token}}))
                    with psycopg.connect(md) as db:
                        db.execute('UPDATE memory_pair_policies SET read_enabled=false WHERE app_id=%s AND user_id=%s',(app,'u7'))
                    empty_forget=client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-empty-profile-source'},json=empty_command)
                    self.assertEqual(empty_forget.status_code,200,empty_forget.text)
                    with patch('services.memory.profile_source_forget.requests.get',side_effect=requests.ConnectionError('owner down')):
                        self.assertEqual(client.post(url+'/commands',headers=h | {'Idempotency-Key':'forget-empty-profile-source'},json=empty_command).json(),empty_forget.json())
                    wrong_access=owner.get('/v1/users/u7/access',headers=h | {'X-Expected-App':'other','X-Expected-Tenant':'studio'})
                    self.assertEqual(wrong_access.status_code,403,wrong_access.text)
                    version=owner.get('/v1/users/u7/access',headers=h).json()['profile_version']
                    delegated_url='/v1/internal/users/u7/delegated-claims'
                    delegated_headers=h | {'Idempotency-Key':'durable-owner','X-Expected-App':app,
                        'X-Expected-Tenant':'studio','X-Profile-Delegation':'durable-v1'}
                    delegated_body={'expected_profile_version':version,'input':{
                        'fact':{'field':'music.instrument','kind':'stated_fact','value':'арфа'},
                        'basis':{'type':'setting','form_id':'durable-owner-form'}}}
                    denied_delegation=owner.post(delegated_url,headers={
                        'Authorization':'Bearer '+other_token,'Idempotency-Key':'denied',
                        'X-Expected-App':'profile-other','X-Expected-Tenant':'studio',
                        'X-Profile-Delegation':'durable-v1'},json=delegated_body)
                    self.assertEqual(denied_delegation.status_code,403,denied_delegation.text)
                    owner_root=f'http://127.0.0.1:{servers[1][2].getsockname()[1]}'
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        parallel=list(pool.map(lambda _:requests.post(owner_root+delegated_url,headers=delegated_headers,
                                                                     json=delegated_body,timeout=20),range(2)))
                    self.assertEqual([response.status_code for response in parallel],[201,201])
                    self.assertEqual(parallel[0].json(),parallel[1].json())
                    saved_owner=parallel[0]
                    self.assertEqual(saved_owner.status_code,201,saved_owner.text)
                    with psycopg.connect(pd) as db:
                        db.execute("UPDATE user_profile_intentions SET created_at=clock_timestamp()-interval '48 hours' WHERE app_id=%s AND intention_key='durable-owner'",(app,))
                    self.assertEqual(owner.post(delegated_url,headers=delegated_headers,json=delegated_body).json(),saved_owner.json())
                    erased=owner.post('/v1/users/u7/erasure',headers=h | {'Idempotency-Key':'erase-profile'},json={
                        'expected_profile_version':saved_owner.json()['profile_version']})
                    self.assertEqual(erased.status_code,200,erased.text)
                    self.assertEqual(owner.post(delegated_url,headers=delegated_headers,json=delegated_body).status_code,422)
                    with psycopg.connect(pd) as db:
                        barrier=db.execute("SELECT erased,response FROM user_profile_delegated_receipts WHERE app_id=%s AND intention_key='durable-owner'",(app,)).fetchone()
                        self.assertEqual(barrier,(True,None))
        finally:
            for server,_,_ in servers: server.should_exit=True
            for _,thread,sock in servers:
                thread.join(timeout=5); sock.close()
