import unittest

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from services.common.http_auth import install_error_handler, require_permission, require_tenant
from services.common.identity import Identity


class Registry:
    def __init__(self):
        self.revoked = False
        self.unavailable = False

    def authenticate(self, authorization):
        if self.unavailable:
            raise RuntimeError("sensitive internal diagnostic")
        if self.revoked or authorization != "Bearer valid":
            return None
        return Identity("app-a", "client", frozenset({"studio"}), frozenset({"session.open"}))


class AuthenticationHTTPTest(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        app = FastAPI()
        app.state.credential_registry = self.registry
        install_error_handler(app)

        @app.get("/scope/{tenant}")
        def scoped(tenant: str, identity=Depends(require_permission("session.open"))):
            require_tenant(identity, tenant)
            return {"app": identity.app_id}

        @app.get("/different-permission")
        def other(identity=Depends(require_permission("event.write"))):
            return {}

        self.client = TestClient(app)

    def test_auth_permission_tenant_revocation_and_failure(self):
        request = lambda path: self.client.get(path, headers={"Authorization": "Bearer valid"})
        self.assertEqual(self.client.get("/scope/studio").status_code, 401)
        self.assertEqual(request("/scope/studio").json(), {"app": "app-a"})
        self.assertEqual(request("/scope/other").status_code, 403)
        self.assertEqual(request("/different-permission").status_code, 403)
        self.registry.revoked = True
        self.assertEqual(request("/scope/studio").status_code, 401)
        self.registry.unavailable = True
        response = request("/scope/studio")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "unavailable")
        self.assertNotIn("diagnostic", response.text)
        self.assertIn("request_id", response.json())


if __name__ == "__main__":
    unittest.main()
