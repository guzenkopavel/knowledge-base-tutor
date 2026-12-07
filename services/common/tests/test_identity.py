import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from services.common.identity import CredentialRegistry


class CredentialRegistryTest(unittest.TestCase):
    def test_application_scope_and_rotation(self):
        def entry(token, app):
            return {
                "sha256": hashlib.sha256(token.encode()).hexdigest(),
                "app_id": app,
                "principal": "backend",
                "tenants": ["studio"],
                "permissions": ["session.open"],
            }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            path.write_text(json.dumps({"credentials": [
                entry("first-key", "first"),
                entry("rotated-key", "first"),
                entry("second-key", "second"),
            ]}))
            registry = CredentialRegistry(path)
            first = registry.authenticate("Bearer first-key")
            rotated = registry.authenticate("Bearer rotated-key")
            second = registry.authenticate("Bearer second-key")
            self.assertEqual(first, rotated)
            self.assertNotEqual(first.app_id, second.app_id)
            self.assertTrue(registry.permits(first, "studio", "session.open"))
            self.assertFalse(registry.permits(first, "other", "session.open"))
            self.assertFalse(registry.permits(first, "studio", "profile.write"))
            self.assertIsNone(registry.authenticate("Bearer missing"))

    def test_duplicate_credentials_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            entry = {"sha256": "a" * 64, "app_id": "a", "principal": "p",
                     "tenants": ["t"], "permissions": []}
            path.write_text(json.dumps({"credentials": [entry, entry]}))
            with self.assertRaises(ValueError):
                CredentialRegistry(path)


if __name__ == "__main__":
    unittest.main()
