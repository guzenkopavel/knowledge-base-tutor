"""Fault injection at durable boundaries of an isolated Courses installation."""

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Barrier

import httpx
import pytest

from services.courses import lesson, worker
from services.courses.contracts import CONTRACTS
from services.courses.engine.reference import ReferenceAdapter
from services.courses.pilot import seed
from services.courses.storage import connect, uid

from .client import PREFIX, Client
from .test_editions import ack, act, answer, course, enroll, guard, submissions

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_FAULT_TEST") != "1",
    reason="requires an isolated synthetic database",
)


def prepared(monkeypatch, who="student"):
    tokens = guard(monkeypatch)
    m = course()
    Client(tokens["a-author"]).publish(m)
    c = Client(tokens["a-" + who])
    p = enroll(c, m)
    return c, p, act(c, p, "start")


def test_uncertain_hint_review(monkeypatch):
    c, path, v = prepared(monkeypatch, "pilot")
    body = {"action": "answer", "text": "Can I have tea, please?"}
    c.post(submissions(path, v), body, v["version"], status=409)
    ack(c, path)
    h = act(c, path, "hint")
    interrupted = ack(c, path, "interrupted")
    assert interrupted["current"]["deliveryId"] != h["current"]["deliveryId"]
    c.post(submissions(path, v), body, interrupted["version"], status=409)
    for name in ("explain", "repeat"):
        act(c, path, name)
        assert ack(c, path)["current"]["attemptId"] == v["current"]["attemptId"]
    result = answer(c, path, body["text"])
    assert result["feedback"]["credit"] == [] and result["state"] == "in_lesson"
    assert len(c.get(path + "/progress")["attempts"]) == 1
    act(c, path, "next")
    ack(c, path)
    after = answer(c, path, "May I have some water, please?")
    assert after["state"] == "between_lessons"
    a = c.get(path + "/progress")["attempts"][-1]
    req = {
        "attemptId": a["attemptId"],
        "reason": "Synthetic review",
        "revision": a["revision"],
    }
    key = uid()
    c.post(path + "/reviews", req, after["version"], key, status=202)
    assert worker.tick(lesson.apply)
    assert c.post(path + "/reviews", req, after["version"], key)["state"] == "confirmed"
    p = c.get(path + "/progress")
    assert (
        p["attempts"][-1]["state"] == "invalidated"
        and p["attempts"][-1]["revision"] == 2
    )
    assert all(g["state"] != "met" for g in p["goals"])
    assert act(c, path, "next")["current"]["activity"] == "cafe.water"


@contextmanager
def server(origin, logs):
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "services.courses.http:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            "18572",
            "--no-access-log",
        ],
        env={**os.environ, "COURSES_ORIGIN": origin},
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        with httpx.Client(base_url=origin, trust_env=False) as http:
            for _ in range(200):
                assert process.poll() is None
                try:
                    if http.get("/health/ready").status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.05)
            else:
                pytest.fail("server did not become ready")
            yield
    finally:
        process.terminate()
        logs.append(process.communicate(timeout=10)[0])


def expire(op):
    with connect() as db:
        assert (
            db.execute("UPDATE outbox SET available=now() WHERE op=%s", (op,)).rowcount
            == 1
        )


def test_concurrent_http_restart_reconcile(monkeypatch):
    c, path, _ = prepared(monkeypatch)
    view = ack(c, path)
    endpoint = PREFIX + submissions(path, view)
    origin = "http://127.0.0.1:18572"
    cookie = c.c.cookies.get("courses_session")
    headers = {
        "cookie": "courses_session=" + cookie,
        "origin": origin,
        "x-csrf-token": c.c.headers["x-csrf-token"],
        "if-match": f'"{view["version"]}"',
    }
    body = {"action": "answer", "text": "Excuse me, could we please get some tea?"}
    logs = []
    barrier = Barrier(2)

    def tab(key):
        with httpx.Client(base_url=origin, headers=headers, trust_env=False) as client:
            barrier.wait(timeout=5)
            response = client.post(
                endpoint, json=body, headers={"idempotency-key": key}
            )
            # Discard both bodies, including the identifier of the accepted operation.
            return response.status_code, key

    keys = (uid(), uid())
    for key in keys:
        c.get("/operations/by-key/" + key, 404)
    with server(origin, logs), ThreadPoolExecutor(max_workers=2) as pool:
        entries = sorted(pool.map(tab, keys))
    assert [x[0] for x in entries] == [202, 412]
    key = entries[0][1]
    op = c.get("/operations/by-key/" + key)["operationId"]
    # Crash after the engine has committed, before the worker can commit its receipt.
    script = """from services.courses import worker
import os,sys
lease=worker.claim()
assert lease.op==sys.argv[1]
assert worker.dispatch(lease).state=='confirmed'
os._exit(17)
"""
    crashed = subprocess.run(
        [sys.executable, "-c", script, op], check=False, capture_output=True
    )
    assert crashed.returncode == 17
    logs.extend([crashed.stdout, crashed.stderr])
    assert c.get(path)["pendingOperation"] == op
    expire(op)
    script = """from services.courses import worker,lesson
assert worker.tick(lesson.apply)
"""
    recovered = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, check=True
    )
    logs.extend([recovered.stdout, recovered.stderr])
    with (
        server(origin, logs),
        httpx.Client(base_url=origin, headers=headers, trust_env=False) as http,
    ):
        receipt = http.get(PREFIX + "/operations/by-key/" + key).json()
        assert receipt["operationId"] == op and receipt["state"] == "confirmed"
        assert (
            http.post(endpoint, json=body, headers={"idempotency-key": key}).json()
            == receipt
        )
        assert (
            http.post(
                endpoint, json={"action": "skip"}, headers={"idempotency-key": key}
            ).status_code
            == 409
        )
        assert (
            http.post(
                endpoint, json=body, headers={"idempotency-key": uid()}
            ).status_code
            == 412
        )
        assert http.get(PREFIX + path).json()["state"] == "between_lessons"
        assert len(http.get(PREFIX + path + "/progress").json()["attempts"]) == 1
    with connect() as db:
        assert db.execute(
            "SELECT count(*) FROM verdicts WHERE op=%s", (op,)
        ).fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM inbox WHERE op=%s", (op,)
        ).fetchone() == (1,)
    for marker in [
        *keys,
        cookie,
        headers["x-csrf-token"],
        body["text"],
        os.environ["COURSES_SERVER_A"],
        os.environ["COURSES_DSN"],
    ]:
        if any(marker.encode() in log for log in logs):
            pytest.fail("Private marker appeared in process output")


def test_no_proof_no_credit(monkeypatch, capsys):
    c, path, _ = prepared(monkeypatch)
    v = ack(c, path)
    private_text = "Can I have tea, please?"
    r = c.post(
        submissions(path, v),
        {"action": "answer", "text": private_text},
        v["version"],
        status=202,
    )
    op = r["operationId"]

    def unavailable(route):
        raise ConnectionError(private_text)

    assert worker.tick(lesson.apply, unavailable)
    assert private_text not in capsys.readouterr().out
    # No receipt exists. Restore the real route; unknown is still not evidence of failure.
    for _ in range(4):
        expire(op)
        assert worker.tick(lesson.apply)
    with connect() as db:
        assert db.execute(
            "SELECT tries,available FROM outbox WHERE op=%s", (op,)
        ).fetchone() == (5, None)
        assert db.execute(
            "SELECT count(*) FROM verdicts WHERE op=%s", (op,)
        ).fetchone() == (0,)
    assert c.get("/operations/" + op)["state"] == "reconciling"
    after = c.get(path)
    assert after["allowedActions"] == [] and after["pendingOperation"] == op
    c.post(path + "/actions", {"action": "next"}, after["version"], status=409)
    c.post(submissions(path, v), {"action": "skip"}, after["version"], status=409)
    assert all(g["state"] == "pending" for g in c.get(path + "/progress")["goals"])


def test_old_reader_and_publication_guard(monkeypatch):
    # Simulate an additive minor release without replacing the real scheduler.
    execute = ReferenceAdapter.execute

    def minor(self, command):
        result = execute(self, command)
        return result.model_copy(
            update={"data": {**result.data, "optional_v1_1": "extra"}}
        )

    monkeypatch.setattr(ReferenceAdapter, "execute", minor)

    c, path, _ = prepared(monkeypatch)
    v = ack(c, path)
    assert "optional_v1_1" not in json.dumps(v)
    with connect() as db:
        assert db.execute(
            "SELECT count(*) FROM evidence JOIN operations USING(op) WHERE eid=%s AND proof->'data'->>'optional_v1_1'='extra'",
            (v["enrollmentId"],),
        ).fetchone() == (2,)
    reader = """
    import {readV1} from './examples/client-v1.ts'
    import {readFileSync} from 'node:fs'
    import assert from 'node:assert/strict'
    const v=JSON.parse(readFileSync(0,'utf8'))
    const old=readV1(v)
    assert(old.canAnswer && old.prompt===v.current.prompt)
    assert.deepEqual(old,readV1({...v,addedField:1}))
    assert.throws(()=>readV1({...v,requiredCapabilities:['unknown.v2']}),/capability_missing/)
    """
    subprocess.run(
        ["node", "--input-type=module", "-e", reader],
        cwd=CONTRACTS,
        input=json.dumps(v),
        text=True,
        check=True,
    )
    m = course()
    m["requiredCapabilities"].append("unknown.v2")
    with connect() as db:
        n = db.execute("SELECT count(*) FROM attempts").fetchone()
    author = Client(seed()["a-author"])
    assert (
        author.post("/previews", {"manifest": m}, status=422)["field"]
        == "$.requiredCapabilities"
    )
    c.post("/enrollments", {"course": m["course"]}, status=404)
    with connect() as db:
        assert db.execute("SELECT count(*) FROM attempts").fetchone() == n
