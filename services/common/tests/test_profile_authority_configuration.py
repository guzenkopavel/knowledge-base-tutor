import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from services.user_profile.authority_config import authority_enforced


class ProfileAuthorityConfigurationTest(unittest.TestCase):
    def test_only_explicit_boolean_values_are_accepted(self):
        for value, expected in ((None, False), ('0', False), ('1', True)):
            with self.subTest(value=value), patch.dict(os.environ, {}, clear=True):
                if value is not None:
                    os.environ['PROFILE_AUTHORITY_ENFORCED'] = value
                self.assertIs(authority_enforced(), expected)
        for value in ('', 'true', 'false', ' 1', '2'):
            with self.subTest(value=value), patch.dict(os.environ, {'PROFILE_AUTHORITY_ENFORCED': value}):
                with self.assertRaises(ValueError):
                    authority_enforced()

    def test_invalid_configuration_stops_all_profile_entrypoints(self):
        environment = os.environ.copy()
        environment.update({'COMPANION_SERVICE':'user-profile', 'PROFILE_AUTHORITY_ENFORCED':'true',
                            'MEMORY_API_URL':'http://127.0.0.1:1', 'PROFILE_MEMORY_ROUTES_FILE':'/dev/null'})
        commands = [
            [sys.executable, '-c', 'from services.common.python_app import create_app; create_app()'],
            [sys.executable, '-m', 'services.user_profile.housekeeping'],
            [sys.executable, '-m', 'services.user_profile.confirmation_recovery'],
            [sys.executable, '-m', 'services.user_profile.notice_worker'],
            [sys.executable, '-m', 'services.common.register', 'revoke', '/dev/null'],
            [sys.executable, '-c', 'from services.user_profile.operator_authority import operator_connection; '
                                  'ctx=operator_connection("app"); ctx.__enter__()'],
        ]
        for command in commands:
            with self.subTest(command=command):
                result = subprocess.run(command, env=environment, capture_output=True, text=True, timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('PROFILE_AUTHORITY_ENFORCED must be 0 or 1', result.stderr)


if __name__ == '__main__':
    unittest.main()
