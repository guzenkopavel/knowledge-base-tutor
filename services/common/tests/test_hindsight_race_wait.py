import subprocess
import re
import tempfile
import unittest
from pathlib import Path

from services.common.tests.hindsight_real_race import wait_worker


class RaceWaitTest(unittest.TestCase):
    def test_embedded_profile_scripts_remain_valid_python(self):
        source = Path(__file__).with_name('hindsight_real_race.py').read_text(encoding='utf-8')
        for name in ('extract_probe', 'normalized_probe'):
            match = re.search(r"\b" + name + r" = '''(.*?)'''", source, re.DOTALL)
            self.assertIsNotNone(match, name)
            compile(match.group(1).replace('WINDOW', "'window-test'"), name, 'exec')

    def test_completed_worker_returns_its_result(self):
        class Worker:
            def communicate(self, timeout):
                return 'finished', ''

        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(wait_worker(Worker(), 1, Path(directory)), ('finished', ''))

    def test_exhausted_model_budget_stops_waiting(self):
        class Worker:
            def communicate(self, timeout):
                raise AssertionError('must not wait after exhaustion')

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'limit-exhausted').touch()
            with self.assertRaisesRegex(RuntimeError, 'call limit exhausted'):
                wait_worker(Worker(), 60, path)

    def test_timeout_is_bounded(self):
        class Worker:
            args = ['worker']

            def communicate(self, timeout):
                raise subprocess.TimeoutExpired(self.args, timeout)

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(subprocess.TimeoutExpired):
                wait_worker(Worker(), 0, Path(directory))

    def test_payment_failure_stops_waiting(self):
        class Worker:
            def communicate(self, timeout):
                raise AssertionError('must not wait after provider payment failure')

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'provider-payment-required').touch()
            with self.assertRaisesRegex(RuntimeError, 'HTTP 402'):
                wait_worker(Worker(), 60, path)
