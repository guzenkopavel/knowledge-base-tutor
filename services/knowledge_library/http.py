"""Server-to-server Library v1. One database transaction per request."""

import os
import re
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import wire
from .auth import Failure, authenticate

MAX_BODY_BYTES = 13 * 1024 * 1024


def _header(request, name):
    values = request.headers.getlist(name)
    if len(values) > 1 or (values and not values[0]):
        wire.invalid()
    return values[0] if values else ""


async def _body(request, method):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY_BYTES:
            wire.invalid()
        data.extend(chunk)
    if method == "get":
        if data:
            wire.invalid()
        return None
    if (
        _header(request, "content-type").partition(";")[0].strip().lower()
        != "application/json"
    ):
        wire.invalid()
    try:
        return wire.decode(data)
    except (TypeError, ValueError, RecursionError):
        wire.invalid()


def _params(request):
    params = dict(request.path_params)
    for name, value in request.query_params.multi_items():
        if name != "after" or name in params or not re.fullmatch("[0-9]{1,16}", value):
            wire.invalid()
        params[name] = int(value)
    return params


def _execute(operation, authorization, tenant, subject, body, params, key):
    from .repository import dispatch

    wire.check_input(operation, body, tenant, subject, key, params)
    spec = wire.ROUTES[operation][2]
    dsn = os.environ["KNOWLEDGE_LIBRARY_DSN"]
    if os.getenv("LEARNING_LAB_POOL") == "1":
        from services.common.pilot_pool import connection

        context = connection(dsn, 30)
    else:
        context = psycopg.connect(dsn, connect_timeout=5)
    with context as db:
        actor = authenticate(db, authorization, tenant, subject, spec["x-permission"])
        requests = body["items"] if operation == "snapshot" else [body or {}]
        if "knowledge.evaluate" not in actor.permissions and any(
            r.get("purpose") == "evaluate" for r in requests
        ):
            raise Failure(403, "forbidden")
        result = dispatch(db, actor, operation, body or {}, params, key)
        if "cost" in result and "knowledge.budget" not in actor.permissions:
            wire.unavailable()
        # Reject invalid or mismatched output before committing the command.
        return JSONResponse(
            wire.check_output(operation, body, result),
            headers={"Cache-Control": "no-store"},
        )


def _route(operation, method):
    async def handle(request: Request):
        data = await _body(request, method)
        try:
            return await run_in_threadpool(
                _execute,
                operation,
                _header(request, "Authorization"),
                _header(request, "X-Tenant-Id"),
                _header(request, "X-Subject-Id"),
                data,
                _params(request),
                _header(request, "Idempotency-Key"),
            )
        except (psycopg.Error, OSError, KeyError, UnicodeError):
            wire.unavailable()

    return handle


@asynccontextmanager
async def lifespan(app):
    try:
        yield
    finally:
        if os.getenv("LEARNING_LAB_POOL") == "1" and os.getenv("KNOWLEDGE_LIBRARY_DSN"):
            from services.common.pilot_pool import close_pool

            await run_in_threadpool(close_pool, os.environ["KNOWLEDGE_LIBRARY_DSN"])


def create_app():
    app = FastAPI(docs_url=None, redoc_url=None, redirect_slashes=False, lifespan=lifespan)
    app.openapi = lambda: wire.API

    @app.exception_handler(Failure)
    async def failure(request, exc):
        status, code = exc.status, exc.code
        if code not in wire.ERRORS.get(status, set()):
            status, code = 503, "unavailable"
        headers = {"Cache-Control": "no-store"}
        if status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return JSONResponse({"code": code}, status_code=status, headers=headers)

    for operation, (method, path, _) in wire.ROUTES.items():
        app.add_api_route(
            path, _route(operation, method), name=operation, methods=[method]
        )
    return app
