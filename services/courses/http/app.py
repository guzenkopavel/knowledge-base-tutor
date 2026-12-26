"""Same-origin product gateway. Never forward client identity headers."""

import json
import os
import re
from secrets import compare_digest
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import interaction, lesson, publication, transfer
from ..contracts import API, CONTRACTS, Failure, check
from ..interaction.voice import ingress, ingress_v2
from ..storage import Store, connect
from ..storage.commands import accept, receipt
from .auth import hashed, login, require, resolve
from .operation_wait import Listener

COOKIE = "courses_session"
PREFIX = "/v1/courses"


def session_info(token):
    return {"csrf": hashed("csrf:" + token), "sessionId": hashed("id:" + token)}


def handle(request, endpoint, body):
    name = endpoint["operationId"]
    params = request.path_params
    origin = os.environ["COURSES_ORIGIN"]
    token = request.cookies.get(COOKIE, "")
    write = request.method != "GET"
    if write and request.headers.get("origin") != origin:
        raise Failure(403, "action_denied")
    with connect() as db:
        if name == "login":
            check("Login", body)
            session = login(db, body["token"])
            resolve(db, session)
            db.execute("DELETE FROM sessions WHERE session_hash=%s", (hashed(token),))
            response = JSONResponse(session_info(session))
            response.set_cookie(
                COOKIE,
                session,
                httponly=True,
                samesite="strict",
                secure=origin.startswith("https:"),
                max_age=1800,
            )
            return response
        actor = resolve(db, token)
        if name == "session":
            return session_info(token)
        s = Store(db, actor)
        dispatcher = getattr(request.app.state, "assessment_dispatch", None)
        s.confirmed_dispatch = dispatcher if dispatcher and dispatcher.confirmed_enabled else None
        key = request.headers.get("idempotency-key", "")
        if write:
            if not compare_digest(
                request.headers.get("x-csrf-token", "").encode(),
                session_info(token)["csrf"].encode(),
            ):
                raise Failure(403, "action_denied")
            if not re.fullmatch("[A-Za-z0-9_-]{8,128}", key):
                raise Failure(422, "invalid_input", field="Idempotency-Key")
            if name == "logout":
                db.execute(
                    "DELETE FROM sessions WHERE session_hash=%s", (hashed(token),)
                )
                response = Response(status_code=204)
                response.delete_cookie(COOKIE)
                return response
            check(
                endpoint["requestBody"]["content"]["application/json"]["schema"][
                    "$ref"
                ].split("/")[-1],
                body,
            )
        if name == "lookup":
            return receipt(s, key=params["key"])
        if name == "operation":
            return receipt(s, op=params["id"])
        grant = {
            "publish": "publish",
            "preview": "publish",
            "review": "review",
            "transfer": "transfer",
            "report": "transfer",
            "move": "transfer",
        }.get(name, "learn")
        require(actor, grant)
        eid = params.get("e")
        if name == "catalog":
            return publication.catalog(s)
        if name == "material":
            return s.material(params["id"], params["source"])
        if name in ("progress", "enrollment"):
            e = s.load(eid)
            if name == "progress":
                return lesson.progress(
                    s,
                    e,
                    include_operations=request.headers.get("X-Course-Protocol")
                    == "course.v2",
                )
            if not s.accessible(e["editionId"]):
                raise Failure(403, "material_revoked")
            return lesson.view(s, e)
        if name == "report":
            return transfer.report(s, params["id"])
        tag = request.headers.get("if-match")
        if tag is not None and not re.fullmatch('"[0-9]{1,18}"', tag):
            raise Failure(412, "stale_version")
        expected = int(tag[1:-1]) if tag else None

        if name == "sendLessonMessage":
            from ..interaction.messages import send

            from services.common.course_timing import alias, trace
            with trace("courses", alias(key)):
                return send(s, eid, token, body, expected, key)
        if name in {
            "liveCapabilities",
            "openLiveCall",
            "prepareLiveCall",
            "feedbackDelivery",
            "readLesson",
            "readLessonTurn",
            "resolveLessonTurn",
            "setLessonMode",
            "openLessonCall",
            "setLessonSettings",
            "showLessonMessage",
        }:
            return interaction.handle(
                s, name, params, body, expected, key, hashed(token), request.url.path
            )

        def route(store, enrollment, op, data):
            args = store, enrollment, op, data
            if name == "publish":
                return publication.publish(*args, expected)
            if name == "preview":
                return publication.preview(*args)
            if name == "enroll":
                return publication.enroll(*args)
            if name == "transfer" or (
                name == "action" and data.get("action") == "pause"
            ):
                interaction.revoke(store, enrollment)
            if name == "action":
                return lesson.actions(*args)
            if name == "ack":
                return lesson.ack(*args, params["id"])
            if name == "submit":
                return lesson.submit(*args, params["a"])
            if name == "review":
                return lesson.review(*args)
            if name == "transfer":
                return transfer.prepare(*args)
            if name == "move":
                return transfer.move(*args, params["id"], expected)
            raise Failure()

        result = accept(s, key, request.url.path, expected, body, grant, route, eid)
        if name == "ack":
            request.state.assessment_dispatch = getattr(s, "assessment_dispatch", None)
        return result


def create_app():
    origin = urlsplit(os.environ["COURSES_ORIGIN"])
    if (
        origin.hostname not in ("localhost", "127.0.0.1")
        or os.environ.get("COURSES_PILOT") != "1"
    ):
        raise RuntimeError("Local synthetic pilot only")
    from .assessment_dispatch import assessment_lifespan
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=assessment_lifespan)
    app.state.operations = Listener()
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[origin.hostname])

    ws = urlsplit(interaction.voice_url())
    if ws.hostname not in ("127.0.0.1", "localhost") or ws.scheme not in ("ws", "wss"):
        raise RuntimeError("Expected loopback voice provider")
    connect_policy = (
        f"connect-src 'self' {ws.scheme}://{ws.netloc}; "
        if os.getenv("COURSES_VOICE_SECRET")
        else ""
    )

    @app.middleware("http")
    async def privacy(request, call_next):
        try:
            response = await call_next(request)
        except Exception as exc:  # noqa: BLE001 - redact upstream exceptions at service boundary
            print("courses request", type(exc).__name__, flush=True)
            response = JSONResponse({"code": "unavailable"}, 503)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": connect_policy
                + "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
            }
        )
        return response

    @app.exception_handler(Failure)
    async def failure(request, exc):
        return JSONResponse(exc.body, exc.status)

    @app.get("/health/ready")
    def ready():
        with connect() as db:
            db.execute("SELECT 1 FROM enrollments LIMIT 0")
        return {"ready": True}

    def endpoint(spec):
        async def run(request: Request):
            if spec["operationId"] == "waitOperation":
                return await app.state.operations.wait(
                    request, request.cookies.get(COOKIE, "")
                )
            data = None
            if request.method in ("POST", "PUT"):
                raw = bytearray()
                async for part in request.stream():
                    raw.extend(part)
                    if len(raw) > 512000:
                        raise Failure(413, "invalid_input")
                try:
                    data = json.loads(raw)
                except (ValueError, RecursionError):
                    raise Failure(422, "invalid_input")
            reply = await run_in_threadpool(handle, request, spec, data)
            if isinstance(reply, Response):
                return reply
            hint = getattr(request.state, "assessment_dispatch", None)
            background = None
            if (
                hint
                and getattr(app.state, "assessment_dispatch", None) is not None
                and app.state.assessment_dispatch.assessment_enabled
            ):
                from starlette.background import BackgroundTask
                background = BackgroundTask(app.state.assessment_dispatch.offer, hint)
            if reply.get("state") in (
                "accepted",
                "processing",
                "reconciling",
            ) and reply.get("operationId"):
                return JSONResponse(reply, 202, headers={"Retry-After": "1"}, background=background)
            return JSONResponse(reply, background=background)

        return run

    for path, methods in API["paths"].items():
        for method, spec in methods.items():
            app.add_api_route(
                PREFIX + path,
                endpoint(spec),
                methods=[method.upper()],
                name=spec["operationId"],
            )
    app.add_api_route("/internal/course-v1/turn-events", ingress, methods=["POST"])
    app.add_api_route("/internal/course-v2/turn-events", ingress_v2, methods=["POST"])
    if os.getenv("COURSES_LEARNING") == "1":
        from ..learning import voice as learning_voice

        from ..learning import http as learning_http

        learning_http.mount(app)
        learning_voice.mount(app)
    dist = CONTRACTS.parents[1] / "apps/courses-web/dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app
