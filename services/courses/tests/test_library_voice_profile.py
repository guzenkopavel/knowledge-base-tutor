"""Opt-in measurement of the fresh Library checks used by voice packets."""

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from psycopg.errors import LockNotAvailable

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors
from services.common import pilot_pool
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401
from services.knowledge_library import catalog, http
from services.knowledge_library.auth import authenticate
from services.knowledge_library.client import Client


@pytest.mark.skipif(os.getenv("COURSES_PROFILE_LIBRARY") != "1", reason="Opt-in timings")
def test_library_voice_authorization_cost(library_lab, monkeypatch):  # noqa: F811
    actor = lab_actors()["learner"]
    manifest = programs.mastery_programs()["physics-intro"]
    p = next(p for p in manifest["placements"].values()
             if p["resource"]["objectId"] == "study-physics-intro-observe")
    token = (Path(os.environ["COURSES_HOME"]) / f"library-{actor['app_id']}-courses").read_text()
    base = {"refs": [p["resource"]], "role": p["role"], "format": p["format"]}
    measurements = []
    real_connection = pilot_pool.connection

    class TimedConnection:
        def __init__(self, db, measurement):
            self.db, self.measurement = db, measurement

        def __getattr__(self, name):
            return getattr(self.db, name)

        def execute(self, *args, **kwargs):
            start = time.perf_counter()
            try:
                return self.db.execute(*args, **kwargs)
            finally:
                self.measurement[0] += 1
                self.measurement[1] += time.perf_counter() - start

    @contextmanager
    def timed_connection(dsn, timeout):
        with real_connection(dsn, timeout) as db:
            yield TimedConnection(db, measurements[-1])

    monkeypatch.setenv("LEARNING_LAB_POOL", "1")
    monkeypatch.setattr(pilot_pool, "connection", timed_connection)
    with Client(os.environ["LIBRARY_URL"], token, actor["tenant_id"], actor["subject_id"], timeout=60) as client:
        for purpose in (p["purpose"], "model"):
            body = {**base, "purpose": purpose}
            start = time.perf_counter()
            remote = client.call("resolve", body)
            remote_time = time.perf_counter() - start
            results = []
            for mode in ("baseline", "locked_rows"):
                with monkeypatch.context() as variant:
                    if mode == "baseline":
                        variant.setattr(catalog, "resolve", catalog._resolve)
                    measurements.append([0, 0.0])
                    start = time.perf_counter()
                    local = http._execute("resolve", "Bearer " + token, actor["tenant_id"],
                                          actor["subject_id"], body, {}, "")
                    elapsed = time.perf_counter() - start
                    results.append(json.loads(local.body))
                    count, sql_time = measurements[-1]
                    print("LIBRARY_PROFILE", purpose, mode, "http_s", round(remote_time, 3),
                          "in_process_s", round(elapsed, 3), "sql_calls", count,
                          "sql_s", round(sql_time, 3))
            assert results[0] == results[1] == remote
            assert remote["items"][0]["status"] == "available"
    # A grant update must acquire this same collection lock. A cached access
    # result is valid only while the resolving transaction retains it.
    dsn = os.environ["KNOWLEDGE_LIBRARY_DSN"]
    with psycopg.connect(dsn) as reader:
        principal = authenticate(reader, "Bearer " + token, actor["tenant_id"], actor["subject_id"],
                                 "knowledge.read")
        catalog._access(reader, principal, p["resource"]["collectionId"], "teach", p["resource"])
        with pytest.raises(LockNotAvailable), psycopg.connect(dsn) as writer:
            writer.execute("SELECT 1 FROM collections WHERE id=%s FOR UPDATE NOWAIT",
                           (p["resource"]["collectionId"],))
    # A new request must not reuse the previously locked row or its rights.
    with library.client(os.environ, "editor") as editor:
        editor.call("setGrant", {"collectionId": programs.COLLECTION,
            "ref": p["resource"], "recipient": {"application": actor["app_id"],
            "tenant": actor["tenant_id"]}, "rights": [], "expectedPolicyRevision": 2}, key="revoke")
    measurements.append([0, 0.0])
    denied = http._execute("resolve", "Bearer " + token, actor["tenant_id"],
                           actor["subject_id"], {**base, "purpose": "model"}, {}, "")
    assert json.loads(denied.body)["items"][0]["status"] == "unavailable"
