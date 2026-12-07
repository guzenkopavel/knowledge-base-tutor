import unittest

from fastapi import Depends, FastAPI, HTTPException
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

    def test_turn_inputs_uses_its_declared_error_shape(self):
        app = FastAPI()
        install_error_handler(app)

        @app.post('/v1/sessions/{session_id}/turn-inputs')
        def turn_inputs(session_id: str, value: int):
            if value == 2:
                raise HTTPException(status_code=403, detail={
                    'code': 'memory_disabled', 'message': 'Disabled', 'request_id': 'internal-id'})
            raise HTTPException(status_code=409, detail={
                'code': 'stale_context', 'message': 'Stale', 'request_id': 'internal-id'})

        @app.post('/v1/internal/evidence/check')
        def check():
            raise HTTPException(status_code=422, detail={
                'code': 'invalid_request', 'message': 'Invalid time', 'request_id': 'internal-id'})

        client = TestClient(app)
        response = client.post('/v1/sessions/s/turn-inputs?value=1')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json(), {'code': 'stale_context', 'message': 'Stale'})
        response = client.post('/v1/sessions/s/turn-inputs?value=2')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {'code': 'forbidden', 'message': 'Disabled'})
        self.assertEqual(client.post('/v1/sessions/s/turn-inputs?value=bad').json(),
                         {'code': 'invalid_request', 'message': 'Invalid request'})
        response = client.post('/v1/internal/evidence/check')
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {'code': 'invalid_value', 'message': 'Invalid time'})


if __name__ == "__main__":
    unittest.main()
