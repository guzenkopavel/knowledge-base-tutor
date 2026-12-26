"""Loopback synthetic pilot. Operator credentials stay out of the Courses process."""

import hashlib
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

import psycopg
import requests
import uvicorn
from fastapi import FastAPI, HTTPException, Request

from services.common.migrate import migrate
from services.common.python_app import create_app
from services.common.register import _id, register
from services.common.register_subject import register_subject
from services.memory.register_contact import register_contact
from services.user_profile.publish_dictionary import publish_dictionary
from services.user_profile.register_projection import register_projection

path = Path(os.environ["COURSES_COMPANION_CONFIG"])
root = path.parent
local = "http://127.0.0.1:"
agents = ["tutor", "mentor"]
apps = ["a", "b", "reverse", "manual"]


def secret(label):
    file = root / label
    if not file.exists():
        file.write_text(secrets.token_hex(32))
    return file.read_text()


def url(kind):
    user = "companion_" + kind.replace("-", "_")
    return (
        "postgresql://"
        + user
        + ":"
        + os.environ[kind.upper().replace("-", "_") + "_DB_PASSWORD"]
        + "@127.0.0.1:" + os.getenv("COURSE_MEMORY_DB_PORT","18639") + "/"
        + user
    )


permissions = {
    "memory": [
        "session.open",
        "event.write",
        "memory.context",
        "context.read",
        "owner.manage",
        "profile.evidence",
        "memory.search",
    ],
    "user-profile": [
        "profile.write",
        "profile.dictionary",
        "profile.manage",
        "profile.project",
        "memory.invalidate",
        "profile.delegate",
    ],
    "agent-profile": ["persona.read"],
    "publisher": ["persona.author", "persona.publish_tenant", "persona.read"],
}
fields = [
    "music.instrument",
    "learning.goal",
    "learning.format",
    "human.name",
    "human.profession",
    "learning.language",
]
cfg = {
    "memory_mode": "standard",
    "semantic_search": True,
    "profile_integration": True,
    "max_jobs": 8,
    "profile_extraction": {"enabled": True, "supersede_fields": fields[:3]},
    "agent_actions": True,
    "consolidation": {
        "enabled": True,
        "threshold": 4,
        "window_size": 4,
        "interval_seconds": 5,
    },
    "profile_evidence": {"enabled": True},
}


def seed(service):
    with psycopg.connect(url(service)) as db:
        migrate(db, service)
        for app in apps:
            for kind in (
                [service, "publisher"] if service == "agent-profile" else [service]
            ):
                key = secret(app + kind)
                register(
                    db,
                    {
                        "app_id": app,
                        "config_revision": 2,
                        "tenants": ["demo"],
                        "config": (
                            cfg
                            | {
                                "profile_extraction": {"enabled": False},
                                "semantic_search": False,
                            }
                            if app == "manual"
                            else cfg
                        )
                        if service == "memory"
                        else {},
                        "credential": {
                            "sha256": hashlib.sha256(key.encode()).hexdigest(),
                            "principal": "publisher"
                            if kind == "publisher"
                            else "courses",
                            "permissions": permissions[kind],
                            "tenants": ["demo"],
                        },
                    },
                )
            if service == "agent-profile":
                register_subject(
                    db,
                    {
                        "app_id": app,
                        "principal": "publisher",
                        "tenant": "demo",
                        "user": "publisher",
                    },
                )
            if (
                service == "user-profile"
                and not db.execute(
                    "select 1 from profile_dictionary_revisions where app_id=%s and revision>1",
                    (app,),
                ).fetchone()
            ):
                publish_dictionary(
                    db,
                    {
                        "app_id": app,
                        "expected_revision": 1,
                        "fields": [
                            {
                                "field": f,
                                "value_type": "string",
                                "allowed_values": [],
                                "purpose": "preference"
                                if f in ("learning.language", "learning.format")
                                else "fact",
                                "action_axis": None,
                                "accept_hypothesis": False,
                            }
                            for f in fields
                        ],
                    },
                )


operator = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
lock = threading.Lock()


@operator.post("/bind")
def bind(request: Request, body: dict):
    app = next(
        (
            a
            for a in apps
            if secrets.compare_digest(
                "Bearer " + secret(a + "operator"),
                request.headers.get("Authorization", ""),
            )
        ),
        None,
    )
    if (
        not app
        or body.get("persona") not in agents
        or body.get("channel") != "web"
        or body.get("audience") != "private"
    ):
        raise HTTPException(403)
    user = _id(body["user"], "user")
    scene = body.get("scene")
    if scene is not None:
        _id(scene, "scene")
    teacher = body["persona"]
    base = {"app_id": app, "tenant": "demo", "principal": "courses", "user": user}
    grant = dict(
        **base,
        persona=teacher,
        channel="web",
        audience="private",
        relation="pair"
        + hashlib.sha256(json.dumps([user, teacher]).encode()).hexdigest(),
        scene=scene,
        branch="main",
    )
    with lock:
        # Never reissue an operator grant removed since its initial provisioning.
        for kind, scope in [
            ("agent-profile", base),
            ("user-profile", base),
            ("projection", grant),
            ("memory", grant),
        ]:
            marker = root / (
                "bound-"
                + hashlib.sha256(
                    json.dumps([kind, scope], sort_keys=True).encode()
                ).hexdigest()
            )
            if marker.exists():
                continue
            with psycopg.connect(
                url("user-profile" if kind == "projection" else kind)
            ) as db:
                if kind == "memory":
                    register_contact(
                        db,
                        grant
                        | {
                            "speakers": [
                                {"role": "user", "id": user},
                                {"role": "agent", "id": teacher},
                            ]
                        },
                    )
                elif kind == "projection":
                    register_projection(db, grant | {"allow_initiative": False})
                else:
                    register_subject(db, base)
            marker.touch()
    return {"bound": True}


def start(stack):
    import tiktoken

    tiktoken.get_encoding("o200k_base")
    for service in ("memory", "user-profile", "agent-profile"):
        seed(service)
    for key, name, kind in [
        ("MEMORY_PROFILE_ROUTES_FILE", "profile.json", "user-profile"),
        ("PROFILE_MEMORY_ROUTES_FILE", "memory.json", "memory"),
    ]:
        file = root / name
        file.write_text(json.dumps({a: {"demo": secret(a + kind)} for a in apps}))
        os.environ[key] = str(file)
    os.environ.update(
        MEMORY_API_URL=local + "18642", USER_PROFILE_API_URL=local + "18643"
    )
    children = []

    def spawn(name, args, **params):
        log = stack.enter_context((root / (name + ".log")).open("a"))
        p = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, **params)
        children.append(p)
        stack.callback(lambda: p.poll() is None and p.terminate())

    # Agent Profile normally runs inside its container. Bind only localhost in the pilot.
    spawn(
        "agent",
        [
            "node",
            "--import",
            "tsx",
            "--import",
            Path("scripts/course-memory/loopback.mjs").resolve().as_uri(),
            "src/server.ts",
        ],
        cwd="services/agent-profile",
        env={
            "DATABASE_URL": url("agent-profile"),
            "PORT": "18644",
            "PATH": os.environ["PATH"],
            "HOME": os.environ["HOME"],
        },
    )
    for i in range(100):
        try:
            if requests.get(local + "18644/health/ready", timeout=1).ok:
                break
        except requests.RequestException:
            pass
        time.sleep(0.2)
    else:
        raise RuntimeError("agent startup")
    for app in apps:
        for teacher in agents:
            auth = {
                "Authorization": "Bearer " + secret(app + "publisher"),
                "Idempotency-Key": "publish-" + teacher,
            }
            if requests.get(
                local + "18644/v1/personas/" + teacher + "/versions/1",
                headers=auth,
                timeout=3,
            ).ok:
                continue
            card = {
                "name": teacher,
                "age_band": "adult",
                "profession": "преподаватель",
                "domains": ["обучение"],
                "tone": {
                    "warmth": "warm",
                    "length": "balanced" if teacher == "tutor" else "compact",
                },
                "editable": ["length"],
            }
            requests.post(
                local + "18644/v1/personas",
                headers=auth,
                json={"persona_id": teacher, "visibility": "tenant", "card": card},
                timeout=5,
            ).raise_for_status()
    servers = []
    owners = [("memory", 18642), ("user-profile", 18643)]
    if os.getenv("COURSE_MEMORY_COLOCATE") == "1":
        from colocated import start_http

        children.append(start_http(stack, root, url))
        owners = []
    for name, port in [*owners, ("operator", 18645)]:
        if name != "operator":
            os.environ.update(COMPANION_SERVICE=name, DATABASE_URL=url(name))
        api = operator if name == "operator" else create_app()
        server = uvicorn.Server(
            uvicorn.Config(
                api, host="127.0.0.1", port=port, access_log=False, log_level="error"
            )
        )
        threading.Thread(target=server.run, daemon=True).start()
        servers.append(server)
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.02)
        else:
            raise RuntimeError(name + " startup")
    for name in ("engine_worker", "profile_extraction_worker"):
        spawn(
            name,
            [sys.executable, "-m", "services.memory." + name],
            env={**os.environ, "DATABASE_URL": url("memory")},
        )
    client = {
        a: {
            "tenant": "demo",
            "agents": agents,
            "memory": local + "18642",
            "agent": local + "18644",
            "operator": local + "18645",
            "memory_token": secret(a + "memory"),
            "agent_token": secret(a + "agent-profile"),
            "operator_token": secret(a + "operator"),
        }
        for a in apps
    }
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(client))
    temp.replace(path)
    print("ready")
    while all(p.poll() is None for p in children):
        time.sleep(1)
    raise RuntimeError("child exited")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with ExitStack() as stack:
        start(stack)
