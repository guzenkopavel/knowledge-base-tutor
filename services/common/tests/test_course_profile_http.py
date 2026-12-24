"""Only the pilot loopback may reuse the HTTP transport. No session cookies."""
import os
import threading
import unittest
from unittest.mock import patch

from services.memory import profile_projection_client as client


class CourseProfileHttp(unittest.TestCase):
    def test_per_thread_reuse_without_cookies_even_on_error(self):
        with (patch.dict(os.environ, COURSE_PROFILE_KEEPALIVE='1'),
              patch.object(client, '_local', threading.local()),
              patch.object(client.requests, 'Session') as make,
              patch.object(client.requests, 'post') as standard):
            session = make.return_value
            client._post('https://example.org/v1')
            standard.assert_called_once()
            make.assert_not_called()
            client._post('http://127.0.0.1:18643/v1', headers={'X-Expected-App': 'a'})
            session.post.side_effect = client.requests.Timeout()
            with self.assertRaises(client.requests.Timeout):
                client._post('http://127.0.0.1:18643/v1', headers={'X-Expected-App': 'b'})
            make.assert_called_once()
            self.assertFalse(session.trust_env)
            self.assertEqual(session.cookies.clear.call_count, 2)
            self.assertEqual(session.post.call_args.kwargs['headers'], {'X-Expected-App': 'b'})

    def test_default_transport(self):
        with (patch.dict(os.environ, COURSE_PROFILE_KEEPALIVE='0'),
              patch.object(client.requests, 'post') as standard):
            client._post('http://127.0.0.1:18643/v1')
            standard.assert_called_once()
