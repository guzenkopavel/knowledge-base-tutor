import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from services.user_profile.notice_worker import read_routes, send_notice


class ProfileNoticeWorkerTest(unittest.TestCase):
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
