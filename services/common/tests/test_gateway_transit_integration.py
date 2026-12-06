"""Real HTTP provider and PostgreSQL boundary for buffered gateway transit."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
from threading import Event, Thread
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import register
from services.memory.register_contact import register_contact


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class GatewayTransitTest(unittest.TestCase):
    def test_one_attempt_is_scoped_and_revocation_fences_delivery(self):
        import psycopg
        dsn = f"postgresql://companion_memory:test-memory@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memory"
        apps = ('gateway-a', 'gateway-b')
        with psycopg.connect(dsn) as db:
            migrate(db, 'memory')
            for app in apps:
                register(db, {'app_id': app, 'config_revision': 1, 'tenants': ['studio'],
                    'config': {'memory_mode': 'off'}, 'credential': {'sha256': hashlib.sha256(app.encode()).hexdigest(),
                    'principal': 'backend', 'tenants': ['studio'], 'permissions': ['session.open', 'model.proxy']}})
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u',
                    'persona': 'p', 'relation': 'r', 'channel': 'web', 'audience': 'private'})
        started, release = Event(), Event()
        received = []
        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                content = self.rfile.read(int(self.headers['Content-Length']))
                received.append((self.headers.get('Authorization'), json.loads(content)))
                if b'trigger-error' in content:
                    self.send_response(500); self.end_headers(); return
                started.set()
                release.wait(10)
                message = {'role': 'assistant', 'content': 'ok'}
                if b'trigger-tool-output' in content:
                    message['tool_calls'] = [{'id':'tool-id','type':'function','function':{'name':'f','arguments':'{}'}}]
                data = json.dumps({'id': 'reply', 'object': 'chat.completion', 'created': 1, 'model': 'provider-model',
                    'choices': [{'index': 0, 'message': message, 'finish_reason': 'stop'}]}).encode()
                if b'trigger-duplicate-json' in content:
                    data = data.replace(b'"role": "assistant"', b'"role": "assistant", "role": "user"')
                if b'trigger-nan-json' in content:
                    data = data[:-1] + b', "usage": NaN}'
                if b'trigger-overflow-json' in content:
                    data = data[:-1] + b', "usage": 1e999}'
                self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
            def log_message(self, *args): pass
        upstream = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
        thread = Thread(target=upstream.serve_forever, daemon=True); thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'routes.json'
                url = f'http://127.0.0.1:{upstream.server_port}/chat/completions'
                path.write_text(json.dumps({a: {'studio': {'chat-main': {'url': url, 'token': a+'-provider',
                    'model': 'provider-model'}}} for a in apps}))
                env = {'COMPANION_SERVICE': 'memory', 'DATABASE_URL': dsn, 'MEMORY_GATEWAY_ROUTES_FILE': str(path),
                       'MEMORY_GATEWAY_HASH_KEY': 'disposable-gateway-hmac-key-32-bytes'}
                with patch.dict(os.environ, env):
                    client = TestClient(create_app())
                    sessions = {}
                    for a in apps:
                        response = client.post('/v1/sessions', headers={'Authorization': 'Bearer '+a, 'Idempotency-Key': 'open'},
                            json={'client_session':'chat','select':{'user':'u','persona':'p','channel':'web','audience':'private'}})
                        self.assertEqual(response.status_code, 200, response.text)
                        sessions[a] = response.json()['session_id']
                    body = {'model': 'chat-main', 'messages': [{'role':'user', 'content':'private text'}]}
                    def send(a, key='same', payload=body):
                        return client.post('/v1/gateway/chat/completions', json=payload,
                            headers={'Authorization': 'Bearer '+a, 'Idempotency-Key': key, 'X-Memory-Session': sessions[a]})
                    routes = json.loads(path.read_text())
                    malformed = json.loads(json.dumps(routes))
                    malformed[apps[0]]['studio']['chat-main']['url'] = 42
                    path.write_text(json.dumps(malformed))
                    unavailable = send(apps[0], 'bad-route')
                    self.assertEqual((unavailable.status_code, unavailable.json()['code']), (503, 'unavailable'))
                    self.assertFalse(received)
                    path.write_text(json.dumps(routes))
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        first = pool.submit(send, apps[0]); self.assertTrue(started.wait(5))
                        repeat = pool.submit(send, apps[0]).result(timeout=5)
                        self.assertEqual((repeat.status_code, repeat.json()['code']), (409, 'attempt_unknown'))
                        release.set(); result = first.result(timeout=5)
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertTrue(result.headers['X-Memory-Request-Id'])
                    self.assertEqual(received[0], ('Bearer gateway-a-provider', body | {'model':'provider-model'}))
                    self.assertEqual(send(apps[0]).json()['code'], 'attempt_unknown')
                    self.assertEqual(send(apps[0], payload=body | {'model':'other'}).json()['code'], 'idempotency_conflict')
                    invalid = send(apps[0], key='invalid', payload=body | {'tools': []})
                    self.assertEqual((invalid.status_code, invalid.json()['code']), (400, 'unsupported_format'))
                    self.assertEqual(send(apps[1]).status_code, 200)
                    self.assertEqual(len(received), 2)
                    failed_body = body | {'messages': [{'role': 'user', 'content': 'trigger-error'}]}
                    self.assertEqual(send(apps[0], 'failed', failed_body).status_code, 502)
                    self.assertEqual(send(apps[0], 'failed', failed_body).json()['code'], 'attempt_unknown')
                    started.clear(); release.clear()
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        future = pool.submit(send, apps[0], 'rerouted'); self.assertTrue(started.wait(5))
                        original = json.loads(path.read_text())
                        altered = json.loads(path.read_text())
                        altered[apps[0]]['studio']['chat-main']['model'] = 'new-model'
                        path.write_text(json.dumps(altered))
                        release.set(); rerouted = future.result(timeout=5)
                    self.assertEqual(rerouted.status_code, 503)
                    self.assertNotIn('ok', rerouted.text)
                    path.write_text(json.dumps(original))
                    self.assertEqual(send(apps[0], 'rerouted').json()['code'], 'attempt_unknown')
                    started.clear(); release.clear()
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        future = pool.submit(send, apps[1], 'revoked'); self.assertTrue(started.wait(5))
                        with psycopg.connect(dsn) as db:
                            db.execute("DELETE FROM memory_scope_grants WHERE app_id=%s", (apps[1],))
                        release.set(); revoked = future.result(timeout=5)
                    self.assertEqual(revoked.status_code, 403)
                    self.assertNotIn('ok', revoked.text)
                    with psycopg.connect(dsn) as db:
                        rows = db.execute('SELECT state FROM memory_gateway_attempts WHERE app_id=ANY(%s) ORDER BY created_at',
                                          (list(apps),)).fetchall()
                        self.assertEqual(rows, [('completed',), ('completed',), ('failed',), ('started',), ('started',)])
                    tool_output = body | {'messages':[{'role':'user','content':'trigger-tool-output'}]}
                    denied = send(apps[0], 'unexpected-tool-output', tool_output)
                    self.assertEqual(denied.status_code,502,denied.text)
                    self.assertNotIn('tool-id',denied.text)
                    for trigger in ('trigger-duplicate-json','trigger-nan-json','trigger-overflow-json'):
                        malformed = body | {'messages':[{'role':'user','content':trigger}]}
                        before=len(received)
                        denied=send(apps[0],trigger,malformed)
                        self.assertEqual(denied.status_code,502,denied.text)
                        self.assertNotIn('NaN',denied.text)
                        self.assertEqual(send(apps[0],trigger,malformed).json()['code'],'attempt_unknown')
                        self.assertEqual(len(received),before+1)
        finally:
            release.set(); upstream.shutdown(); upstream.server_close(); thread.join(timeout=5)
