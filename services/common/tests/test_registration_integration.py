"""Run only against a disposable database, after applying registry.sql."""
import copy
import hashlib
import os
import unittest

from services.common.identity import PostgresCredentialRegistry
from services.common.register import register, revoke, validate

DSN = os.environ.get("TEST_DATABASE_URL")


def manifest(token, app="a", revision=1):
    return {
        "app_id": app,
        "config_revision": revision,
        "config": {"memory_mode": "standard", "max_jobs": 3 if app == "a" else 1},
        "tenants": ["studio"],
        "credential": {
            "sha256": hashlib.sha256(token.encode()).hexdigest(),
            "principal": "backend",
            "permissions": ["session.open"],
            "tenants": ["studio"],
        },
    }


class ValidationTest(unittest.TestCase):
    def test_unregistered_tenant_and_duplicate_permission_rejected(self):
        m = manifest("one")
        m["credential"]["tenants"] = ["unknown"]
        with self.assertRaises(ValueError):
            validate(m)
        m = manifest("one")
        m["credential"]["permissions"] = ["session.open", "session.open"]
        with self.assertRaises(ValueError):
            validate(m)


@unittest.skipUnless(DSN, "TEST_DATABASE_URL must point to a disposable database")
class RegistrationIntegrationTest(unittest.TestCase):
    def test_isolation_rotation_conflicts_and_revocation(self):
        import psycopg
        connect = lambda: psycopg.connect(DSN)
        first, second, rotated = manifest("first"), manifest("second", "b"), manifest("rotated")
        with connect() as db:
            register(db, first)
            register(db, first)
            register(db, second)
            register(db, rotated)
        registry = PostgresCredentialRegistry(connect)
        from fastapi import Depends, FastAPI
        from fastapi.testclient import TestClient
        from services.common.http_auth import install_error_handler, require_permission, require_tenant
        app = FastAPI()
        app.state.credential_registry = registry
        install_error_handler(app)

        @app.get("/check/{tenant}")
        def check(tenant: str, identity=Depends(require_permission("session.open"))):
            require_tenant(identity, tenant)
            return {"app_id": identity.app_id, "revision": identity.config_revision}

        client = TestClient(app)
        self.assertEqual(client.get("/check/studio", headers={"Authorization": "Bearer first"}).json()["app_id"], "a")
        self.assertEqual(client.get("/check/studio", headers={"Authorization": "Bearer second"}).json()["app_id"], "b")
        self.assertEqual(client.get("/check/other", headers={"Authorization": "Bearer first"}).status_code, 403)
        self.assertEqual(registry.authenticate("Bearer first"), registry.authenticate("Bearer rotated"))
        self.assertEqual(registry.authenticate("Bearer second").app_id, "b")
        self.assertEqual(registry.authenticate("Bearer first").config["max_jobs"], 3)
        self.assertEqual(registry.authenticate("Bearer second").config["max_jobs"], 1)
        for conflicting in [manifest("first", "b"), manifest("first", "a", 2)]:
            if conflicting["app_id"] == "a":
                conflicting["config"]["memory_mode"] = "off"
                conflicting["credential"]["permissions"].append("event.write")
            with self.assertRaises(ValueError), connect() as db:
                register(db, conflicting)
        with connect() as db:
            self.assertEqual(db.execute("SELECT config_revision,config->>'memory_mode' FROM applications WHERE app_id='a'").fetchone(), (1, "standard"))
            changed = copy.deepcopy(first)
            changed["config"]["memory_mode"] = "off"
            with self.assertRaises(ValueError):
                register(db, changed)
            revoke(db, first["credential"]["sha256"])
        self.assertIsNone(registry.authenticate("Bearer first"))
        self.assertEqual(client.get("/check/studio", headers={"Authorization": "Bearer first"}).status_code, 401)
        updated = manifest("rotated", revision=2)
        updated["config"]["memory_mode"] = "off"
        with connect() as db:
            register(db, updated)
        self.assertEqual(client.get("/check/studio", headers={"Authorization": "Bearer rotated"}).json()["revision"], 2)
        self.assertEqual(registry.authenticate("Bearer rotated").config_revision, 2)
        self.assertEqual(registry.authenticate("Bearer rotated").config["memory_mode"], "off")
        with self.assertRaises(ValueError), connect() as db:
            register(db, first)


if __name__ == "__main__":
    unittest.main()
