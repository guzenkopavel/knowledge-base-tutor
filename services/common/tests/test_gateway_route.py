import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from services.memory.gateway_transit import GatewayUnavailable, invoke, open_stream, route


class GatewayRouteTest(unittest.TestCase):
    def test_malformed_route_is_unavailable_without_affecting_other_app(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            with patch.dict(os.environ, {'MEMORY_GATEWAY_ROUTES_FILE': str(path)}):
                for value in (None, 2, True, [], {}, 'http://[broken', 'http://user:password@example.com'):
                    entry = {'url': value, 'token': 'test', 'model': 'model'}
                    valid = {'url': 'https://example.com/chat', 'token': 'other', 'model': 'model'}
                    path.write_text(json.dumps({'a': {'studio': {'chat': entry}},
                                                'b': {'studio': {'chat': valid}}}))
                    with self.subTest(value=value), self.assertRaises(GatewayUnavailable):
                        route('a', 'studio', 'chat')
                    self.assertEqual(route('b', 'studio', 'chat'),
                                     ('https://example.com/chat', 'other', 'model', False, None, False))

    def test_output_limit_is_scoped_and_strict(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            with patch.dict(os.environ, {'MEMORY_GATEWAY_ROUTES_FILE': str(path)}):
                for value in (0, -1, 32769, True, '128'):
                    path.write_text(json.dumps({'a': {'studio': {'chat': {
                        'url': 'https://example.com/chat', 'token': 'test', 'model': 'model',
                        'max_output_tokens': value}}}}))
                    with self.subTest(value=value), self.assertRaises(GatewayUnavailable):
                        route('a', 'studio', 'chat')
                path.write_text(json.dumps({'a': {'studio': {'chat': {
                    'url': 'https://example.com/chat', 'token': 'test', 'model': 'model',
                    'max_output_tokens': 256}}}}))
                self.assertEqual(route('a', 'studio', 'chat')[-2], 256)

    def test_reasoning_setting_is_strict_and_scoped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'routes.json'
            with patch.dict(os.environ, {'MEMORY_GATEWAY_ROUTES_FILE': str(path)}):
                for value in (None, 0, 'false', {}, []):
                    path.write_text(json.dumps({'a': {'studio': {'chat': {
                        'url':'https://example.com/chat','token':'test','model':'model',
                        'disable_reasoning':value}}}}))
                    with self.subTest(value=value), self.assertRaises(GatewayUnavailable):
                        route('a','studio','chat')
                path.write_text(json.dumps({'a': {'studio': {'chat': {
                    'url':'https://example.com/chat','token':'test','model':'model',
                    'disable_reasoning':True}}}}))
                self.assertTrue(route('a','studio','chat')[-1])

    def test_reasoning_is_requested_only_when_explicit_for_http_and_sse(self):
        class Body:
            def upstream_body(self):
                return {'messages':[{'role':'user','content':'hello'}]}
        class Response:
            status_code=200
            headers={'Content-Type':'text/event-stream'}
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def iter_content(self,_size):
                yield json.dumps({'id':'r','object':'chat.completion','created':1,'model':'m',
                    'choices':[{'index':0,'message':{'role':'assistant','content':'ok'},'finish_reason':'stop'}]}).encode()
        with patch('services.memory.gateway_transit.requests.post',return_value=Response()) as post:
            invoke('https://example.com','token','m',Body(),disable_reasoning=True)
            self.assertEqual(post.call_args.kwargs['json']['reasoning'],{'enabled':False})
            open_stream('https://example.com','token','m',Body(),disable_reasoning=True)
            self.assertEqual(post.call_args.kwargs['json']['reasoning'],{'enabled':False})
            invoke('https://example.com','token','m',Body())
            self.assertNotIn('reasoning',post.call_args.kwargs['json'])
