import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from services.user_profile.notice_worker import read_routes, send_notice


class ProfileNoticeWorkerTest(unittest.TestCase):
    def test_notice_redirect_never_sends_payload_to_second_server(self):
        from services.memory.profile_notice_worker import send_notice as send_source_notice

        received = []
        class Destination(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append(self.rfile.read(int(self.headers.get('Content-Length', '0'))))
                self.send_response(200)
                self.end_headers()
            def log_message(self, *_args):
                pass

        destination = ThreadingHTTPServer(('127.0.0.1', 0), Destination)
        class Redirect(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                self.send_response(307)
                self.send_header('Location', 'http://127.0.0.1:%s/capture' % destination.server_port)
                self.end_headers()
            def log_message(self, *_args):
                pass

        redirect = ThreadingHTTPServer(('127.0.0.1', 0), Redirect)
        threads = [Thread(target=server.serve_forever, daemon=True) for server in (destination, redirect)]
        for thread in threads:
            thread.start()
        try:
            root = 'http://127.0.0.1:%s' % redirect.server_port
            with self.assertRaises(ValueError):
                send_notice(root, 'secret', {'event_id': 'e1', 'user': 'private',
                            'profile_version': 1}, 'e1', 'app', 'tenant')
            with self.assertRaises(ValueError):
                send_source_notice(root, 'secret', {'event_id': 'e2', 'user': 'private',
                                   'source_id': 'private-source', 'source_revision': 1,
                                   'source_epoch': 1, 'action': 'forgotten'}, 'e2', 'app', 'tenant')
            self.assertEqual(received, [])
        finally:
            for server in (redirect, destination):
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join()

    def test_routes_are_scoped_and_reloaded(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'routes.json'
            path.write_text(json.dumps({'a':{'studio':'token-a'},'b':{'studio':'token-b'}}))
            self.assertEqual(read_routes(path),{('a','studio'):'token-a',('b','studio'):'token-b'})
            path.write_text(json.dumps({'a':{'studio':'new-token'}}))
            self.assertEqual(read_routes(path),{('a','studio'):'new-token'})
            path.write_text(json.dumps({'a':{'studio':'bad\nheader'},'b':{'studio':'token-b'}}))
            self.assertEqual(read_routes(path),{('b','studio'):'token-b'})

    def test_acknowledgement_and_route_headers_are_checked(self):
        class Reply:
            status_code=200
            value={'event_id':'e1','state':'applied','stamp_version':1}
            def raise_for_status(self):
                pass
            def json(self):
                return self.value
        body={'event_id':'e1','user':'u','profile_version':2}
        reply=Reply()
        with patch('requests.post',return_value=reply) as request:
            send_notice('http://memory:8000','secret',body,'e1','app-a','tenant-a')
            self.assertEqual(request.call_args.kwargs['headers']['X-Expected-App'],'app-a')
            self.assertEqual(request.call_args.kwargs['headers']['X-Expected-Tenant'],'tenant-a')
            self.assertFalse(request.call_args.kwargs['allow_redirects'])
            for bad in ({'event_id':'e2','state':'applied','stamp_version':1},
                        {'event_id':'e1','state':'applied','stamp_version':True},
                        {'event_id':'e1','state':'unknown','stamp_version':1}):
                reply.value=bad
                with self.assertRaises(ValueError):
                    send_notice('http://memory:8000','secret',body,'e1','app-a','tenant-a')
            reply.status_code=302
            with self.assertRaises(ValueError):
                send_notice('http://memory:8000','secret',body,'e1','app-a','tenant-a')

    def test_memory_source_notice_rejects_redirects_and_invalid_acknowledgements(self):
        from services.memory.profile_notice_worker import send_notice as send_source_notice

        class Reply:
            status_code = 200
            value = {'event_id': 'e1', 'state': 'applied', 'profile_version': 1}
            def raise_for_status(self):
                pass
            def json(self):
                return self.value

        body = {'event_id': 'e1', 'user': 'u', 'source_id': 's',
                'source_revision': 1, 'source_epoch': 1, 'action': 'forgotten'}
        reply = Reply()
        with patch('requests.post', return_value=reply) as request:
            send_source_notice('http://profile:8000', 'secret', body, 'e1', 'app-a', 'tenant-a')
            self.assertFalse(request.call_args.kwargs['allow_redirects'])
            self.assertEqual(request.call_args.kwargs['headers']['X-Expected-App'], 'app-a')
            self.assertEqual(request.call_args.kwargs['headers']['X-Expected-Tenant'], 'tenant-a')
            for bad in ({'event_id': 'e2', 'state': 'applied', 'profile_version': 1},
                        {'event_id': 'e1', 'state': 'applied', 'profile_version': True},
                        {'event_id': 'e1', 'state': 'unknown', 'profile_version': 1}):
                reply.value = bad
                with self.assertRaises(ValueError):
                    send_source_notice('http://profile:8000', 'secret', body, 'e1', 'app-a', 'tenant-a')
            reply.status_code = 307
            with self.assertRaises(ValueError):
                send_source_notice('http://profile:8000', 'secret', body, 'e1', 'app-a', 'tenant-a')
