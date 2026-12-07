"""Malformed operation responses must not cause a retain resubmission."""
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from services.memory.engine_worker import run_once
from services.memory.hindsight import Hindsight


class MalformedOperationTest(unittest.TestCase):
    def test_empty_response_keeps_pending_operation_without_resubmission(self):
        connection = Mock()
        connection.autocommit = True
        connection.transaction.return_value = nullcontext()
        engine = Hindsight('http://hindsight:8888')
        for action in ('submitting', 'polling'):
            with self.subTest(action=action):
                connection.reset_mock()
                claim = ('job', 'lease', action, 'bank', 'document', 1, None, 'operation', (1, 1))
                with patch('services.memory.engine_worker.register_outbox'), \
                     patch('services.memory.engine_worker._claim', return_value=claim), \
                     patch.object(engine, '_request', return_value={}), \
                     patch.object(engine, 'submit') as submit:
                    self.assertTrue(run_once(connection, engine))
                submit.assert_not_called()
                self.assertEqual(connection.execute.call_args.args[1], (action, 'job', 'lease'))
