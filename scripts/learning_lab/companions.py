"""Local owners for the synthetic Learning Lab. Run from the repository root."""

import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg
import uvicorn
from fastapi import FastAPI, HTTPException, Request

from services.common.register import register
from services.common.register_subject import register_subject
from services.courses.companion_client import Companion
from services.memory.register_contact import register_contact
from services.user_profile.publish_dictionary import publish_dictionary
from services.user_profile.register_projection import register_projection

from .database import ROOT, start
from .fixtures import seed

HOME = ROOT / "demo" / "companions"
CONFIG = HOME / "client.json"
PORTS = {"memory": 19542, "profile": 19543, "agent": 19544, "operator": 19545}
ACTORS = seed()["actors"]
APP = ACTORS["learner"]["app_id"]
TENANT = ACTORS["learner"]["tenant_id"]
USER = ACTORS["learner"]["subject_id"]
TEACHERS = [ACTORS[k]["subject_id"] for k in ("teacher", "alternate")]
BASE = {"app_id": APP, "tenant": TENANT, "principal": "courses", "user": USER}
MEMORY = {
    "memory_mode": "standard",
    "semantic_search": False,
    "profile_integration": False,
    "max_jobs": 8,
    "profile_extraction": {"enabled": False},
    "agent_actions": True,
    "consolidation": {"enabled": False},
}


def url(service):
    return f"http://127.0.0.1:{PORTS[service]}"


def token(key):
    path = HOME / key
    if not path.exists():
        with path.open("x") as out:
            out.write(secrets.token_hex(32))
    return path.read_text()


def register_client(db, key, principal, permissions):
    register(
        db,
        {
            "app_id": APP,
            "config_revision": 3,
            "tenants": [TENANT],
            "config": MEMORY if key == "memory" else {},
            "credential": {
                "sha256": hashlib.sha256(token(key).encode()).hexdigest(),
                "principal": principal,
                "permissions": permissions,
                "tenants": [TENANT],
            },
        },
    )


def scope(teacher):
    return {"user": USER, "persona": teacher, "channel": "web", "audience": "private"}


def grant(teacher):
    relation = hashlib.sha256(json.dumps([USER, teacher]).encode()).hexdigest()
    return (
        BASE
        | scope(teacher)
        | {"relation": "pair" + relation, "scene": None, "branch": "main"}
    )


def dictionary(db, revision):
    publish_dictionary(
        db,
        {
            "app_id": APP,
            "expected_revision": revision,
            "fields": [
                {
                    "field": field,
                    "value_type": "string",
                    "allowed_values": [],
                    "purpose": "preference",
                    "action_axis": axis,
                    "accept_hypothesis": False,
                }
                for field, axis in [
                    ("learning.format", None),
                    ("human.length", "length"),
                    ("human.explanation", "explanation"),
                ]
            ],
        },
    )


def claim(client, field, value, version):
    client.post(
        url("profile") + f"/v1/users/{USER}/claims",
        headers={
            "Authorization": "Bearer " + token("writer"),
            "Idempotency-Key": field.replace(".", "-"),
        },
        json={
            "expected_profile_version": version,
            "input": {
                "fact": {"field": field, "value": value, "kind": "stated_preference"},
                "basis": {"type": "setting", "form_id": "learning-lab"},
            },
        },
    ).raise_for_status()


def provision(env):
    # A restart must not recreate revoked grants or replace forgotten inputs.
    marker = HOME / "provisioned"
    if marker.exists():
        return
    with psycopg.connect(env["MEMORY_DSN"]) as db:
        register_client(
            db,
            "memory",
            "courses",
            ["session.open", "event.write", "memory.context", "context.read"],
        )
        for teacher in TEACHERS:
            register_contact(
                db,
                grant(teacher)
                | {
                    "speakers": [
                        {"role": "user", "id": USER},
                        {"role": "agent", "id": teacher},
                    ]
                },
            )
    with psycopg.connect(env["AGENT_PROFILE_DSN"]) as db:
        register_client(db, "agent", "courses", ["persona.read"])
        register_client(
            db,
            "publisher",
            "publisher",
            ["persona.author", "persona.publish_tenant", "persona.read"],
        )
        register_subject(db, BASE)
        register_subject(db, BASE | {"principal": "publisher", "user": "publisher"})
    with psycopg.connect(env["USER_PROFILE_DSN"]) as db:
        register_client(db, "profile", "courses", ["profile.project"])
        register_client(db, "writer", "writer", ["profile.write"])
        register_subject(db, BASE)
        register_subject(db, BASE | {"principal": "writer"})
        dictionary(db, 1)
        for teacher in TEACHERS:
            register_projection(
                db, grant(teacher) | {"allow_initiative": teacher == TEACHERS[0]}
            )
    token("operator")
    marker.write_text(datetime.now(UTC).isoformat())


def operator():
    api = FastAPI(openapi_url=None)
    bearer = "Bearer " + token("operator")

    @api.post("/bind")
    def bind(request: Request, body: dict):
        if not secrets.compare_digest(
            bearer.encode(), request.headers.get("Authorization", "").encode()
        ) or body not in [scope(t) for t in TEACHERS]:
            raise HTTPException(403)
        return {"bound": True}

    @api.get("/health/ready")
    def ready():
        return {"ready": True}

    return api


def publish(client):
    marker = HOME / "seeded"
    if marker.exists():
        return
    for i, teacher in enumerate(TEACHERS):
        card = {
            "name": ACTORS[("teacher", "alternate")[i]]["name"],
            "age_band": "adult",
            "profession": "преподаватель",
            "domains": ["обучение"],
            "tone": {
                "warmth": ("warm", "reserved")[i],
                "length": ("balanced", "compact")[i],
                "reasoning": ("questions", "examples")[i],
            },
            "editable": ["length"],
        }
        client.post(
            url("agent") + "/v1/personas",
            headers={
                "Authorization": "Bearer " + token("publisher"),
                "Idempotency-Key": "publish-" + teacher,
            },
            json={"persona_id": teacher, "visibility": "tenant", "card": card},
        ).raise_for_status()
    claim(client, "learning.format", "video", 0)
    claim(client, "human.length", "detailed", 1)
    Companion(APP, TENANT, USER, TEACHERS[0], session="lab-initial").write(
        "seed1",
        "turn1",
        "user",
        "Дай один короткий пример.",
        (HOME / "provisioned").read_text(),
    )
    marker.touch()


def wait(client, processes):
    for _ in range(150):
        if any(p.poll() is not None for p in processes):
            raise RuntimeError(f"Service exited, see {HOME}/*.log")
        try:
            if all(client.get(url(s) + "/health/ready").is_success for s in PORTS):
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.2)
    raise RuntimeError("Services not ready")


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def serve():
    for port in PORTS.values():
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
    env = start("demo")
    if os.environ.get("LEARNING_LAB_REQUIRE_EXISTING") != "1":
        provision(env)
    cfg = {"tenant": TENANT, "agents": TEACHERS}
    for name in PORTS:
        cfg[name] = url(name)
        cfg[name + "_token"] = token(name)
    tmp = HOME / "client.tmp"
    tmp.write_text(json.dumps({APP: cfg}))
    tmp.replace(CONFIG)
    os.environ["COURSES_COMPANION_CONFIG"] = str(CONFIG)
    children = []
    with ExitStack() as stack, httpx.Client(trust_env=False, timeout=15) as client:
        for name, port in PORTS.items():
            childenv = {k: os.environ[k] for k in ("HOME", "PATH")}
            cwd = Path.cwd()
            if name == "agent":
                cwd = cwd / "services/agent-profile"
                args = [
                    os.environ.get(
                        "LAB_NODE",
                        str(HOME / "node") if (HOME / "node").is_file() else "node",
                    ),
                    "--import",
                    "tsx",
                    "--import",
                    Path("scripts/course-memory/loopback.mjs").resolve().as_uri(),
                    "src/server.ts",
                ]
                childenv.update(DATABASE_URL=env["AGENT_PROFILE_DSN"], PORT=str(port))
            elif name == "operator":
                args = [
                    sys.executable,
                    "-m",
                    "scripts.learning_lab.companions",
                    "operator",
                ]
            else:
                service = "memory" if name == "memory" else "user-profile"
                childenv.update(
                    COMPANION_SERVICE=service,
                    DATABASE_URL=env[service.upper().replace("-", "_") + "_DSN"],
                    MEMORY_READ_POOL_SIZE="4",
                    MEMORY_COURSE_POOL_SIZE="2",
                    PROFILE_CREDENTIAL_POOL_SIZE="2",
                )
                args = [
                    os.environ.get("LAB_COMMON_PYTHON", str(HOME / "venv/bin/python")),
                    "-m",
                    "uvicorn",
                    "services.common.python_app:create_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--no-access-log",
                ]
            log = stack.enter_context((HOME / (name + ".log")).open("a"))
            proc = subprocess.Popen(
                args, cwd=cwd, env=childenv, stdout=log, stderr=subprocess.STDOUT
            )
            stack.callback(stop, proc)
            children.append(proc)
        wait(client, children)
        publish(client)
        print(f"Ready. COURSES_COMPANION_CONFIG={CONFIG}", flush=True)
        while all(p.poll() is None for p in children):
            time.sleep(1)
        raise RuntimeError("A companion stopped")


if __name__ == "__main__":
    import signal

    os.umask(0o077)
    HOME.mkdir(parents=True, mode=0o700, exist_ok=True)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["serve", "operator", "status"])
    action = cli.parse_args().action
    if action == "operator":
        uvicorn.run(operator(), host="127.0.0.1", port=PORTS[action], access_log=False)
    elif action == "status":
        with httpx.Client(trust_env=False, timeout=12) as client:
            for name in PORTS:
                print(
                    name,
                    client.get(url(name) + "/health/ready")
                    .raise_for_status()
                    .status_code,
                )
    else:

        def shutdown(*_):
            raise SystemExit()

        signal.signal(signal.SIGTERM, shutdown)
        serve()
