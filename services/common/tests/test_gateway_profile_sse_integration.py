"""A client packet must stop streaming after a profile-owner change."""
import hashlib
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import tempfile
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch

import requests
import uvicorn
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.common.register_subject import register_subject
from services.memory.register_contact import register_contact
from services.user_profile.register_projection import register_projection


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class GatewayProfileSSETest(unittest.TestCase):
    def test_profile_correction_stops_combined_stream(self):
        import psycopg
        port=os.environ['TEST_PG_PORT']
        md=f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory'
        pd=f'postgresql://companion_user_profile:test-user@127.0.0.1:{port}/companion_user_profile'
        app='gateway-profile-race'
        def cred(token,permissions):
            return {'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'backend',
                    'tenants':['studio'],'permissions':permissions}
        with psycopg.connect(md) as db:
            migrate(db,'memory')
            register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
                'config':{'memory_mode':'standard','profile_integration':True},
                'credential':cred('gateway-profile-memory',['session.open','memory.context','context.read','model.proxy','event.write'])})
            register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private',
                'speakers':[{'role':'user','id':'u'},{'role':'persona','id':'p'}]})
        with psycopg.connect(pd) as db:
            migrate(db,'user-profile')
            register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],'config':{},
                'credential':cred('gateway-profile-owner',['profile.write','profile.manage','profile.project'])})
            register_subject(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u'})
            register_projection(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u',
                'persona':'p','relation':'r','channel':'web','audience':'private','scene':None,
                'branch':'main','allow_initiative':False})
        release=Event(); first_gate=Event(); first_gate.set(); arrived=Event(); gate_expired=Event()
        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200); self.send_header('Content-Type','text/event-stream')
                self.send_header('Connection','close'); self.end_headers()
                def emit(text,finish=None):
                    item={'object':'chat.completion.chunk','choices':[{'index':0,'delta':{'content':text},'finish_reason':finish}]}
                    self.wfile.write(b'data: '+json.dumps(item).encode()+b'\n\n'); self.wfile.flush()
                try:
                    arrived.set()
                    if not first_gate.wait(15): gate_expired.set()
                    emit('first'); release.wait(15); emit('second'); emit('', 'stop')
                    self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()
                except (BrokenPipeError,ConnectionResetError):
                    pass
            def log_message(self,*_args): pass
        provider=ThreadingHTTPServer(('127.0.0.1',0),Provider)
        provider_thread=Thread(target=provider.serve_forever,daemon=True); provider_thread.start()
        servers=[]
        def start(application):
            sock=socket.socket(); sock.bind(('127.0.0.1',0)); sock.listen(10)
            server=uvicorn.Server(uvicorn.Config(application,log_level='error'))
            thread=Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True); thread.start()
            servers.append((server,thread,sock))
            for _ in range(100):
                if server.started: break
                time.sleep(.02)
            self.assertTrue(server.started)
            return f'http://127.0.0.1:{sock.getsockname()[1]}'
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with patch.dict(os.environ,{'COMPANION_SERVICE':'user-profile','DATABASE_URL':pd}):
                    profile=start(create_app())
                profile_routes=Path(tmp)/'profile.json'
                profile_routes.write_text(json.dumps({app:{'studio':'gateway-profile-owner'}}))
                gateway_routes=Path(tmp)/'gateway.json'
                gateway_routes.write_text(json.dumps({app:{'studio':{'chat':{
                    'url':f'http://127.0.0.1:{provider.server_port}/chat','token':'test','model':'test'}}}}))
                env={'COMPANION_SERVICE':'memory','DATABASE_URL':md,'USER_PROFILE_API_URL':profile,
                     'MEMORY_PROFILE_ROUTES_FILE':str(profile_routes),'MEMORY_GATEWAY_ROUTES_FILE':str(gateway_routes),
                     'MEMORY_GATEWAY_HASH_KEY':'gateway-profile-test-hmac-key-32-bytes'}
                with patch.dict(os.environ,env):
                    memory=start(create_app())
                    ph={'Authorization':'Bearer gateway-profile-owner'}
                    mh={'Authorization':'Bearer gateway-profile-memory'}
                    claim=requests.post(profile+'/v1/users/u/claims',headers=ph | {'Idempotency-Key':'claim'},
                        json={'expected_profile_version':0,'input':{'fact':{'field':'human.length','value':'compact',
                        'kind':'stated_preference'},'basis':{'type':'setting','form_id':'form'}}},timeout=10)
                    self.assertEqual(claim.status_code,201,claim.text)
                    opened=requests.post(memory+'/v1/sessions',headers=mh | {'Idempotency-Key':'open'},
                        json={'client_session':'chat','select':{'user':'u','persona':'p','channel':'web','audience':'private'}},timeout=10)
                    self.assertEqual(opened.status_code,200,opened.text)
                    session=opened.json(); sid=session['session_id']
                    packet=requests.post(memory+f'/v1/sessions/{sid}/context',headers=mh,json={
                        'turn_id':'turn','purpose':'direct_answer','budget':{'tokens':1024,'encoding':'o200k_base'}},timeout=10)
                    self.assertEqual(packet.status_code,200,packet.text)
                    self.assertIn('compact',packet.json()['rendered'])
                    at=datetime.now(timezone.utc).isoformat()
                    def meta(suffix,role,speaker):
                        return {'event_id':'ev-'+suffix,'turn_id':'turn','source_id':'src-'+suffix,'source_rev':1,
                                'speaker':speaker,'role':role,'origin':'conversation','at':at,'modality':'text'}
                    body={'model':'chat','stream':True,'messages':[{'role':'user','content':'hello'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':packet.json()['stamp']['policy_epoch'],
                            'branch_rev':packet.json()['stamp']['branch_rev'],'client_packet_id':packet.json()['packet_id'],
                            'write_ref':session['write_ref'],'inputs':[{'index':0,'selected':True,'meta':meta('in','user','u')}],
                            'output':{'selected':True,'meta':meta('out','persona','p')}}}
                    stream=requests.post(memory+'/v1/gateway/chat/completions',headers=mh | {
                        'X-Memory-Session':sid,'Idempotency-Key':'gateway'},json=body,stream=True,timeout=20)
                    self.assertEqual(stream.status_code,200,stream.text if stream.status_code!=200 else '')
                    lines=stream.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    changed=requests.post(profile+'/v1/users/u/claims/'+claim.json()['claim_id']+'/changes',
                        headers=ph | {'Idempotency-Key':'correction'},json={'action':'replace','expected_profile_version':1,
                        'expected_revision':1,'input':{'fact':{'field':'human.length','value':'detailed',
                        'kind':'stated_preference'},'basis':{'type':'setting','form_id':'form2'}}},timeout=10)
                    self.assertEqual(changed.status_code,200,changed.text)
                    release.set()
                    rest=b'\n'.join(lines)
                    self.assertNotIn(b'second',rest); self.assertNotIn(b'[DONE]',rest)
                    with psycopg.connect(md) as db:
                        rows=db.execute('''SELECT source_id FROM memory_event_sources WHERE app_id=%s
                          AND source_id IN ('src-in','src-out') ORDER BY source_id''',(app,)).fetchall()
                    self.assertEqual(rows,[('src-in',)])
                    fresh=requests.post(memory+f'/v1/sessions/{sid}/context',headers=mh,json={
                        'turn_id':'next','purpose':'direct_answer','budget':{'tokens':1024,'encoding':'o200k_base'}},timeout=10)
                    self.assertEqual(fresh.status_code,200,fresh.text)
                    self.assertIn('detailed',fresh.json()['rendered'])
                    # A separate stream starts from the corrected profile.
                    # Forget it after the first byte, before any notice worker
                    # delivers the owner's invalidation to Memory.
                    release.clear()
                    second=body | {'memory':body['memory'] | {
                        'client_packet_id':fresh.json()['packet_id'],
                        'inputs':[{'index':0,'selected':True,'meta':meta('forget-in','user','u') | {'turn_id':'next'}}],
                        'output':{'selected':True,'meta':meta('forget-out','persona','p') | {'turn_id':'next'}}}}
                    stream2=requests.post(memory+'/v1/gateway/chat/completions',headers=mh | {
                        'X-Memory-Session':sid,'Idempotency-Key':'gateway-forget'},json=second,stream=True,timeout=20)
                    self.assertEqual(stream2.status_code,200,stream2.text if stream2.status_code!=200 else '')
                    lines2=stream2.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines2))
                    forgotten=requests.post(profile+'/v1/users/u/claims/'+claim.json()['claim_id']+'/changes',
                        headers=ph | {'Idempotency-Key':'forget'},json={'action':'forget',
                        'expected_profile_version':changed.json()['profile_version'],'expected_revision':2},timeout=10)
                    self.assertEqual(forgotten.status_code,200,forgotten.text)
                    release.set()
                    rest2=b'\n'.join(lines2)
                    self.assertNotIn(b'second',rest2); self.assertNotIn(b'[DONE]',rest2)
                    with psycopg.connect(md) as db:
                        rows=db.execute('''SELECT source_id FROM memory_event_sources WHERE app_id=%s
                          AND source_id IN ('src-forget-in','src-forget-out') ORDER BY source_id''',(app,)).fetchall()
                    self.assertEqual(rows,[('src-forget-in',)])
                    after=requests.post(memory+f'/v1/sessions/{sid}/context',headers=mh,json={
                        'turn_id':'after','purpose':'direct_answer','budget':{'tokens':1024,'encoding':'o200k_base'}},timeout=10)
                    self.assertEqual(after.status_code,200,after.text)
                    self.assertNotIn('detailed',after.json()['rendered'])
                    self.assertNotIn('compact',after.json()['rendered'])
                    # Also revoke after provider admission but before the
                    # first chunk: no generated bytes may cross the gateway.
                    replacement=requests.post(profile+'/v1/users/u/claims',headers=ph | {'Idempotency-Key':'claim-again'},
                        json={'expected_profile_version':forgotten.json()['profile_version'],'input':{
                        'fact':{'field':'human.length','value':'compact','kind':'stated_preference'},
                        'basis':{'type':'setting','form_id':'form3'}}},timeout=10)
                    self.assertEqual(replacement.status_code,201,replacement.text)
                    anchored=requests.post(memory+f'/v1/sessions/{sid}/context',headers=mh,json={
                        'turn_id':'before-first','purpose':'direct_answer','budget':{'tokens':1024,'encoding':'o200k_base'}},timeout=10)
                    self.assertEqual(anchored.status_code,200,anchored.text)
                    self.assertIn('compact',anchored.json()['rendered'])
                    first_gate.clear(); arrived.clear(); release.set()
                    third=body | {'memory':body['memory'] | {
                        'client_packet_id':anchored.json()['packet_id'],
                        'inputs':[{'index':0,'selected':True,'meta':meta('early-in','user','u') | {'turn_id':'before-first'}}],
                        'output':{'selected':True,'meta':meta('early-out','persona','p') | {'turn_id':'before-first'}}}}
                    stream3=requests.post(memory+'/v1/gateway/chat/completions',headers=mh | {
                        'X-Memory-Session':sid,'Idempotency-Key':'gateway-early-forget'},json=third,stream=True,timeout=20)
                    self.assertEqual(stream3.status_code,200,stream3.text if stream3.status_code!=200 else '')
                    self.assertTrue(arrived.wait(5))
                    revoked=requests.post(profile+'/v1/users/u/claims/'+replacement.json()['claim_id']+'/changes',
                        headers=ph | {'Idempotency-Key':'early-forget'},json={'action':'forget',
                        'expected_profile_version':replacement.json()['profile_version'],'expected_revision':1},timeout=10)
                    self.assertEqual(revoked.status_code,200,revoked.text)
                    self.assertFalse(gate_expired.is_set())
                    first_gate.set()
                    data=b''.join(stream3.iter_content(1))
                    self.assertNotIn(b'first',data); self.assertNotIn(b'second',data); self.assertNotIn(b'[DONE]',data)
                    with psycopg.connect(md) as db:
                        rows=db.execute('''SELECT source_id FROM memory_event_sources WHERE app_id=%s
                          AND source_id IN ('src-early-in','src-early-out') ORDER BY source_id''',(app,)).fetchall()
                    self.assertEqual(rows,[('src-early-in',)])
        finally:
            first_gate.set(); release.set(); provider.shutdown(); provider.server_close(); provider_thread.join(5)
            for server,thread,sock in servers:
                server.should_exit=True; thread.join(10); sock.close()


if __name__=='__main__': unittest.main()
