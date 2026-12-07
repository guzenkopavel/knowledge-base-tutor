import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from services.memory.profile_dictionary_client import DictionaryUnavailable, fetch


class DictionaryClientTest(unittest.TestCase):
    def test_scoped_fetch_and_untrusted_responses(self):
        class Response:
            status_code = 200
            def __init__(self, value): self.value = value
            def json(self): return self.value
        field = {'field': 'music.instrument', 'value_type': 'string', 'allowed_values': [],
                 'purpose': 'fact', 'action_axis': None, 'accept_hypothesis': True}
        payload = {'app_id': 'a', 'tenant_id': 't', 'dictionary_revision': 2, 'fields': [field]}
        with tempfile.TemporaryDirectory() as tmp:
            routes = Path(tmp) / 'routes.json'
            routes.write_text(json.dumps({'a': {'t': 'secret'}}))
            with patch.dict(os.environ, {'MEMORY_PROFILE_ROUTES_FILE': str(routes), 'USER_PROFILE_API_URL': 'http://owner'}):
                calls = []
                def get(url, **kwargs):
                    calls.append((url, kwargs))
                    return Response(payload)
                self.assertEqual(fetch('a', 't', get=get), (2, [field]))
                self.assertEqual(calls[0][0], 'http://owner/v1/internal/dictionary')
                self.assertEqual(calls[0][1]['headers']['X-Expected-App'], 'a')
                self.assertEqual(calls[0][1]['headers']['X-Expected-Tenant'], 't')
                self.assertFalse(calls[0][1]['allow_redirects'])
                invalid = [payload | {'app_id': 'other'}, payload | {'tenant_id': 'other'},
                           payload | {'dictionary_revision': True}, payload | {'fields': [field, field]},
                           payload | {'fields': [field | {'accept_hypothesis': 1}]},
                           payload | {'fields': [field | {'allowed_values': [False]}]}]
                for value in invalid:
                    with self.subTest(value=value), self.assertRaises(DictionaryUnavailable):
                        fetch('a', 't', get=lambda *args, **kwargs: Response(value))
                with self.assertRaises(DictionaryUnavailable):
                    fetch('a', 'missing', get=get)


if __name__ == '__main__':
    unittest.main()
