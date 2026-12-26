"""Explicit opt-in. Launch isolated real PostgreSQL + HTTP, no ingestion worker."""

import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from hashlib import sha256
from uuid import uuid4

import psycopg
import pytest

from scripts.learning_lab.database import start
from services.common.register import register
from services.knowledge_library.auth import Failure
from services.knowledge_library.client import Client
from services.knowledge_library.wire import ROUTES


@pytest.fixture(scope="session")
def server():
    if os.getenv("LEARNING_LAB_TEST") != "1":
        pytest.skip("Set LEARNING_LAB_TEST=1 to start the local Docker integration lab")
    env = start("library-tests")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        fd = sock.fileno()
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "services.knowledge_library.http:create_app",
                "--factory",
                "--fd",
                str(fd),
                "--no-access-log",
            ],
            pass_fds=(fd,),
            env={**os.environ, **env},
        )
        try:
            with Client(base, "unregistered", "school", timeout=2) as probe:
                for _ in range(200):
                    try:
                        probe.call("capabilities")
                    except Failure as exc:
                        if exc.status == 401:
                            break
                        if proc.poll() is not None:
                            raise
                        time.sleep(0.1)
                else:
                    raise RuntimeError("Library not ready")
            yield base, env
        finally:
            proc.terminate()
            proc.wait(10)


@pytest.fixture
def clients(server):
    base, env = server
    with ExitStack() as stack:
        result = {}
        for tag in ("P", "Q"):
            app = tag + uuid4().hex
            token = secrets.token_urlsafe(32)
            permissions = sorted({r[2]["x-permission"] for r in ROUTES.values()})
            with psycopg.connect(env["KNOWLEDGE_LIBRARY_DSN"]) as db:
                register(
                    db,
                    {
                        "app_id": app,
                        "config_revision": 1,
                        "config": {},
                        "tenants": ["school", "other"],
                        "credential": {
                            "sha256": sha256(token.encode()).hexdigest(),
                            "principal": "product",
                            "permissions": permissions,
                            "tenants": ["school", "other"],
                        },
                    },
                )
                for suffix, tenant, subject in [
                    ("", "school", "same"),
                    ("2", "school", "peer"),
                    ("3", "other", "same"),
                    ("4", "school", "unknown"),
                ]:
                    if suffix != "4":
                        db.execute(
                            "INSERT INTO service_subject_grants VALUES(%s,%s,'product',%s)",
                            (app, tenant, subject),
                        )
                    result[tag + suffix] = stack.enter_context(
                        Client(base, token, tenant, subject, timeout=30)
                    )
            result[tag + "id"] = app
        yield result
