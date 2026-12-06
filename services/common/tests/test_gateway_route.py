import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from services.memory.gateway_transit import GatewayUnavailable, route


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
                                     ('https://example.com/chat', 'other', 'model', False))
