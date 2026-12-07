"""Recovery must not select an arbitrary operation after losing a receipt."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from services.memory.engine_window_worker import run_window_once


class UnknownReceiptTest(unittest.TestCase):
    def test_ambiguous_operations_retire_the_snapshot(self):
        connection = SimpleNamespace(autocommit=True)
        for action, method in (('summary_submitting', 'summary_operations'),
                               ('consolidation_submitting', 'consolidation_operations')):
            for operations in ([], [('first', 'completed'), ('second', 'processing')]):
                with self.subTest(action=action, operations=operations):
                    engine = Mock()
                    getattr(engine, method).return_value = operations
                    with patch('services.memory.engine_window_worker._claim',
                               return_value=('window', 'lease', action, 'bank', None, None)), \
                         patch('services.memory.engine_window_worker._retire_unknown') as retire, \
                         patch('services.memory.engine_window_worker._summary_receipt') as summary, \
                         patch('services.memory.engine_window_worker._consolidation_receipt') as consolidation:
                        self.assertTrue(run_window_once(connection, engine))
                        retire.assert_called_once_with(connection, engine, 'window', 'lease', 'bank', action)
                        summary.assert_not_called()
                        consolidation.assert_not_called()

    def test_unique_operation_restores_its_receipt(self):
        connection = SimpleNamespace(autocommit=True)
        for action, method, receipt in (
                ('summary_submitting', 'summary_operations', '_summary_receipt'),
                ('consolidation_submitting', 'consolidation_operations', '_consolidation_receipt')):
            with self.subTest(action=action):
                engine = Mock()
                getattr(engine, method).return_value = [('op', 'processing')]
                with patch('services.memory.engine_window_worker._claim',
                           return_value=('window', 'lease', action, 'bank', None, None)), \
                     patch('services.memory.engine_window_worker.' + receipt) as restore:
                    self.assertTrue(run_window_once(connection, engine))
                    restore.assert_called_once_with(connection, 'window', 'lease', 'op')
