"""A persisted cursor cannot introduce fields outside its authorized snapshot."""
import unittest

from services.memory.events import StaleContext
from services.memory.profile_changes import _semantic_cursor_ids


class ProfileChangeSemanticCursorTest(unittest.TestCase):
    def test_valid_legacy_and_corrupt_matches(self):
        features = [{'view_id': 'one'}, {'view_id': 'two'}]
        self.assertEqual(_semantic_cursor_ids(None, features), [])
        self.assertEqual(_semantic_cursor_ids(['two', 'one'], features), ['two', 'one'])
        for invalid in (['other'], ['one', 'one'], ['one', None], 'one', {'one': True}):
            with self.subTest(invalid=invalid), self.assertRaises(StaleContext):
                _semantic_cursor_ids(invalid, features)
