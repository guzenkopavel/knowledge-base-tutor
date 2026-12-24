"""Common authentication for Python service facades.

Permission is necessary but never sufficient: resource handlers must additionally
resolve and authorize the tenant, user and target scope using server-side bindings.
"""
from uuid import uuid4
from contextlib import ExitStack

from fastapi import HTTPException, Request

from services.common.identity import Identity


def _error(status: int, code: str, message: str, *, headers=None):
    return HTTPException(status_code=status,
                         detail={"code": code, "message": message, "request_id": str(uuid4())},
                         headers=headers)


def require_permission(permission: str | None):
    def authenticate(request: Request) -> Identity:
        authorization = request.headers.get("authorization", "")
        if len(authorization) > 8192:
            raise _error(401, "unauthenticated", "Valid credentials required", headers={"WWW-Authenticate": "Bearer"})
        try:
            identity = request.app.state.credential_registry.authenticate(authorization)
        except Exception:
            # A failed mandatory authority lookup is closed, without exposing DB details.
            raise _error(503, "unavailable", "Credential registry unavailable") from None
        if identity is None:
            raise _error(401, "unauthenticated", "Valid credentials required", headers={"WWW-Authenticate": "Bearer"})
        if permission is not None and permission not in identity.permissions:
            raise _error(403, "forbidden", "Permission denied")
        factory = getattr(request.app.state, 'profile_connector', None)
        resources = ExitStack()
        try:
            if factory is not None:
                # Resolve once per authorized request; subsequent connections use
                # the same captured factory, even if routing changes meanwhile.
                connect = factory(identity.app_id)
                if not callable(connect):
                    raise ValueError('invalid profile connector')
                authority = getattr(request.app.state, 'profile_authority_lease', None)
                if authority is not None:
                    resources.enter_context(authority(identity.app_id, connect))
                # This connection is itself gated by the selected owner.
                gate = connect()
                resources.callback(gate.close)
                request.state.profile_connect = connect
                if permission == 'profile.project' and getattr(request.app.state, 'reuse_profile_view_gate', False):
                    # One owner-bound session for this request only. The auth
                    # dependency retains the advisory gate through teardown.
                    request.state.profile_view_gate = gate
                    resources.callback(delattr, request.state, 'profile_view_gate')
        except Exception:
            resources.close()
            raise _error(503, "unavailable", "Profile storage unavailable") from None
        try:
            yield identity
        finally:
            resources.close()
    return authenticate


def require_tenant(identity: Identity, tenant: str):
    if tenant not in identity.tenants:
        raise _error(403, "forbidden", "Tenant access denied")


def install_error_handler(app, *, include_request_id=True):
    """Render contract Error at top level rather than FastAPI's default detail."""
    from fastapi.responses import JSONResponse
    from fastapi.exceptions import RequestValidationError

    def memory_profile_error(request):
        route = request.scope.get('route')
        return include_request_id and getattr(route, 'path', None) in {
            '/v1/sessions/{session_id}/turn-inputs',
            '/v1/internal/evidence/check', '/v1/internal/evidence/check-ingest',
            '/v1/internal/evidence/check-origin', '/v1/internal/evidence/confirm',
            '/v1/internal/profile-changes',
        }

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request, exc):
        result = {"code": "invalid_request", "message": "Invalid request"}
        if include_request_id and not memory_profile_error(request):
            result['request_id'] = str(uuid4())
        return JSONResponse(status_code=400, content=result)

    @app.exception_handler(HTTPException)
    async def handle_http_error(request, exc):
        if memory_profile_error(request):
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            code = detail.get('code', 'invalid_request' if exc.status_code < 500 else 'unavailable')
            if exc.status_code == 403 and code == 'memory_disabled':
                code = 'forbidden'
            if exc.status_code == 422 and code == 'invalid_request':
                code = 'invalid_value'
            return JSONResponse(status_code=exc.status_code, content={
                'code': code, 'message': detail.get('message', 'Request could not be processed')}, headers=exc.headers)
        if not include_request_id:
            if isinstance(exc.detail, dict) and {'code', 'message'}.issubset(exc.detail):
                result = {'code': exc.detail['code'], 'message': exc.detail['message']}
            else:
                result = {'code': 'invalid_request' if exc.status_code < 500 else 'unavailable',
                          'message': 'Request could not be processed'}
            return JSONResponse(status_code=exc.status_code, content=result, headers=exc.headers)
        if not isinstance(exc.detail, dict) or not {"code", "message", "request_id"}.issubset(exc.detail):
            return JSONResponse(status_code=exc.status_code, content={
                "code": "invalid_request" if exc.status_code < 500 else "unavailable",
                "message": "Request could not be processed", "request_id": str(uuid4())}, headers=exc.headers)
        return JSONResponse(status_code=exc.status_code, content=exc.detail, headers=exc.headers)
