import json
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import tempfile
from threading import Thread
import unittest

import requests

from services.user_profile.memory_evidence_client import Evidence, EvidenceUnavailable, check_evidence, check_ingest


class EvidenceClientTest(unittest.TestCase):
    def test_real_http_preserves_scope_and_complete_fact(self):
        observed = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                observed.append((self.path, self.headers.get('Authorization'),
                                 self.headers.get('X-Expected-App'), self.headers.get('X-Expected-Tenant'), data))
                payload = json.dumps({'eligible': True, 'dependency_id': 'd1', 'source_epoch': 5}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'routes.json'
                path.write_text(json.dumps({'app': {'studio': 'token'}}))
                body = {'user': 'u7', 'scope': {'tenant': 'studio', 'user': 'u7', 'persona': 'mira'},
                        'fact': {'field': 'music.instrument', 'value': 'альт', 'kind': 'stated_fact'},
                        'proof': 'p1', 'qualifier': {'domain': 'music'}, 'purpose': 'read',
                        'as_of': '2026-01-01T00:00:00Z', 'known_at': '2026-01-01T00:00:00Z'}
                result = check_evidence(f'http://127.0.0.1:{server.server_port}', path, 'app', 'studio', body)
                self.assertEqual(result, Evidence('d1', 5))
                self.assertEqual(observed, [('/v1/internal/evidence/check', 'Bearer token', 'app', 'studio', body)])
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_scoped_credential_and_strict_decisions(self):
        class Reply:
            status_code = 200
            value = {'eligible': True, 'dependency_id': 'dep1', 'source_epoch': 4}
            def json(self):
                return self.value
        reply = Reply()
        calls = []
        def post(url, **kwargs):
            calls.append((url, kwargs))
            return reply
        body = {'user': 'u7', 'proof': 'p1', 'scope': {'tenant': 'studio', 'user': 'u7'},
                'fact': {'field': 'music.instrument', 'value': 'альт', 'kind': 'stated_fact'},
                'qualifier': {}, 'purpose': 'ingest', 'as_of': '2026-01-01T00:00:00Z',
                'known_at': '2026-01-01T00:00:00Z'}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            path.write_text(json.dumps({'a': {'studio': 'token-a'}, 'b': {'studio': 'token-b'}}))
            self.assertEqual(check_evidence('http://memory:8000/', path, 'a', 'studio', body, post=post),
                             Evidence('dep1', 4))
            url, kwargs = calls[-1]
            self.assertEqual(url, 'http://memory:8000/v1/internal/evidence/check')
            self.assertEqual(kwargs['headers'], {'Authorization': 'Bearer token-a', 'X-Expected-App': 'a',
                                                'X-Expected-Tenant': 'studio'})
            self.assertFalse(kwargs['allow_redirects'])
            self.assertEqual(kwargs['timeout'], (5, 20))
            self.assertEqual(kwargs['json'], body)
            ingest = {key: body[key] for key in ('user', 'proof', 'fact', 'qualifier', 'as_of', 'known_at')}
            self.assertEqual(check_ingest('http://memory:8000', path, 'a', 'studio', ingest, post=post),
                             Evidence('dep1', 4))
            self.assertEqual(calls[-1][0], 'http://memory:8000/v1/internal/evidence/check-ingest')
            self.assertEqual(calls[-1][1]['json'], ingest)
            with self.assertRaises(EvidenceUnavailable):
                check_ingest('http://memory:8000', path, 'a', 'studio', ingest | {'scope': body['scope']}, post=post)
            reply.value = {'eligible': False}
            self.assertIsNone(check_evidence('http://memory:8000', path, 'b', 'studio', body, post=post))
            self.assertEqual(calls[-1][1]['headers']['Authorization'], 'Bearer token-b')
            for bad in ({'eligible': True, 'dependency_id': 'dep1', 'source_epoch': True},
                        {'eligible': True, 'dependency_id': 'bad space', 'source_epoch': 1},
                        {'eligible': True, 'dependency_id': 'dep1', 'source_epoch': -1},
                        {'eligible': False, 'dependency_id': 'leak'}, {'eligible': 0}, None, []):
                reply.value = bad
                with self.assertRaises(EvidenceUnavailable):
                    check_evidence('http://memory:8000', path, 'a', 'studio', body, post=post)
            reply.status_code = 302
            with self.assertRaises(EvidenceUnavailable):
                check_evidence('http://memory:8000', path, 'a', 'studio', body, post=post)
            reply.status_code = 200
            before = len(calls)
            with self.assertRaises(EvidenceUnavailable):
                check_evidence('http://memory:8000', path, 'missing', 'studio', body, post=post)
            with self.assertRaises(EvidenceUnavailable):
                check_evidence('http://memory:8000', path, 'a', 'other', body, post=post)
            self.assertEqual(len(calls), before)
            def timeout(*args, **kwargs):
                raise requests.ReadTimeout('sensitive upstream message')
            with self.assertRaises(EvidenceUnavailable) as error:
                check_evidence('http://memory:8000', path, 'a', 'studio', body, post=timeout)
            self.assertNotIn('sensitive', str(error.exception))

    def test_confirmation_transport_fails_closed_and_preserves_conflict(self):
        from services.user_profile.access import IdempotencyConflict
        from services.user_profile.memory_evidence_client import confirm_candidate
        class Reply:
            status_code = 200
            value = {'confirmed': True}
            def json(self):
                return self.value
        reply = Reply()
        calls = []
        def post(url, **kwargs):
            calls.append((url, kwargs))
            return reply
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            path.write_text(json.dumps({'a': {'studio': 'token-a'}}))
            body = {'user': 'u', 'intent_id': 'intent'}
            self.assertTrue(confirm_candidate('http://memory/', path, 'a', 'studio', body, post=post))
            self.assertEqual(calls[-1][0], 'http://memory/v1/internal/evidence/confirm')
            self.assertEqual(calls[-1][1]['headers']['X-Expected-Tenant'], 'studio')
            self.assertFalse(calls[-1][1]['allow_redirects'])
            reply.value = {'confirmed': False}
            self.assertFalse(confirm_candidate('http://memory', path, 'a', 'studio', body, post=post))
            for invalid in ({'confirmed': 1}, {'confirmed': True, 'extra': 'data'}, None, []):
                reply.value = invalid
                with self.assertRaises(EvidenceUnavailable):
                    confirm_candidate('http://memory', path, 'a', 'studio', body, post=post)
            reply.status_code = 409
            with self.assertRaises(IdempotencyConflict):
                confirm_candidate('http://memory', path, 'a', 'studio', body, post=post)
            reply.status_code = 302
            with self.assertRaises(EvidenceUnavailable):
                confirm_candidate('http://memory', path, 'a', 'studio', body, post=post)
