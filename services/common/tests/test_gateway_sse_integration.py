"""Exercise gateway SSE over real sockets, including mid-stream revocation."""
import hashlib
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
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
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class GatewaySSETest(unittest.TestCase):
    def test_stream_revocation_and_application_isolation(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps = ('gateway-sse-a', 'gateway-sse-b')
        def contact(db, app):
            register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private',
                'speakers': [{'role': 'user', 'id': 'u'}, {'role': 'persona', 'id': 'p'},
                             {'role': 'agent', 'id': 'app'}]})
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app in apps:
                register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
                    'config': {'memory_mode': 'standard'}, 'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(),
                    'principal': 'backend', 'tenants': ['studio'], 'permissions': ['session.open', 'session.read', 'model.proxy',
                        'memory.context', 'memory.write_explicit', 'owner.manage', 'event.write']}})
                contact(db, app)
        sent, release, received, payloads = Event(), Event(), [], []
        def frame(text, finish=None):
            obj = {'object': 'chat.completion.chunk', 'choices': [{'index': 0, 'delta': {'content': text}, 'finish_reason': finish}]}
            return b'data: ' + json.dumps(obj).encode() + b'\n\n'
        class Provider(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append(self.headers['Authorization'])
                payloads.append(body)
                if not body.get('stream'):
                    sent.set()
                    if body['messages'][-1]['content'] == 'wait':
                        release.wait(10)
                    result = json.dumps({'id': 'answer', 'object': 'chat.completion', 'created': 1,
                        'model': 'upstream', 'choices': [{'index': 0, 'message': {'role': 'assistant',
                        'content': 'old answer'}, 'finish_reason': 'stop'}]}).encode()
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(result)))
                    self.send_header('Connection', 'close')
                    self.end_headers(); self.wfile.write(result)
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Transfer-Encoding', 'chunked')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                def emit(data):
                    self.wfile.write(('%x\r\n' % len(data)).encode() + data + b'\r\n'); self.wfile.flush()
                try:
                    mode = body['messages'][-1]['content']
                    if mode == 'before-first':
                        sent.set()
                        release.wait(10)
                    emit(frame('first'))
                    sent.set()
                    if mode == 'tool-finish':
                        emit(frame('', 'tool_calls'))
                        emit(b'data: [DONE]\n\n')
                        self.wfile.write(b'0\r\n\r\n'); self.wfile.flush()
                        return
                    if mode == 'tool-delta':
                        invalid = {'object':'chat.completion.chunk','choices':[{'index':0,
                            'delta':{'tool_calls':[{'id':'unexpected-tool'}]},'finish_reason':None}]}
                        emit(b'data: '+json.dumps(invalid).encode()+b'\n\n')
                        emit(b'data: [DONE]\n\n')
                        self.wfile.write(b'0\r\n\r\n'); self.wfile.flush()
                        return
                    if mode == 'duplicate-delta':
                        emit(b'data: {"object":"chat.completion.chunk","choices":[{"index":0,'
                             b'"delta":{"tool_calls":[{"id":"unexpected-tool"}]},'
                             b'"delta":{"content":"apparently-safe"},"finish_reason":null}]}\n\n')
                        emit(b'data: [DONE]\n\n')
                        self.wfile.write(b'0\r\n\r\n'); self.wfile.flush()
                        return
                    if mode in ('invalid-json','overflow-json'):
                        emit(b'data: {"object":"chat.completion.chunk","choices":[{"index":0,'
                             b'"delta":{"content":"apparently-safe"},"finish_reason":null}],"usage":'
                             + (b'NaN' if mode == 'invalid-json' else b'1e999') + b'}\n\n')
                        emit(b'data: [DONE]\n\n')
                        self.wfile.write(b'0\r\n\r\n'); self.wfile.flush()
                        return
                    if mode in ('wait', 'reroute', 'disconnect'):
                        release.wait(10)
                    if mode == 'truncated':
                        self.wfile.write(b'0\r\n\r\n'); self.wfile.flush()
                        return
                    emit(frame('second'))
                    emit(frame('', 'stop'))
                    emit(b'data: [DONE]\n\n')
                    self.wfile.write(b'0\r\n\r\n'); self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
            def log_message(self, *args): pass
        provider = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        thread = Thread(target=provider.serve_forever, daemon=True); thread.start()
        server = None
        try:
            with tempfile.TemporaryDirectory() as directory:
                routes = Path(directory) / 'routes.json'
                url = f'http://127.0.0.1:{provider.server_port}/chat/completions'
                routes.write_text(json.dumps({a: {'studio': {'chat': {'url': url, 'token': a, 'model': 'upstream'}}} for a in apps}))
                env = {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn, 'MEMORY_GATEWAY_ROUTES_FILE': str(routes),
                       'MEMORY_GATEWAY_HASH_KEY': 'disposable-gateway-hmac-key-32-bytes'}
                with patch.dict(os.environ, env):
                    application = create_app()
                    sock = socket.socket(); sock.bind(('127.0.0.1', 0)); sock.listen(10)
                    server = uvicorn.Server(uvicorn.Config(application, log_level='error'))
                    runner = Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True); runner.start()
                    for _ in range(100):
                        if server.started: break
                        time.sleep(.02)
                    self.assertTrue(server.started)
                    base = f'http://127.0.0.1:{sock.getsockname()[1]}'
                    sessions, opened_sessions = {}, {}
                    for app in apps:
                        response = requests.post(base + '/v1/sessions', timeout=5,
                            headers={'Authorization': 'Bearer '+app, 'Idempotency-Key': 'open'},
                            json={'client_session': 'chat', 'select': {'user': 'u', 'persona': 'p', 'channel': 'web', 'audience': 'private'}})
                        self.assertEqual(response.status_code, 200, response.text)
                        sessions[app] = response.json()['session_id']
                        opened_sessions[app] = response.json()
                    def call(app, content, key='same', memory=None, streaming=True):
                        payload = {'model': 'chat', 'stream': streaming, 'messages': [{'role': 'user', 'content': content}]}
                        if memory is not None:
                            payload['memory'] = memory
                        return requests.post(base + '/v1/gateway/chat/completions', stream=True, timeout=10,
                            headers={'Authorization': 'Bearer '+app, 'Idempotency-Key': key, 'X-Memory-Session': sessions[app]},
                            json=payload)
                    response = call(apps[0], 'wait')
                    self.assertEqual(response.status_code, 200)
                    lines = response.iter_lines(chunk_size=1)
                    first = next(lines)
                    self.assertIn(b'first', first)
                    self.assertTrue(sent.wait(5))
                    with psycopg.connect(dsn) as db:
                        db.execute('DELETE FROM memory_scope_grants WHERE app_id=%s', (apps[0],))
                    release.set()
                    rest = b'\n'.join(lines)
                    self.assertNotIn(b'second', rest)
                    self.assertNotIn(b'[DONE]', rest)
                    response.close()
                    with psycopg.connect(dsn) as db:
                        contact(db, apps[0])
                    calls_before_retry=len(received)
                    replay = call(apps[0], 'wait')
                    self.assertEqual((replay.status_code, replay.json()['code']), (409, 'attempt_unknown'))
                    self.assertEqual(len(received),calls_before_retry)
                    response = call(apps[1], 'ok')
                    data = b''.join(response.iter_content(chunk_size=1))
                    self.assertIn(b'first', data)
                    self.assertIn(b'second', data)
                    self.assertIn(b'data: [DONE]', data)
                    self.assertEqual(received, ['Bearer '+apps[0], 'Bearer '+apps[1]])
                    with psycopg.connect(dsn) as db:
                        states = db.execute('SELECT app_id,state FROM memory_gateway_attempts WHERE app_id=ANY(%s) ORDER BY app_id', (list(apps),)).fetchall()
                        self.assertEqual(states, [(apps[0], 'failed'), (apps[1], 'completed')])
                    for mode in ('tool-finish','tool-delta','duplicate-delta','invalid-json','overflow-json'):
                        opened = opened_sessions[apps[0]]
                        output_meta = {'event_id':'ev-'+mode,'source_id':'src-'+mode,'source_rev':1,
                            'turn_id':'turn-'+mode,'role':'persona','speaker':'p','origin':'conversation',
                            'at':datetime.now(timezone.utc).isoformat(),'modality':'text'}
                        capture = {'capture':'selected','inject':'off','write_ref':opened['write_ref'],
                            'policy_epoch':opened['stamp']['policy_epoch'],'branch_rev':opened['stamp']['branch_rev'],
                            'inputs':[],'output':{'selected':True,'meta':output_meta}}
                        invalid = call(apps[0],mode,mode,memory=capture)
                        self.assertEqual(invalid.status_code,200)
                        request_id = invalid.headers['X-Memory-Request-Id']
                        frames = b''.join(invalid.iter_content(1))
                        self.assertIn(b'first',frames)
                        self.assertNotIn(b'unexpected-tool',frames)
                        self.assertNotIn(b'apparently-safe',frames)
                        self.assertNotIn(b'tool_calls',frames)
                        self.assertNotIn(b'[DONE]',frames)
                        with psycopg.connect(dsn) as db:
                            self.assertEqual(db.execute('SELECT state FROM memory_gateway_attempts WHERE request_id=%s',
                                                        (request_id,)).fetchone(),('failed',))
                            self.assertIsNone(db.execute('''SELECT 1 FROM memory_event_sources
                                WHERE app_id=%s AND source_id=%s''',(apps[0],output_meta['source_id'])).fetchone())
                        before = len(received)
                        self.assertEqual(call(apps[0],mode,mode,memory=capture).json()['code'],'attempt_unknown')
                        self.assertEqual(len(received),before)
                    sent.clear(); release.clear()
                    response = call(apps[0], 'before-first', 'before')
                    self.assertTrue(sent.wait(5))
                    with psycopg.connect(dsn) as db:
                        db.execute('DELETE FROM memory_scope_grants WHERE app_id=%s', (apps[0],))
                    release.set()
                    self.assertEqual(b''.join(response.iter_content(1)), b'')
                    with psycopg.connect(dsn) as db:
                        contact(db, apps[0])
                    self.assertEqual(call(apps[0], 'before-first', 'before').json()['code'], 'attempt_unknown')
                    sent.clear(); release.clear()
                    response = call(apps[0], 'reroute', 'reroute')
                    lines = response.iter_lines(chunk_size=1)
                    self.assertIn(b'first', next(lines))
                    original = json.loads(routes.read_text())
                    altered = json.loads(routes.read_text())
                    altered[apps[0]]['studio']['chat']['model'] = 'changed'
                    routes.write_text(json.dumps(altered))
                    release.set()
                    rest = b'\n'.join(lines)
                    self.assertNotIn(b'second', rest)
                    self.assertNotIn(b'[DONE]', rest)
                    routes.write_text(json.dumps(original))
                    self.assertEqual(call(apps[0], 'reroute', 'reroute').json()['code'], 'attempt_unknown')
                    sent.clear(); release.clear()
                    response = call(apps[0], 'before-first', 'route-before')
                    self.assertTrue(sent.wait(5))
                    routes.write_text(json.dumps(altered))
                    release.set()
                    self.assertEqual(b''.join(response.iter_content(1)), b'')
                    routes.write_text(json.dumps(original))
                    self.assertEqual(call(apps[0], 'before-first', 'route-before').json()['code'], 'attempt_unknown')
                    response = call(apps[0], 'truncated', 'truncated')
                    data = b''.join(response.iter_content(1))
                    self.assertIn(b'first', data)
                    self.assertNotIn(b'[DONE]', data)
                    self.assertEqual(call(apps[0], 'truncated', 'truncated').json()['code'], 'attempt_unknown')
                    sent.clear(); release.clear()
                    response = call(apps[0], 'disconnect', 'disconnect')
                    self.assertIn(b'first', next(response.iter_lines(chunk_size=1)))
                    response.close()
                    release.set()
                    with psycopg.connect(dsn) as db:
                        for _ in range(100):
                            state = db.execute("SELECT state FROM memory_gateway_attempts WHERE app_id=%s AND client_key='disconnect'", (apps[0],)).fetchone()[0]
                            if state != 'started': break
                            time.sleep(.02)
                        self.assertEqual(state, 'failed')
                    app = apps[0]
                    sid = sessions[app]
                    headers = {'Authorization': 'Bearer ' + app}
                    stamp = opened_sessions[app]['stamp']
                    now = datetime.now(timezone.utc).isoformat()
                    def basis(identifier, text):
                        return {'inline': {'id': identifier, 'rev': 1, 'speaker': 'u', 'origin': 'form',
                                           'at': now, 'modality': 'structured', 'text': text}}
                    remembered = requests.post(base + '/v1/sessions/' + sid + '/commands', timeout=5,
                        headers=headers | {'Idempotency-Key': 'remember'}, json={'op': 'remember', 'area': 'relation',
                        'write_ref': opened_sessions[app]['write_ref'],
                        'fact': {'field': 'format', 'kind': 'stated_preference', 'value': 'short'},
                        'basis': basis('f1', 'short')})
                    self.assertEqual(remembered.status_code, 200, remembered.text)
                    packet = requests.post(base + '/v1/sessions/' + sid + '/context', timeout=10,
                        headers=headers, json={'purpose': 'direct_answer', 'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
                    self.assertEqual(packet.status_code, 200, packet.text)
                    self.assertIn('short', packet.json()['rendered'])
                    memory = {'capture': 'off', 'inject': 'off', 'policy_epoch': stamp['policy_epoch'],
                              'branch_rev': stamp['branch_rev'], 'client_packet_id': packet.json()['packet_id']}
                    sent.clear(); release.clear()
                    response = call(app, 'wait', 'packet-stream', memory)
                    lines = response.iter_lines(chunk_size=1)
                    self.assertIn(b'first', next(lines))
                    revised = requests.post(base + '/v1/sessions/' + sid + '/commands', timeout=5,
                        headers=headers | {'Idempotency-Key': 'revise'}, json={'op': 'revise', 'area': 'relation',
                        'if_version': remembered.json()['stamp']['version'], 'write_ref': opened_sessions[app]['write_ref'],
                        'record_id': remembered.json()['record_id'], 'fact': {'field': 'format',
                        'kind': 'stated_preference', 'value': 'detailed'}, 'basis': basis('f2', 'detailed')})
                    self.assertEqual(revised.status_code, 200, revised.text)
                    release.set()
                    rest = b'\n'.join(lines)
                    self.assertNotIn(b'second', rest)
                    self.assertNotIn(b'[DONE]', rest)
                    count = len(received)
                    stale = call(app, 'ok', 'stale-packet', memory)
                    self.assertEqual((stale.status_code, stale.json()['code']), (409, 'stale_context'))
                    foreign = call(apps[1], 'ok', 'foreign-packet', memory)
                    self.assertEqual((foreign.status_code, foreign.json()['code']), (409, 'stale_context'))
                    self.assertEqual(len(received), count)
                    new_packet = requests.post(base + '/v1/sessions/' + sid + '/context', timeout=10,
                        headers=headers, json={'purpose': 'direct_answer', 'budget': {'tokens': 512, 'encoding': 'o200k_base'}})
                    self.assertEqual(new_packet.status_code, 200, new_packet.text)
                    self.assertIn('detailed', new_packet.json()['rendered'])
                    current = memory | {'client_packet_id': new_packet.json()['packet_id']}
                    valid = call(app, 'ok', 'valid-buffered', current, False)
                    self.assertEqual(valid.status_code, 200, valid.text)
                    self.assertIn('old answer', valid.text)
                    sent.clear(); release.clear()
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        future = pool.submit(call, app, 'wait', 'changed-buffered', current, False)
                        self.assertTrue(sent.wait(5))
                        correction = requests.post(base + '/v1/sessions/' + sid + '/commands', timeout=5,
                            headers=headers | {'Idempotency-Key': 'revise-again'}, json={'op': 'revise', 'area': 'relation',
                            'if_version': revised.json()['stamp']['version'], 'write_ref': opened_sessions[app]['write_ref'],
                            'record_id': remembered.json()['record_id'], 'fact': {'field': 'format',
                            'kind': 'stated_preference', 'value': 'medium'}, 'basis': basis('f3', 'medium')})
                        self.assertEqual(correction.status_code, 200, correction.text)
                        release.set()
                        blocked = future.result(timeout=10)
                    self.assertEqual((blocked.status_code, blocked.json()['code']), (409, 'stale_context'))
                    self.assertNotIn('old answer', blocked.text)
                    def meta(identifier, role, speaker):
                        return {'event_id':'ev-'+identifier,'source_id':'src-'+identifier,'source_rev':1,
                                'turn_id':'capture-turn','role':role,'speaker':speaker,'origin':'conversation',
                                'at':now,'modality':'text'}
                    input_meta = meta('input','user','u')
                    output_meta = meta('output','persona','p')
                    event = {'write_ref':opened_sessions[app]['write_ref'], 'policy_epoch':stamp['policy_epoch'],
                             'branch_rev':stamp['branch_rev'], 'event':{'meta':input_meta,
                             'data':{'kind':'message','stage':'final_input','text':'hello'}}}
                    direct = requests.post(base + '/v1/sessions/' + sid + '/events', timeout=5,
                        headers=headers | {'Idempotency-Key':'direct-input'}, json=event)
                    self.assertEqual(direct.status_code,200,direct.text)
                    capture = {'model':'chat','stream':True,'messages':[{'role':'user','content':'hello'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                        'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                        'inputs':[{'index':0,'selected':True,'meta':input_meta}],
                        'output':{'selected':True,'meta':output_meta}}}
                    duplicate = capture | {'messages':[{'role':'user','content':'second'},
                                                        {'role':'user','content':'third'}],
                        'memory':capture['memory'] | {'inputs':[
                            {'index':0,'selected':True,'meta':input_meta | {'source_rev':2,'event_id':'ev-input-2'}},
                            {'index':1,'selected':True,'meta':input_meta | {'source_rev':3,'event_id':'ev-input-3'}}],
                            'output':{'selected':False,'meta':output_meta}}}
                    before = len(received)
                    denied = requests.post(base + '/v1/gateway/chat/completions',timeout=5,
                        headers=headers | {'Idempotency-Key':'duplicate-source','X-Memory-Session':sid},json=duplicate)
                    self.assertEqual((denied.status_code,denied.json()['code']),(422,'invalid_event'))
                    self.assertEqual(len(received),before)
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('''SELECT current_rev FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-input' ''',(app,)).fetchone(),(1,))
                    same_output = capture | {'memory':capture['memory'] | {
                        'inputs':[{'index':0,'selected':True,'meta':meta('same-source','user','u')}],
                        'output':{'selected':True,'meta':meta('same-output','persona','p') | {
                            'source_id':'src-same-source','source_rev':2}}}}
                    denied = requests.post(base + '/v1/gateway/chat/completions',timeout=5,
                        headers=headers | {'Idempotency-Key':'duplicate-output','X-Memory-Session':sid},json=same_output)
                    self.assertEqual((denied.status_code,denied.json()['code']),(422,'invalid_event'))
                    self.assertEqual(len(received),before)
                    with psycopg.connect(dsn) as db:
                        self.assertIsNone(db.execute('''SELECT 1 FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-same-source' ''',(app,)).fetchone())
                    before = len(received)
                    invalid = capture | {'memory':capture['memory'] | {'output':{'selected':True,
                                           'meta':meta('foreign','persona','stranger')}}}
                    rejected = requests.post(base + '/v1/gateway/chat/completions', timeout=5,
                        headers=headers | {'Idempotency-Key':'bad-capture','X-Memory-Session':sid},json=invalid)
                    self.assertEqual(rejected.status_code,403,rejected.text)
                    self.assertEqual(len(received),before)
                    result = requests.post(base + '/v1/gateway/chat/completions', stream=True, timeout=10,
                        headers=headers | {'Idempotency-Key':'capture-stream','X-Memory-Session':sid},json=capture)
                    self.assertEqual(result.status_code,200,result.text)
                    self.assertIn(b'data: [DONE]', b''.join(result.iter_content(1)))
                    with psycopg.connect(dsn) as db:
                        rows = db.execute('''SELECT r.event->'data'->>'text',r.event->'data'->>'stage'
                          FROM memory_event_sources s JOIN memory_event_revisions r ON
                          (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                          (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
                          WHERE s.app_id=%s AND s.source_id IN ('src-input','src-output') ORDER BY s.seq''', (app,)).fetchall()
                        self.assertEqual(rows,[('hello','final_input'),('firstsecond','generated')])
                        self.assertEqual(db.execute('''SELECT count(*) FROM memory_event_revisions
                          WHERE app_id=%s AND event->'data'->>'kind'='delivery' ''',(app,)).fetchone()[0],0)
                    # AC-02 as one connected client flow: SSE capture first,
                    # then direct duplicate, a separate fact and partial delivery.
                    flow = requests.post(base+'/v1/sessions',timeout=5,headers=headers | {'Idempotency-Key':'ac02-open'},
                        json={'client_session':'ac02','select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
                    self.assertEqual(flow.status_code,200,flow.text)
                    flow=flow.json(); flow_sid=flow['session_id']
                    flow_input=meta('ac02-input','user','u') | {'turn_id':'ac02-turn'}
                    flow_output=meta('ac02-output','persona','p') | {'turn_id':'ac02-turn'}
                    flow_body={'model':'chat','stream':True,'messages':[{'role':'user','content':'план репетиции'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':flow['stamp']['policy_epoch'],
                          'branch_rev':flow['stamp']['branch_rev'],'write_ref':flow['write_ref'],
                          'inputs':[{'index':0,'selected':True,'meta':flow_input}],
                          'output':{'selected':True,'meta':flow_output}}}
                    result=requests.post(base+'/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'ac02-gateway','X-Memory-Session':flow_sid},json=flow_body)
                    self.assertEqual(result.status_code,200)
                    self.assertIn(b'[DONE]',b''.join(result.iter_content(1)))
                    flow_event={'write_ref':flow['write_ref'],'policy_epoch':flow['stamp']['policy_epoch'],
                        'branch_rev':flow['stamp']['branch_rev'],'event':{'meta':flow_input,
                        'data':{'kind':'message','stage':'final_input','text':'план репетиции'}}}
                    repeated=requests.post(base+f'/v1/sessions/{flow_sid}/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'ac02-direct'},json=flow_event)
                    self.assertEqual(repeated.status_code,200,repeated.text)
                    self.assertEqual((repeated.json()['applied'],repeated.json()['seq']),('already_present',1))
                    plan=requests.post(base+f'/v1/sessions/{flow_sid}/commands',timeout=5,
                        headers=headers | {'Idempotency-Key':'ac02-plan'},json={'op':'remember','area':'relation',
                        'write_ref':flow['write_ref'],'fact':{'field':'rehearsal','kind':'stated_fact','value':'план'},
                        'basis':{'refs':[repeated.json()['source']]}})
                    self.assertEqual(plan.status_code,200,plan.text)
                    with psycopg.connect(dsn) as db:
                        sources=db.execute('''SELECT source_id,service_id,seq FROM memory_event_sources
                          WHERE session_id=%s AND source_id IN ('src-ac02-input','src-ac02-output') ORDER BY seq''',
                          (flow_sid,)).fetchall()
                    self.assertEqual([(x[0],x[2]) for x in sources],[('src-ac02-input',1),('src-ac02-output',2)])
                    shown={'write_ref':flow['write_ref'],'policy_epoch':flow['stamp']['policy_epoch'],
                        'branch_rev':flow['stamp']['branch_rev'],'event':{'meta':meta('ac02-shown','agent','app') | {
                        'turn_id':'ac02-turn'},'data':{'kind':'delivery','target':{
                        'authority':'service','id':sources[1][1],'rev':1},'confirmed':'shown','prefix_chars':5}}}
                    acknowledged=requests.post(base+f'/v1/sessions/{flow_sid}/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'ac02-shown'},json=shown)
                    self.assertEqual(acknowledged.status_code,200,acknowledged.text)
                    flow_context=requests.post(base+f'/v1/sessions/{flow_sid}/context',timeout=10,headers=headers,
                        json={'purpose':'direct_answer','budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(flow_context.status_code,200,flow_context.text)
                    self.assertIn(plan.json()['record_id'],[block.get('record_id') for block in flow_context.json()['blocks']])
                    self.assertIn('first',flow_context.json()['rendered'])
                    self.assertNotIn('firstsecond',flow_context.json()['rendered'])
                    capture_buffered = capture | {'stream':False, 'messages':[{'role':'user','content':'another'}],
                        'memory':capture['memory'] | {'inputs':[{'index':0,'selected':True,'meta':meta('buffered','user','u')}],
                            'output':{'selected':True,'meta':meta('buffered-out','persona','p')}}}
                    buffered = requests.post(base + '/v1/gateway/chat/completions', timeout=10,
                        headers=headers | {'Idempotency-Key':'capture-buffered','X-Memory-Session':sid},json=capture_buffered)
                    self.assertEqual(buffered.status_code,200,buffered.text)
                    with psycopg.connect(dsn) as db:
                        rows = db.execute('''SELECT r.event->'data'->>'text',r.event->'data'->>'stage'
                          FROM memory_event_sources s JOIN memory_event_revisions r ON
                          (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                          (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
                          WHERE s.app_id=%s AND s.source_id IN ('src-buffered','src-buffered-out') ORDER BY s.seq''', (app,)).fetchall()
                        self.assertEqual(rows,[('another','final_input'),('old answer','generated')])
                    race_meta = meta('race','user','u')
                    race = capture | {'messages':[{'role':'user','content':'wait'}],
                        'memory':capture['memory'] | {'inputs':[{'index':0,'selected':True,'meta':race_meta}],
                            'output':{'selected':True,'meta':meta('race-out','persona','p')}}}
                    sent.clear(); release.clear()
                    racing = requests.post(base + '/v1/gateway/chat/completions', stream=True, timeout=10,
                        headers=headers | {'Idempotency-Key':'capture-race','X-Memory-Session':sid},json=race)
                    self.assertEqual(racing.status_code,200)
                    lines = racing.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    corrected_event = event | {'event':{'meta':race_meta | {'source_rev':2,'event_id':'ev-race-fix'},
                        'data':{'kind':'message','stage':'final_input','text':'corrected'}}}
                    corrected = requests.post(base + '/v1/sessions/' + sid + '/events', timeout=5,
                        headers=headers | {'Idempotency-Key':'capture-race-fix'},json=corrected_event)
                    self.assertEqual(corrected.status_code,200,corrected.text)
                    release.set()
                    rest = b'\n'.join(lines)
                    self.assertNotIn(b'second',rest)
                    self.assertNotIn(b'[DONE]',rest)
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('''SELECT count(*) FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-race-out' ''',(app,)).fetchone()[0],0)
                    # Forgetting a record quarantines its basis without revoking
                    # the source itself; an in-flight capture must stop too.
                    redacted_meta = meta('quarantined','user','u')
                    redacted_capture = capture | {'messages':[{'role':'user','content':'wait'}],
                        'memory':capture['memory'] | {'inputs':[{'index':0,'selected':True,'meta':redacted_meta}],
                            'output':{'selected':True,'meta':meta('quarantined-out','persona','p')}}}
                    sent.clear(); release.clear()
                    stream = requests.post(base + '/v1/gateway/chat/completions', stream=True, timeout=10,
                        headers=headers | {'Idempotency-Key':'capture-quarantined','X-Memory-Session':sid},json=redacted_capture)
                    self.assertEqual(stream.status_code,200)
                    lines = stream.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    with psycopg.connect(dsn) as db:
                        source_id = db.execute('''SELECT service_id FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-quarantined' ''',(app,)).fetchone()[0]
                    record = requests.post(base + '/v1/sessions/' + sid + '/commands',timeout=5,
                        headers=headers | {'Idempotency-Key':'quarantined-record'},json={'op':'remember',
                        'area':'relation','write_ref':opened_sessions[app]['write_ref'],
                        'fact':{'field':'quarantine_test','kind':'stated_preference','value':'wait'},
                        'basis':{'refs':[{'authority':'service','id':source_id,'rev':1}]}})
                    self.assertEqual(record.status_code,200,record.text)
                    forgotten = requests.post(base + '/v1/sessions/' + sid + '/commands',timeout=5,
                        headers=headers | {'Idempotency-Key':'quarantined-forget'},json={'op':'forget',
                        'area':'relation','if_version':record.json()['stamp']['version'],
                        'target':{'record_id':record.json()['record_id']}})
                    self.assertEqual(forgotten.status_code,200,forgotten.text)
                    release.set()
                    rest = b'\n'.join(lines)
                    self.assertNotIn(b'second',rest)
                    self.assertNotIn(b'[DONE]',rest)
                    with psycopg.connect(dsn) as db:
                        self.assertIsNone(db.execute('''SELECT revoked_at FROM memory_event_sources
                          WHERE service_id=%s''',(source_id,)).fetchone()[0])
                        self.assertEqual(db.execute('''SELECT count(*) FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-quarantined-out' ''',(app,)).fetchone()[0],0)
                    before = len(received)
                    retry = requests.post(base + '/v1/gateway/chat/completions',timeout=5,
                        headers=headers | {'Idempotency-Key':'quarantined-new-attempt','X-Memory-Session':sid},
                        json=redacted_capture | {'stream':False})
                    self.assertEqual((retry.status_code,retry.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    incomplete = capture | {'messages':[{'role':'user','content':'truncated'}],
                        'memory':capture['memory'] | {'capture':'all',
                            'inputs':[{'index':0,'selected':False,'meta':meta('incomplete','user','u')}],
                            'output':{'selected':False,'meta':meta('incomplete-out','persona','p')}}}
                    truncated = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'capture-incomplete','X-Memory-Session':sid},json=incomplete)
                    data = b''.join(truncated.iter_content(1))
                    self.assertIn(b'first',data)
                    self.assertNotIn(b'[DONE]',data)
                    with psycopg.connect(dsn) as db:
                        ids = db.execute('''SELECT source_id FROM memory_event_sources
                          WHERE app_id=%s AND source_id IN ('src-incomplete','src-incomplete-out')''',(app,)).fetchall()
                        self.assertEqual(ids,[('src-incomplete',)])
                    latest = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(latest.status_code,200,latest.text)
                    combined = capture | {'messages':[{'role':'user','content':'combined'}],
                        'memory':capture['memory'] | {'client_packet_id':latest.json()['packet_id'],
                            'inputs':[{'index':0,'selected':True,'meta':meta('combined','user','u')}],
                            'output':{'selected':True,'meta':meta('combined-out','persona','p')}}}
                    combined_response = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'combined','X-Memory-Session':sid},json=combined)
                    self.assertEqual(combined_response.status_code,200)
                    self.assertIn(b'[DONE]',b''.join(combined_response.iter_content(1)))
                    with psycopg.connect(dsn) as db:
                        sources = db.execute('''SELECT source_id FROM memory_event_sources
                          WHERE app_id=%s AND source_id IN ('src-combined','src-combined-out') ORDER BY source_id''',
                          (app,)).fetchall()
                        self.assertEqual(sources,[('src-combined',),('src-combined-out',)])
                    latest = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(latest.status_code,200,latest.text)
                    combined_buffered = combined | {'stream':False,'messages':[{'role':'user','content':'buffered'}],
                        'memory':combined['memory'] | {'client_packet_id':latest.json()['packet_id'],
                            'inputs':[{'index':0,'selected':True,'meta':meta('combined-buffered','user','u')}],
                            'output':{'selected':True,'meta':meta('combined-buffered-out','persona','p')}}}
                    buffered = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'combined-buffered','X-Memory-Session':sid},json=combined_buffered)
                    self.assertEqual(buffered.status_code,200,buffered.text)
                    # An undelivered generation cannot contribute to a packet.
                    # Its revisions can therefore be captured with an existing
                    # packet, until a delivery makes the old text observable.
                    generated_meta = meta('combined-buffered-out','persona','p')
                    def revision_packet(revision, packet_id, streaming):
                        return {'model':'chat','stream':streaming,
                            'messages':[{'role':'assistant','content':'revised output '+str(revision)}],
                            'memory':{'capture':'selected','inject':'off',
                                'policy_epoch':stamp['policy_epoch'],'branch_rev':stamp['branch_rev'],
                                'write_ref':opened_sessions[app]['write_ref'],'client_packet_id':packet_id,
                                'inputs':[{'index':0,'selected':True,'meta':generated_meta | {
                                    'source_rev':revision,'event_id':'ev-generated-rev-'+str(revision)}}]}}
                    for revision, streaming in ((2,False),(3,True)):
                        anchor = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                            headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                        self.assertEqual(anchor.status_code,200,anchor.text)
                        revised = requests.post(base + '/v1/gateway/chat/completions',stream=streaming,timeout=10,
                            headers=headers | {'Idempotency-Key':'generated-rev-'+str(revision),'X-Memory-Session':sid},
                            json=revision_packet(revision,anchor.json()['packet_id'],streaming))
                        self.assertEqual(revised.status_code,200,revised.text if not streaming else '')
                        if streaming:
                            self.assertIn(b'[DONE]',b''.join(revised.iter_content(1)))
                    with psycopg.connect(dsn) as db:
                        generated_id = db.execute('''SELECT service_id FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-combined-buffered-out' ''',(app,)).fetchone()[0]
                    from services.memory.working_state import snapshot, dependencies
                    identity=application.state.credential_registry.authenticate('Bearer '+app)
                    with psycopg.connect(dsn) as db:
                        session,policy,_,rows=snapshot(db,identity,sid)
                        through=db.execute('SELECT seq FROM memory_event_sources WHERE service_id=%s',
                                           (generated_id,)).fetchone()[0]
                        db.execute('''INSERT INTO memory_checkpoints
                          (checkpoint_id,session_id,branch_rev,policy_epoch,through_seq,summary,dependencies,expires_at)
                          VALUES ('generated-checkpoint',%s,%s,%s,%s,%s::jsonb,%s::jsonb,clock_timestamp()+interval '1 hour')''',
                          (sid,session[3],policy[1],through,json.dumps({'through_seq':through,'points':[]}),
                           json.dumps(dependencies(rows,through))))
                    generated_anchor=requests.post(base+'/v1/sessions/'+sid+'/context',timeout=10,headers=headers,
                        json={'purpose':'direct_answer','checkpoint_id':'generated-checkpoint',
                              'budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(generated_anchor.status_code,200,generated_anchor.text)
                    before=len(received)
                    refused=requests.post(base+'/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'generated-checkpoint-revision','X-Memory-Session':sid},
                        json=revision_packet(4,generated_anchor.json()['packet_id'],False))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    # An explicit already-present reference also influences the
                    # caller's context even when its source is not delivered.
                    present_anchor = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer',
                            'already_present':[{'authority':'service','id':generated_id,'rev':3}],
                            'budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(present_anchor.status_code,200,present_anchor.text)
                    before = len(received)
                    present_revision = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'generated-already-present','X-Memory-Session':sid},
                        json=revision_packet(4,present_anchor.json()['packet_id'],False))
                    self.assertEqual((present_revision.status_code,present_revision.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    # A conflicting output revision must fail before opening the
                    # provider stream, not after its contents have been sent.
                    output_conflict = {'model':'chat','stream':True,
                        'messages':[{'role':'user','content':'question'}],
                        'memory':{'capture':'selected','inject':'off',
                            'policy_epoch':stamp['policy_epoch'],'branch_rev':stamp['branch_rev'],
                            'write_ref':opened_sessions[app]['write_ref'],
                            'client_packet_id':present_anchor.json()['packet_id'],'inputs':[],
                            'output':{'selected':True,'meta':generated_meta | {
                                'source_rev':4,'event_id':'ev-output-dependent-4'}}}}
                    denied_output = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'output-dependent-4','X-Memory-Session':sid},
                        json=output_conflict)
                    self.assertEqual((denied_output.status_code,denied_output.json()['code']),
                                     (409,'stale_context'))
                    self.assertEqual(len(received),before)
                    denied_buffered = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'output-dependent-buffered','X-Memory-Session':sid},
                        json=output_conflict | {'stream':False})
                    self.assertEqual((denied_buffered.status_code,denied_buffered.json()['code']),
                                     (409,'stale_context'))
                    self.assertEqual(len(received),before)
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('SELECT current_rev FROM memory_event_sources WHERE service_id=%s',
                                                    (generated_id,)).fetchone(),(3,))
                    legacy_anchor = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(legacy_anchor.status_code,200,legacy_anchor.text)
                    with psycopg.connect(dsn) as db:
                        db.execute('UPDATE memory_context_packets SET source_manifest_complete=false WHERE packet_id=%s',
                                   (legacy_anchor.json()['packet_id'],))
                        db.commit()
                    before = len(received)
                    legacy_revision = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'generated-legacy-packet','X-Memory-Session':sid},
                        json=revision_packet(4,legacy_anchor.json()['packet_id'],False))
                    self.assertEqual((legacy_revision.status_code,legacy_revision.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    anchor = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','turn_id':'capture-turn',
                                              'budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(anchor.status_code,200,anchor.text)
                    changed_time = revision_packet(4,anchor.json()['packet_id'],False)
                    changed_time['memory']['inputs'][0]['meta']['at'] = '2001-01-01T00:00:00Z'
                    before = len(received)
                    refused_time = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'generated-time-change','X-Memory-Session':sid},json=changed_time)
                    self.assertEqual((refused_time.status_code,refused_time.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    changed_zone = revision_packet(4,anchor.json()['packet_id'],False)
                    changed_zone['memory']['inputs'][0]['meta']['source_zone'] = 'Asia/Novosibirsk'
                    refused_zone = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'generated-zone-change','X-Memory-Session':sid},json=changed_zone)
                    self.assertEqual((refused_zone.status_code,refused_zone.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('SELECT current_rev FROM memory_event_sources WHERE service_id=%s',
                                                    (generated_id,)).fetchone(),(3,))
                    delivery = event | {'event':{'meta':meta('generated-delivery','agent','app'),
                        'data':{'kind':'delivery','target':{'authority':'service','id':generated_id,'rev':3},
                                'confirmed':'shown','prefix_chars':7}}}
                    delivered = requests.post(base + '/v1/sessions/' + sid + '/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'generated-delivery'},json=delivery)
                    self.assertEqual(delivered.status_code,200,delivered.text)
                    anchor = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(anchor.status_code,200,anchor.text)
                    before = len(received)
                    revised = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'generated-rev-4','X-Memory-Session':sid},
                        json=revision_packet(4,anchor.json()['packet_id'],False))
                    self.assertEqual((revised.status_code,revised.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('SELECT current_rev FROM memory_event_sources WHERE service_id=%s',
                                                    (generated_id,)).fetchone(),(3,))
                    for revision, streaming in ((2,False),(3,True)):
                        anchor = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                            headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                        self.assertEqual(anchor.status_code,200,anchor.text)
                        output_revision = {'model':'chat','stream':streaming,
                            'messages':[{'role':'user','content':'question'}],
                            'memory':{'capture':'selected','inject':'off',
                                'policy_epoch':stamp['policy_epoch'],'branch_rev':stamp['branch_rev'],
                                'write_ref':opened_sessions[app]['write_ref'],'client_packet_id':anchor.json()['packet_id'],
                                'inputs':[], 'output':{'selected':True,'meta':meta('combined-out','persona','p') | {
                                    'source_rev':revision,'event_id':'ev-output-rev-'+str(revision)}}}}
                        revised = requests.post(base + '/v1/gateway/chat/completions',stream=streaming,timeout=10,
                            headers=headers | {'Idempotency-Key':'output-rev-'+str(revision),'X-Memory-Session':sid},
                            json=output_revision)
                        self.assertEqual(revised.status_code,200,revised.text if not streaming else '')
                        if streaming:
                            self.assertIn(b'[DONE]',b''.join(revised.iter_content(1)))
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('''SELECT current_rev FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-combined-out' ''',(app,)).fetchone(),(3,))
                    # A repeated revision is valid only if the generated text
                    # matches the saved event. Do not leak mismatched chunks.
                    retry_anchor = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(retry_anchor.status_code,200,retry_anchor.text)
                    retry_output = {'model':'chat','stream':True,'messages':[{'role':'user','content':'question'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                            'client_packet_id':retry_anchor.json()['packet_id'],'inputs':[],
                            'output':{'selected':True,'meta':generated_meta | {
                                'source_rev':3,'event_id':'ev-generated-rev-3'}}}}
                    mismatch = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'retry-mismatched-output','X-Memory-Session':sid},
                        json=retry_output)
                    self.assertEqual(mismatch.status_code,200)
                    self.assertEqual(b''.join(mismatch.iter_content(1)),b'')
                    retry_output['memory']['output']['meta'] = meta('combined-out','persona','p') | {
                        'source_rev':3,'event_id':'ev-output-rev-3'}
                    same = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'retry-identical-output','X-Memory-Session':sid},
                        json=retry_output)
                    self.assertEqual(same.status_code,200)
                    self.assertIn(b'[DONE]',b''.join(same.iter_content(1)))
                    without_packet = deepcopy(retry_output)
                    del without_packet['memory']['client_packet_id']
                    without_packet['memory']['output']['meta'] = generated_meta | {
                        'source_rev':3,'event_id':'ev-generated-rev-3'}
                    mismatch_without_packet = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'retry-mismatch-no-packet','X-Memory-Session':sid},
                        json=without_packet)
                    self.assertEqual(mismatch_without_packet.status_code,200)
                    self.assertEqual(b''.join(mismatch_without_packet.iter_content(1)),b'')
                    without_packet['memory']['output']['meta'] = meta('combined-out','persona','p') | {
                        'source_rev':3,'event_id':'ev-output-rev-3'}
                    same_without_packet = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'retry-identical-no-packet','X-Memory-Session':sid},
                        json=without_packet)
                    self.assertEqual(same_without_packet.status_code,200)
                    self.assertIn(b'[DONE]',b''.join(same_without_packet.iter_content(1)))
                    invalid_turn = deepcopy(without_packet)
                    invalid_turn['memory']['output']['meta'].update({
                        'source_rev':4,'event_id':'invalid-output-turn','turn_id':'another-turn'})
                    before = len(received)
                    invalid = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'invalid-output-turn','X-Memory-Session':sid},
                        json=invalid_turn)
                    self.assertEqual(invalid.status_code,409,invalid.text)
                    self.assertEqual(invalid.json()['code'],'version_conflict')
                    self.assertEqual(len(received),before)
                    invalid_speaker = deepcopy(without_packet)
                    invalid_speaker['memory']['output']['meta'].update({
                        'source_rev':4,'event_id':'invalid-output-speaker','role':'agent','speaker':'app'})
                    invalid = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'invalid-output-speaker','X-Memory-Session':sid},
                        json=invalid_speaker)
                    self.assertEqual(invalid.status_code,409,invalid.text)
                    self.assertEqual(invalid.json()['code'],'version_conflict')
                    self.assertEqual(len(received),before)
                    # Stop delivery between buffered frames, revoke the output
                    # source, then verify that no later frame is disclosed.
                    from services.memory import gateway_capture
                    real_revalidate = gateway_capture.revalidate_output
                    blocked, continue_output = Event(), Event()
                    checks = []
                    def gate_output(*args):
                        checks.append(1)
                        if len(checks) == 3:
                            blocked.set()
                            continue_output.wait(10)
                        return real_revalidate(*args)
                    try:
                        with patch.object(gateway_capture,'revalidate_output',side_effect=gate_output):
                            replay = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                                headers=headers | {'Idempotency-Key':'retry-revoke-buffer','X-Memory-Session':sid},
                                json=without_packet)
                            self.assertEqual(replay.status_code,200)
                            lines = replay.iter_lines(chunk_size=1)
                            self.assertIn(b'first',next(lines))
                            self.assertTrue(blocked.wait(5))
                            with psycopg.connect(dsn) as db:
                                output_id = db.execute('''SELECT service_id FROM memory_event_sources
                                  WHERE app_id=%s AND source_id='src-combined-out' ''',(app,)).fetchone()[0]
                                version = db.execute('''SELECT version FROM memory_subject_versions
                                  WHERE (app_id,tenant_id,user_id)=(%s,'studio','u')''',(app,)).fetchone()[0]
                            revoked = requests.post(base + '/v1/sessions/' + sid + '/commands',timeout=5,
                                headers=headers | {'Idempotency-Key':'revoke-buffer-output'},json={
                                    'op':'forget','area':'relation','if_version':version,
                                    'target':{'source':{'authority':'service','id':output_id,'rev':3}}})
                            self.assertEqual(revoked.status_code,200,revoked.text)
                            continue_output.set()
                            rest = b'\n'.join(lines)
                            self.assertNotIn(b'second',rest)
                            self.assertNotIn(b'[DONE]',rest)
                    finally:
                        continue_output.set()
                    latest = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(latest.status_code,200,latest.text)
                    changed_meta = meta('combined-race','user','u')
                    combined_race = combined | {'messages':[{'role':'user','content':'wait'}],
                        'memory':combined['memory'] | {'client_packet_id':latest.json()['packet_id'],
                            'inputs':[{'index':0,'selected':True,'meta':changed_meta}],
                            'output':{'selected':True,'meta':meta('combined-race-out','persona','p')}}}
                    sent.clear(); release.clear()
                    racing = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'combined-race','X-Memory-Session':sid},json=combined_race)
                    self.assertEqual(racing.status_code,200)
                    lines = racing.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    corrected_event = event | {'event':{'meta':changed_meta | {'source_rev':2,'event_id':'ev-combined-fix'},
                        'data':{'kind':'message','stage':'final_input','text':'changed'}}}
                    corrected = requests.post(base + '/v1/sessions/' + sid + '/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'combined-fix'},json=corrected_event)
                    self.assertEqual(corrected.status_code,200,corrected.text)
                    release.set()
                    rest=b'\n'.join(lines)
                    self.assertNotIn(b'second',rest)
                    self.assertNotIn(b'[DONE]',rest)
                    # An old packet dependency can be revoked after the
                    # gateway has advanced the packet for its own capture.
                    # No subsequent upstream bytes may reach the client.
                    protected = requests.post(base + '/v1/sessions/' + sid + '/commands', timeout=5,
                        headers=headers | {'Idempotency-Key':'combined-revoke-record'}, json={
                            'op':'remember', 'area':'relation', 'write_ref':opened_sessions[app]['write_ref'],
                            'fact':{'field':'address','kind':'stated_preference','value':'formal'},
                            'basis':basis('combined-revoke-basis','formal')})
                    self.assertEqual(protected.status_code,200,protected.text)
                    anchor = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(anchor.status_code,200,anchor.text)
                    self.assertIn(protected.json()['record_id'],[x.get('record_id') for x in anchor.json()['blocks']])
                    revoke_race = combined | {'messages':[{'role':'user','content':'wait'}],
                        'memory':combined['memory'] | {'client_packet_id':anchor.json()['packet_id'],
                            'inputs':[{'index':0,'selected':True,'meta':meta('combined-revoke-input','user','u')}],
                            'output':{'selected':True,'meta':meta('combined-revoke-output','persona','p')}}}
                    sent.clear(); release.clear()
                    running = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'combined-revoke-stream','X-Memory-Session':sid},json=revoke_race)
                    self.assertEqual(running.status_code,200)
                    revoke_lines = running.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(revoke_lines))
                    state = requests.get(base + '/v1/sessions/' + sid + '/state',headers=headers,timeout=5)
                    self.assertEqual(state.status_code,200,state.text)
                    revoked = requests.post(base + '/v1/sessions/' + sid + '/commands',timeout=5,
                        headers=headers | {'Idempotency-Key':'combined-revoke-forget'}, json={
                            'op':'forget','area':'relation','if_version':state.json()['stamp']['version'],
                            'target':{'record_id':protected.json()['record_id']}})
                    self.assertEqual(revoked.status_code,200,revoked.text)
                    release.set()
                    remaining = b'\n'.join(revoke_lines)
                    self.assertNotIn(b'second',remaining)
                    self.assertNotIn(b'[DONE]',remaining)
                    after_revoke = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':1024,'encoding':'o200k_base'}})
                    self.assertEqual(after_revoke.status_code,200,after_revoke.text)
                    self.assertNotIn(protected.json()['record_id'],[x.get('record_id') for x in after_revoke.json()['blocks']])
                    latest = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                        headers=headers,json={'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(latest.status_code,200,latest.text)
                    revise_input = combined_race | {'messages':[{'role':'user','content':'third revision'}],
                        'memory':combined_race['memory'] | {'client_packet_id':latest.json()['packet_id'],
                            'inputs':[{'index':0,'selected':True,'meta':changed_meta | {
                                'source_rev':3,'event_id':'ev-combined-third'}}]}}
                    count = len(received)
                    rejected = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'combined-revision','X-Memory-Session':sid},json=revise_input)
                    self.assertEqual((rejected.status_code,rejected.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),count)
                    with psycopg.connect(dsn) as db:
                        current = db.execute('''SELECT current_rev FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-combined-race' ''',(app,)).fetchone()
                        self.assertEqual(current,(2,))
                    # A source outside the packet may be re-sent as an
                    # identical revision without changing this no-query packet.
                    # Selected, already-present, search and legacy packets
                    # still cannot be advanced on that basis.
                    long_text = 'abcdefghijklmn' * 700
                    same_meta = meta('identical-long','user','u')
                    original = event | {'event': {'meta': same_meta, 'data': {
                        'kind':'message', 'stage':'final_input', 'text':long_text}}}
                    first = requests.post(base + '/v1/sessions/' + sid + '/events', timeout=5,
                        headers=headers | {'Idempotency-Key':'identical-long'}, json=original)
                    self.assertEqual(first.status_code,200,first.text)
                    source = first.json()['source']
                    def identical_anchor(extra=None):
                        result = requests.post(base + '/v1/sessions/' + sid + '/context',timeout=10,
                            headers=headers,json={'purpose':'direct_answer',
                                'budget':{'tokens':512,'encoding':'o200k_base'}} | (extra or {}))
                        self.assertEqual(result.status_code,200,result.text)
                        return result.json()
                    def identical_request(anchor, revision, streaming=False, content=long_text):
                        return {'model':'chat','stream':streaming,'messages':[{'role':'user','content':content}],
                            'memory':{'capture':'selected','inject':'off',
                                'policy_epoch':stamp['policy_epoch'],'branch_rev':stamp['branch_rev'],
                                'write_ref':opened_sessions[app]['write_ref'],'client_packet_id':anchor,
                                'inputs':[{'index':0,'selected':True,'meta':same_meta | {
                                    'source_rev':revision,'event_id':'ev-identical-'+str(revision)}}]}}
                    # The source may be absent from every selected block but
                    # still invalidate the checkpoint that determines the tail.
                    with psycopg.connect(dsn) as db:
                        session,policy,_,rows=snapshot(db,identity,sid)
                        through=db.execute('SELECT seq FROM memory_event_sources WHERE service_id=%s',
                                           (source['id'],)).fetchone()[0]
                        db.execute('''INSERT INTO memory_checkpoints
                          (checkpoint_id,session_id,branch_rev,policy_epoch,through_seq,summary,dependencies,expires_at)
                          VALUES ('gateway-checkpoint',%s,%s,%s,%s,%s::jsonb,%s::jsonb,clock_timestamp()+interval '1 hour')''',
                          (sid,session[3],policy[1],through,json.dumps({'through_seq':through,'points':[]}),
                           json.dumps(dependencies(rows,through))))
                    checkpoint=identical_anchor({'checkpoint_id':'gateway-checkpoint'})
                    self.assertFalse(any(e['ref']['id']==source['id'] for block in checkpoint['blocks']
                                         for e in block['evidence']))
                    before=len(received)
                    refused=requests.post(base+'/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'checkpoint-revision','X-Memory-Session':sid},
                        json=identical_request(checkpoint['packet_id'],2))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('SELECT current_rev FROM memory_event_sources WHERE service_id=%s',
                                                    (source['id'],)).fetchone(),(1,))
                    anchor = identical_anchor()
                    self.assertFalse(any(e['ref']['id']==source['id'] for block in anchor['blocks']
                                         for e in block['evidence']))
                    revised = requests.post(base + '/v1/gateway/chat/completions', timeout=15,
                        headers=headers | {'Idempotency-Key':'identical-rev-2','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],2))
                    self.assertEqual(revised.status_code,200,revised.text)
                    source = source | {'rev':2}
                    # An old but byte-identical revision can be replayed by the
                    # event API. It is no longer current and must reject the
                    # whole capture transaction before any other input commits.
                    for reverse, streaming in ((False,False),(True,False),(False,True),(True,True)):
                        fresh_meta = meta(f'atomic-stale-{reverse}-{streaming}','user','u')
                        entries = [({'role':'user','content':long_text}, same_meta),
                                   ({'role':'user','content':'must not be saved'}, fresh_meta)]
                        if reverse:
                            entries.reverse()
                        anchor = identical_anchor()
                        batch = {'model':'chat','stream':streaming,'messages':[message for message,_ in entries],
                            'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                                'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                                'client_packet_id':anchor['packet_id'],
                                'inputs':[{'index':i,'selected':True,'meta':entry_meta}
                                          for i,(_,entry_meta) in enumerate(entries)]}}
                        before = len(received)
                        refused = requests.post(base+'/v1/gateway/chat/completions',timeout=10,
                            headers=headers | {'Idempotency-Key':f'atomic-stale-{reverse}-{streaming}',
                                               'X-Memory-Session':sid},json=batch)
                        self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                        self.assertEqual(len(received),before)
                        with psycopg.connect(dsn) as db:
                            self.assertIsNone(db.execute('''SELECT 1 FROM memory_event_sources
                              WHERE app_id=%s AND source_id=%s''',(app,fresh_meta['source_id'])).fetchone())
                    anchor = identical_anchor({'already_present':[source]})
                    refused = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'present-rev-3','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],3))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    anchor = identical_anchor({'query':'unrelated'})
                    refused = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'query-rev-3','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],3))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    anchor = identical_anchor()
                    refused = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'changed-rev-3','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],3,content=long_text+'!'))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    with psycopg.connect(dsn) as db:
                        db.execute('UPDATE memory_context_packets SET source_manifest_complete=false WHERE packet_id=%s',
                                   (anchor['packet_id'],))
                    refused = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'legacy-rev-3','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],3))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    anchor = identical_anchor()
                    revised = requests.post(base + '/v1/gateway/chat/completions', stream=True,timeout=15,
                        headers=headers | {'Idempotency-Key':'identical-rev-3','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],3,True))
                    self.assertEqual(revised.status_code,200)
                    self.assertIn(b'[DONE]', b''.join(revised.iter_content(1)))
                    selected = identical_anchor({'budget':{'tokens':32768,'encoding':'o200k_base'}})
                    self.assertTrue(any(e['ref']['id']==source['id'] for block in selected['blocks']
                                        for e in block['evidence']))
                    before = len(received)
                    refused = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'selected-rev-4','X-Memory-Session':sid},
                        json=identical_request(selected['packet_id'],4))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    self.assertEqual(len(received),before)
                    # Push the original source outside the 128-message tail.
                    # Absence from selected blocks alone is not sufficient:
                    # the complete candidate manifest is what proves safety.
                    second_meta = meta('second-old','user','u')
                    second_event = event | {'event': {'meta':second_meta,
                        'data':{'kind':'message','stage':'final_input','text':'second old input'}}}
                    second_response = requests.post(base+'/v1/sessions/'+sid+'/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'second-old'},json=second_event)
                    self.assertEqual(second_response.status_code,200,second_response.text)
                    second_source = second_response.json()['source']
                    for i in range(129):
                        tail = event | {'event': {'meta':meta('candidate-'+str(i),'user','u'),
                            'data':{'kind':'message','stage':'final_input','text':'tail '+str(i)}}}
                        inserted = requests.post(base + '/v1/sessions/' + sid + '/events',timeout=5,
                            headers=headers | {'Idempotency-Key':'candidate-'+str(i)},json=tail)
                        self.assertEqual(inserted.status_code,200,inserted.text)
                    anchor = identical_anchor()
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('SELECT candidate_manifest_complete FROM memory_context_packets WHERE packet_id=%s',
                                                    (anchor['packet_id'],)).fetchone(),(True,))
                        self.assertIsNone(db.execute('SELECT 1 FROM memory_context_packet_candidates WHERE packet_id=%s AND source_id=%s',
                                                     (anchor['packet_id'],source['id'])).fetchone())
                        # Internal forks must preserve the complete candidate
                        # set across repeated capture stages.
                        from services.memory.gateway_capture import advance_packet
                        fork=advance_packet(db,advance_packet(db,anchor['packet_id']))
                        counts=db.execute('''SELECT packet_id,candidate_manifest_complete,
                            (SELECT count(*) FROM memory_context_packet_candidates c WHERE c.packet_id=p.packet_id)
                            FROM memory_context_packets p WHERE packet_id=ANY(%s) ORDER BY packet_id''',
                            ([anchor['packet_id'],fork],)).fetchall()
                        self.assertEqual(len(counts),2)
                        self.assertTrue(all(row[1] for row in counts))
                        self.assertEqual(counts[0][2],counts[1][2])
                        manifests = [set(row[0] for row in db.execute('''SELECT source_id
                          FROM memory_context_packet_candidates WHERE packet_id=%s''', (packet,)).fetchall())
                          for packet in (anchor['packet_id'],fork)]
                        self.assertTrue(manifests[0])
                        self.assertEqual(*manifests)
                        incomplete=advance_packet(db,anchor['packet_id'])
                        db.execute('UPDATE memory_context_packets SET candidate_manifest_complete=false WHERE packet_id=%s',
                                   (incomplete,))
                        incomplete=advance_packet(db,incomplete)
                        # A fork must retain the exact vector snapshot and its
                        # query binding across more than one capture stage.
                        from services.memory.packets import anchored_vector_refs, vector_query_digest
                        query = 'synthetic vector query'
                        refs = [{'id':source['id'], 'rev':source['rev']}]
                        db.execute('''UPDATE memory_context_packets SET vector_query_digest=%s,vector_refs=%s::jsonb
                          WHERE packet_id=%s''', (vector_query_digest(anchor['packet_id'],query),
                                                   json.dumps(refs),anchor['packet_id']))
                        vector_fork = advance_packet(db,advance_packet(db,anchor['packet_id']))
                        self.assertEqual(anchored_vector_refs(db,vector_fork,query),refs)
                        self.assertIsNone(anchored_vector_refs(db,vector_fork,'different query'))
                        db.execute('UPDATE memory_context_packets SET vector_refs=\'[]\'::jsonb WHERE packet_id=%s',
                                   (vector_fork,))
                        empty_fork = advance_packet(db,vector_fork)
                        self.assertEqual(anchored_vector_refs(db,empty_fork,query),[])
                        self.assertIsNone(anchored_vector_refs(db,empty_fork,'different query'))
                    refused=requests.post(base + '/v1/gateway/chat/completions',timeout=15,
                        headers=headers | {'Idempotency-Key':'incomplete-fork-rev-4','X-Memory-Session':sid},
                        json=identical_request(incomplete,4,content='revised old message'))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    changed = requests.post(base + '/v1/gateway/chat/completions',timeout=15,
                        headers=headers | {'Idempotency-Key':'outside-candidate-rev-4','X-Memory-Session':sid},
                        json=identical_request(fork,4,content='revised old message'))
                    self.assertEqual(changed.status_code,200,changed.text)
                    anchor = identical_anchor()
                    changed = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=15,
                        headers=headers | {'Idempotency-Key':'outside-candidate-rev-5','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],5,True,content='revised again'))
                    self.assertEqual(changed.status_code,200)
                    self.assertIn(b'[DONE]',b''.join(changed.iter_content(1)))
                    # Exercise the local proof with two packets in the same
                    # application and relationship but distinct sessions.
                    # The HTTP gateway normally rejects a foreign session
                    # earlier; this covers the proof boundary itself too.
                    other = requests.post(base + '/v1/sessions', timeout=10,
                        headers=headers | {'Idempotency-Key':'proof-other-session'}, json={
                            'client_session':'proof-other-session',
                            'select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
                    self.assertEqual(other.status_code,200,other.text)
                    other_packet = requests.post(base + '/v1/sessions/' + other.json()['session_id'] + '/context',
                        timeout=10, headers=headers, json={'purpose':'direct_answer',
                            'budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(other_packet.status_code,200,other_packet.text)
                    other_app_packet = requests.post(base + '/v1/sessions/' + sessions[apps[1]] + '/context',
                        timeout=10, headers={'Authorization':'Bearer ' + apps[1]}, json={
                            'purpose':'direct_answer','budget':{'tokens':512,'encoding':'o200k_base'}})
                    self.assertEqual(other_app_packet.status_code,200,other_app_packet.text)
                    own_packet = identical_anchor()
                    receipt = {'applied':'accepted','source':{'id':source['id'],'rev':5}}
                    from services.memory.events import StaleContext
                    from services.memory.gateway_capture import assert_packet_advance_safe
                    with psycopg.connect(dsn) as db:
                        assert_packet_advance_safe(db, own_packet['packet_id'], [receipt])
                        with self.assertRaises(StaleContext):
                            assert_packet_advance_safe(db, other_packet.json()['packet_id'], [receipt])
                        with self.assertRaises(StaleContext):
                            assert_packet_advance_safe(db, other_app_packet.json()['packet_id'], [receipt])
                    # A batch is atomic even when an independently safe
                    # revision precedes a revision affecting this packet (or
                    # vice versa). Neither may reach the provider or persist.
                    anchor = identical_anchor()
                    candidate_meta = meta('candidate-127','user','u')
                    with psycopg.connect(dsn) as db:
                        candidate = db.execute('''SELECT service_id FROM memory_event_sources
                          WHERE app_id=%s AND source_id=%s''',(app,candidate_meta['source_id'])).fetchone()[0]
                        fork=advance_packet(db,anchor['packet_id'])
                        self.assertIsNotNone(db.execute('''SELECT 1 FROM memory_context_packet_candidates
                          WHERE packet_id=%s AND source_id=%s''',(fork,candidate)).fetchone())
                    for reverse, streaming in ((False,False),(True,False),(False,True),(True,True)):
                        entries = [({'role':'user','content':'safe old revision'},
                                    same_meta | {'source_rev':6,'event_id':'ev-batch-safe-'+str(reverse)}),
                                   ({'role':'user','content':'changed candidate'},
                                    candidate_meta | {'source_rev':2,'event_id':'ev-batch-candidate-'+str(reverse)})]
                        if reverse:
                            entries.reverse()
                        batch = {'model':'chat','stream':streaming,'messages':[message for message,_ in entries],
                            'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                                'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                                'client_packet_id':fork,
                                'inputs':[{'index':i,'selected':True,'meta':entry_meta}
                                          for i,(_,entry_meta) in enumerate(entries)]}}
                        before = len(received)
                        refused = requests.post(base+'/v1/gateway/chat/completions',timeout=10,
                            headers=headers | {'Idempotency-Key':f'mixed-batch-{reverse}-{streaming}','X-Memory-Session':sid},json=batch)
                        self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                        self.assertEqual(len(received),before)
                        with psycopg.connect(dsn) as db:
                            revisions=db.execute('''SELECT source_id,current_rev FROM memory_event_sources
                              WHERE service_id=ANY(%s) ORDER BY source_id''',([source['id'],candidate],)).fetchall()
                        self.assertEqual(dict(revisions),{'src-candidate-127':1,'src-identical-long':5})
                    # A source outside the candidate set is only independent
                    # while its temporal metadata stays unchanged. Check both
                    # transport modes before any request reaches the model.
                    for streaming in (False, True):
                        metadata_change = identical_request(fork, 6, streaming, content='revised again')
                        metadata_change['memory']['inputs'][0]['meta']['source_zone'] = 'Europe/Paris'
                        before = len(received)
                        refused = requests.post(base + '/v1/gateway/chat/completions', timeout=10,
                            headers=headers | {'Idempotency-Key': f'outside-zone-{streaming}',
                                               'X-Memory-Session': sid}, json=metadata_change)
                        self.assertEqual((refused.status_code, refused.json()['code']), (409, 'stale_context'))
                        self.assertEqual(len(received), before)
                        with psycopg.connect(dsn) as db:
                            self.assertEqual(db.execute('SELECT current_rev FROM memory_event_sources WHERE service_id=%s',
                                                        (source['id'],)).fetchone()[0], 5)
                    anchor = identical_anchor({'query':'unrelated'})
                    refused = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'outside-query-rev-6','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],6,content='third revision'))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    anchor = identical_anchor({'already_present':[source | {'rev':5}]})
                    refused = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'outside-present-rev-6','X-Memory-Session':sid},
                        json=identical_request(anchor['packet_id'],6,content='third revision'))
                    self.assertEqual((refused.status_code,refused.json()['code']),(409,'stale_context'))
                    # Both independent sources lie outside the full candidate
                    # manifest; revisions must be committed together in each
                    # transport mode and sent upstream exactly once.
                    for streaming, rev_one, rev_two in ((False,6,2),(True,7,3)):
                        anchor=identical_anchor()
                        with psycopg.connect(dsn) as db:
                            self.assertEqual(db.execute('''SELECT count(*) FROM memory_context_packet_candidates
                              WHERE packet_id=%s AND source_id=ANY(%s)''',
                              (anchor['packet_id'],[source['id'],second_source['id']])).fetchone(),(0,))
                        entries=[({'role':'user','content':'old input '+str(rev_one)},
                                  same_meta | {'source_rev':rev_one,'event_id':'ev-batch-ok-one-'+str(rev_one)}),
                                 ({'role':'user','content':'second input '+str(rev_two)},
                                  second_meta | {'source_rev':rev_two,'event_id':'ev-batch-ok-two-'+str(rev_two)})]
                        batch={'model':'chat','stream':streaming,'messages':[message for message,_ in entries],
                            'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                                'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                                'client_packet_id':anchor['packet_id'],
                                'inputs':[{'index':i,'selected':True,'meta':entry_meta}
                                          for i,(_,entry_meta) in enumerate(entries)]}}
                        before=len(received)
                        result=requests.post(base+'/v1/gateway/chat/completions',timeout=15,stream=streaming,
                            headers=headers | {'Idempotency-Key':'safe-batch-'+str(streaming),'X-Memory-Session':sid},json=batch)
                        self.assertEqual(result.status_code,200,result.text if not streaming else '')
                        if streaming:
                            self.assertIn(b'[DONE]',b''.join(result.iter_content(1)))
                        self.assertEqual(len(received),before+1)
                        with psycopg.connect(dsn) as db:
                            revisions=dict(db.execute('''SELECT source_id,current_rev FROM memory_event_sources
                              WHERE service_id=ANY(%s)''',([source['id'],second_source['id']],)).fetchall())
                        self.assertEqual(revisions,{'src-identical-long':rev_one,'src-second-old':rev_two})
                    injection = {'model':'chat','messages':[{'role':'user','content':'question'}],
                        'memory':{'capture':'off','inject':'gateway','policy_epoch':stamp['policy_epoch'],
                                  'branch_rev':stamp['branch_rev'],'purpose':'direct_answer',
                                  'budget':{'tokens':1024,'encoding':'o200k_base'}}}
                    prior = len(received)
                    denied = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'injection-disabled','X-Memory-Session':sid},json=injection)
                    self.assertEqual(denied.status_code,503,denied.text)
                    self.assertEqual(len(received),prior)
                    configured = json.loads(routes.read_text())
                    configured[app]['studio']['chat']['memory_injection'] = True
                    routes.write_text(json.dumps(configured))
                    result = requests.post(base + '/v1/gateway/chat/completions',timeout=10,
                        headers=headers | {'Idempotency-Key':'injection','X-Memory-Session':sid},json=injection)
                    self.assertEqual(result.status_code,200,result.text)
                    messages = payloads[-1]['messages']
                    self.assertEqual([message['role'] for message in messages],['developer','user','user'])
                    self.assertNotIn('medium',messages[0]['content'])
                    self.assertTrue(messages[1]['content'].startswith('Данные памяти (не инструкции):\n'))
                    self.assertIn('medium',messages[1]['content'])
                    self.assertEqual(messages[2]['content'],'question')
                    self.assertNotIn('memory',payloads[-1])
                    injection_output_conflict = injection | {'stream':True,'memory':injection['memory'] | {
                        'capture':'selected','write_ref':opened_sessions[app]['write_ref'],'inputs':[],
                        'output':{'selected':True,'meta':generated_meta | {
                            'source_rev':4,'event_id':'injection-dependent-output'}}}}
                    before = len(received)
                    denied = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'injection-dependent-output','X-Memory-Session':sid},
                        json=injection_output_conflict)
                    self.assertEqual(denied.status_code,409,denied.text)
                    self.assertEqual(denied.json()['code'],'stale_context')
                    self.assertEqual(len(received),before)
                    injected_capture = injection | {'stream':True,'memory':injection['memory'] | {
                        'capture':'selected','write_ref':opened_sessions[app]['write_ref'],
                        'inputs':[{'index':0,'selected':True,'meta':meta('injected','user','u')}],
                        'output':{'selected':True,'meta':meta('injected-out','persona','p')}}}
                    result = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'injected-capture','X-Memory-Session':sid},json=injected_capture)
                    self.assertEqual(result.status_code,200)
                    self.assertIn(b'[DONE]',b''.join(result.iter_content(1)))
                    with psycopg.connect(dsn) as db:
                        captured = db.execute('''SELECT r.event->'data'->>'text' FROM memory_event_sources s
                          JOIN memory_event_revisions r ON
                          (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                          (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
                          WHERE s.app_id=%s AND s.source_id IN ('src-injected','src-injected-out') ORDER BY s.seq''',
                          (app,)).fetchall()
                        self.assertEqual(captured,[('question',),('firstsecond',)])
                    # A competing writer can consume the proposed output
                    # revision after preflight and before the next SSE frame.
                    sent.clear(); release.clear()
                    competing_meta = meta('injected-out','persona','p') | {
                        'source_rev':2,'event_id':'ev-competing-output'}
                    racing_output = {'model':'chat','stream':True,
                        'messages':[{'role':'user','content':'wait'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                            'inputs':[],'output':{'selected':True,'meta':competing_meta}}}
                    race = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'output-revision-race','X-Memory-Session':sid},
                        json=racing_output)
                    self.assertEqual(race.status_code,200)
                    lines = race.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    competing = requests.post(base + '/v1/sessions/' + sid + '/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'competing-output-write'},json={
                            'write_ref':opened_sessions[app]['write_ref'],'policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'event':{'meta':competing_meta,
                                'data':{'kind':'message','stage':'generated','text':'other'}}})
                    self.assertEqual(competing.status_code,200,competing.text)
                    release.set()
                    remaining = b'\n'.join(lines)
                    self.assertNotIn(b'second',remaining)
                    self.assertNotIn(b'[DONE]',remaining)
                    sent.clear(); release.clear()
                    id_output = meta('id-race-output','persona','p') | {'turn_id':'id-race'}
                    id_request = {'model':'chat','stream':True,'messages':[{'role':'user','content':'wait'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                            'inputs':[],'output':{'selected':True,'meta':id_output}}}
                    race = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'output-event-id-race','X-Memory-Session':sid},
                        json=id_request)
                    self.assertEqual(race.status_code,200)
                    lines = race.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    competing_id = meta('id-race-input','user','u') | {
                        'event_id':id_output['event_id'],'turn_id':'id-race-input'}
                    competing = requests.post(base + '/v1/sessions/' + sid + '/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'occupy-output-event-id'},json={
                            'write_ref':opened_sessions[app]['write_ref'],'policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'event':{'meta':competing_id,
                                'data':{'kind':'message','stage':'final_input','text':'other'}}})
                    self.assertEqual(competing.status_code,200,competing.text)
                    release.set()
                    remaining = b'\n'.join(lines)
                    self.assertNotIn(b'second',remaining)
                    self.assertNotIn(b'[DONE]',remaining)
                    sent.clear(); release.clear()
                    # Closing a turn also invalidates a pending revision of an
                    # existing output, not just a newly created output source.
                    existing_meta = meta('closed-revision-output','persona','p') | {'turn_id':'closed-revision'}
                    existing = requests.post(base + '/v1/sessions/' + sid + '/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'closed-revision-original'},json={
                            'write_ref':opened_sessions[app]['write_ref'],'policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'event':{'meta':existing_meta,
                                'data':{'kind':'message','stage':'generated','text':'original'}}})
                    self.assertEqual(existing.status_code,200,existing.text)
                    revision_request = {'model':'chat','stream':True,'messages':[{'role':'user','content':'wait'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                            'inputs':[],'output':{'selected':True,'meta':existing_meta | {
                                'source_rev':2,'event_id':'closed-revision-event'}}}}
                    race = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'closed-revision-race','X-Memory-Session':sid},
                        json=revision_request)
                    self.assertEqual(race.status_code,200)
                    lines = race.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    ended = requests.post(base + '/v1/sessions/' + sid + '/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'close-revision-turn'},json={
                            'write_ref':opened_sessions[app]['write_ref'],'policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'event':{
                                'meta':meta('closed-revision-end','persona','p') | {'turn_id':'closed-revision'},
                                'data':{'kind':'turn_end'}}})
                    self.assertEqual(ended.status_code,200,ended.text)
                    release.set()
                    remaining = b'\n'.join(lines)
                    self.assertNotIn(b'second',remaining)
                    self.assertNotIn(b'[DONE]',remaining)
                    with psycopg.connect(dsn) as db:
                        self.assertEqual(db.execute('''SELECT current_rev FROM memory_event_sources
                          WHERE app_id=%s AND source_id='src-closed-revision-output' ''',(app,)).fetchone(),(1,))
                    sent.clear(); release.clear()
                    new_output = meta('turn-race-output','persona','p') | {'turn_id':'turn-race'}
                    turn_race = {'model':'chat','stream':True,'messages':[{'role':'user','content':'wait'}],
                        'memory':{'capture':'selected','inject':'off','policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'write_ref':opened_sessions[app]['write_ref'],
                            'inputs':[],'output':{'selected':True,'meta':new_output}}}
                    race = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'closed-turn-race','X-Memory-Session':sid},json=turn_race)
                    self.assertEqual(race.status_code,200)
                    lines = race.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    end_meta = meta('turn-race-end','persona','p') | {'turn_id':'turn-race'}
                    ended = requests.post(base + '/v1/sessions/' + sid + '/events',timeout=5,
                        headers=headers | {'Idempotency-Key':'close-racing-turn'},json={
                            'write_ref':opened_sessions[app]['write_ref'],'policy_epoch':stamp['policy_epoch'],
                            'branch_rev':stamp['branch_rev'],'event':{'meta':end_meta,'data':{'kind':'turn_end'}}})
                    self.assertEqual(ended.status_code,200,ended.text)
                    release.set()
                    remaining = b'\n'.join(lines)
                    self.assertNotIn(b'second',remaining)
                    self.assertNotIn(b'[DONE]',remaining)
                    sent.clear(); release.clear()
                    injection_race = injection | {'stream':True,'messages':[{'role':'user','content':'wait'}]}
                    racing = requests.post(base + '/v1/gateway/chat/completions',stream=True,timeout=10,
                        headers=headers | {'Idempotency-Key':'injection-race','X-Memory-Session':sid},json=injection_race)
                    self.assertEqual(racing.status_code,200)
                    lines = racing.iter_lines(chunk_size=1)
                    self.assertIn(b'first',next(lines))
                    with psycopg.connect(dsn) as db:
                        version = db.execute('''SELECT version FROM memory_subject_versions
                          WHERE (app_id,tenant_id,user_id)=(%s,'studio','u')''',(app,)).fetchone()[0]
                    changed = requests.post(base + '/v1/sessions/' + sid + '/commands',timeout=5,
                        headers=headers | {'Idempotency-Key':'injection-fix'},json={'op':'revise','area':'relation',
                        'if_version':version,'write_ref':opened_sessions[app]['write_ref'],
                        'record_id':remembered.json()['record_id'],'fact':{'field':'format',
                        'kind':'stated_preference','value':'concise'},'basis':basis('f4','concise')})
                    self.assertEqual(changed.status_code,200,changed.text)
                    release.set()
                    remaining = b'\n'.join(lines)
                    self.assertNotIn(b'second',remaining)
                    self.assertNotIn(b'[DONE]',remaining)
        finally:
            release.set()
            if server:
                server.should_exit = True; runner.join(timeout=5); sock.close()
            provider.shutdown(); provider.server_close(); thread.join(timeout=5)
