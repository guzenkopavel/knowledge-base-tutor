import unittest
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
