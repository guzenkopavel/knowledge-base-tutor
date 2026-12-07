import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import threading
import types
import unittest
from http.server import ThreadingHTTPServer
from unittest.mock import patch
from urllib.request import Request, urlopen


class PilotGatewayBudgetTest(unittest.TestCase):
    def test_per_server_output_budget_is_forwarded(self):
        path = Path(__file__).resolve().parents[3] / 'KnowledgeBase/discovery/experiments/memory-services/pilot_gateway.py'
        spec = importlib.util.spec_from_file_location('pilot_budget_test', path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'fastembed': types.SimpleNamespace(TextEmbedding=object)}):
            spec.loader.exec_module(module)
        sent = []
        def upstream(request, timeout):
            sent.append(json.loads(request.data))
            return io.BytesIO(b'{"choices": [], "usage": {}}')
        with patch.object(module, 'urlopen', upstream), patch.dict(os.environ, {'OPENROUTER_API_KEY': 'test'}):
            for budget in (1024, 4096):
                with ThreadingHTTPServer(('127.0.0.1', 0), module.Relay) as server:
                    server.authorization = 'Bearer local'
                    server.remaining = 1
                    server.max_output_tokens = budget
                    server.lock = threading.Lock()
                    thread = threading.Thread(target=server.serve_forever)
                    thread.start()
                    try:
                        request = Request(f'http://127.0.0.1:{server.server_port}/chat/completions',
                            data=json.dumps({'model': module.MODEL, 'messages': [], 'max_tokens': 9}).encode(),
                            headers={'Authorization': 'Bearer local', 'Content-Type': 'application/json'})
                        with urlopen(request, timeout=5) as response:
                            self.assertEqual(response.status, 200)
                    finally:
                        server.shutdown()
                        thread.join(timeout=5)
        self.assertEqual([item['max_tokens'] for item in sent], [1024, 4096])
