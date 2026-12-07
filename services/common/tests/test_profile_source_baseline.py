import unittest
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from services.memory.profile_mutation_client import MutationUnavailable
from services.memory.profile_source_baseline import before_event


class ProfileSourceBaselineTest(unittest.TestCase):
    def test_optional_owner_failure_does_not_block_the_event(self):
        identity = SimpleNamespace(app_id='a', config_revision=3,
            config={'profile_integration': True, 'profile_extraction': {'enabled': True}})
        connection = MagicMock()
        connection.execute.return_value.fetchone.return_value = None
        event = {'meta': {'role': 'user'}, 'data': {'kind': 'message', 'stage': 'final_input'}}
        with patch('services.memory.profile_source_baseline.lock_current_identity'), \
             patch('services.memory.profile_source_baseline.lock_authorized_session', return_value=('t','u')), \
             patch('services.memory.profile_source_baseline.version', side_effect=MutationUnavailable()) as owner:
            self.assertIsNone(before_event(connection, identity, 'session', event))
            owner.assert_called_once_with('a','t','u',timeout=(0.5,1.0))
        with patch('services.memory.profile_source_baseline.lock_current_identity'), \
             patch('services.memory.profile_source_baseline.lock_authorized_session', return_value=('t','u')), \
             patch('services.memory.profile_source_baseline.version', return_value=4):
            self.assertEqual(before_event(connection, identity, 'session', event), ('a','t','u',3,4))
        connection.execute.return_value.fetchone.return_value = (4,)
        with patch('services.memory.profile_source_baseline.lock_current_identity'), \
             patch('services.memory.profile_source_baseline.lock_authorized_session', return_value=('t','u')), \
             patch('services.memory.profile_source_baseline.version', side_effect=MutationUnavailable()):
            self.assertEqual(before_event(connection, identity, 'session', event), ('a','t','u',3,4))

    def test_slow_successful_owner_response_is_not_a_causal_baseline(self):
        completed = threading.Event()

        class SlowOwner(BaseHTTPRequestHandler):
            def do_GET(self):
                time.sleep(1.3)
                body = json.dumps({'app_id': 'a', 'tenant_id': 't', 'user_id': 'u',
                                   'profile_version': 4}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                try:
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    completed.set()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), SlowOwner)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        identity = SimpleNamespace(app_id='a', config_revision=3,
            config={'profile_integration': True, 'profile_extraction': {'enabled': True}})
        connection = MagicMock()
        connection.execute.return_value.fetchone.return_value = None
        event = {'meta': {'role': 'user'}, 'data': {'kind': 'message', 'stage': 'final_input'}}
        with patch('services.memory.profile_source_baseline.lock_current_identity'), \
             patch('services.memory.profile_source_baseline.lock_authorized_session', return_value=('t', 'u')), \
             patch('services.memory.profile_mutation_client.read_routes', return_value={('a', 't'): 'token'}), \
             patch.dict('os.environ', {'MEMORY_PROFILE_ROUTES_FILE': 'unused',
                 'USER_PROFILE_API_URL': f'http://127.0.0.1:{server.server_port}'}):
            self.assertIsNone(before_event(connection, identity, 'session', event))
            self.assertTrue(completed.wait(3), 'owner never attempted its successful response')
