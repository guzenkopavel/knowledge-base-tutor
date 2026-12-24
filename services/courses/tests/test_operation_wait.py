"""Opt-in: isolated, published A1 Reference DB without a worker."""

import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from .. import lesson, worker
from ..contracts import check
from ..http import operation_wait
from ..http.auth import hashed
from ..storage import connect, uid
from .client import PREFIX, Client, fixture
from .test_editions import ack, act, enroll, submissions

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_WAIT_TEST") != "1", reason="disposable PG"
)


def until(test):
    deadline = time.monotonic() + 3
    while not test():
        assert time.monotonic() < deadline
        time.sleep(0.005)


@pytest.fixture
def pending(monkeypatch):
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    token = secrets.token_urlsafe(32)
    with connect() as db:
        db.execute(
            "INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES('a','demo',%s,'{learn}',%s)",
            (uid(), hashed(token)),
        )
    client = Client(token)
    p = enroll(client, fixture())
    act(client, p, "start")
    view = ack(client, p)
    op = client.post(
        submissions(p, view),
        {"action": "answer", "text": "Can I have tea, please?"},
        view["version"],
    )["operationId"]
    with client.c as http:
        listener = http.app.state.operations
        until(lambda: listener.ready)
        yield http, PREFIX + "/operations/" + op + "/wait", listener
    assert not listener.ready and not listener.waiters


@pytest.mark.parametrize("send", [True, False])
def test_wait_at_commit(pending, monkeypatch, send):
    http, path, listener = pending
    monkeypatch.setattr(operation_wait, "WAIT_SECONDS", 0.65)
    cursor = http.get(path).json()["cursor"]
    args = {"params": {"after": cursor}}
    with ThreadPoolExecutor(1) as pool:
        f = pool.submit(http.get, path, **args)
        until(lambda: listener.waiters)
        time.sleep(0.08)
        if not send:
            monkeypatch.setattr(worker, "notify", lambda *_: None)
        start = time.monotonic()
        assert worker.tick(lesson.apply)
        result = f.result().json()
        elapsed = time.monotonic() - start
        print("notify", send, "elapsed_ms", round(elapsed * 1000))
        assert (elapsed < 0.45) == send
        check("OperationSnapshot", result)
        assert result["operation"]["state"] in ("processing", "confirmed")
    final = http.get(path, **args).json()
    assert final["operation"]["state"] == "confirmed" and final["cursor"] != cursor
    check("OperationSnapshot", final)
    assert http.get(path, params={"after": "foreign"}).json() == final
    assert http.get(path, params={"after": final["cursor"]}).status_code == 204
    listener.ready = False
    assert http.get(path, params={"after": final["cursor"]}).status_code == 501
    assert http.get(path.removesuffix("/wait")).json()["state"] == "confirmed"
    assert not worker.tick(lesson.apply)


def test_revoke_while_waiting(pending, monkeypatch):
    http, path, listener = pending
    monkeypatch.setattr(operation_wait, "WAIT_SECONDS", 0.3)
    cursor = http.get(path).json()["cursor"]
    with ThreadPoolExecutor(1) as pool:
        f = pool.submit(http.get, path, params={"after": cursor})
        until(lambda: listener.waiters)
        with connect() as db:
            db.execute(
                "DELETE FROM sessions WHERE session_hash=%s",
                (hashed(http.cookies["courses_session"]),),
            )
        assert f.result().status_code == 401
    assert worker.tick(lesson.apply)


def test_requires_review(pending):
    http, path, _ = pending
    lease = worker.claim()
    worker.defer(lease, True, "requires_review")
    assert http.get(path).json()["operation"]["state"] == "requires_review"


def test_lost_listener_and_restart(pending):
    http, path, listener = pending
    first = listener.backend_pid
    cursor = http.get(path).json()["cursor"]
    with ThreadPoolExecutor(1) as pool:
        f = pool.submit(http.get, path, params={"after": cursor})
        until(lambda: listener.waiters)
        time.sleep(0.1)
        with connect() as db:
            assert db.execute("SELECT pg_terminate_backend(%s)", (first,)).fetchone()[0]
        assert f.result().status_code in (204, 501)
    until(lambda: listener.ready and listener.backend_pid != first)
    assert worker.tick(lesson.apply)
    assert http.get(path).json()["operation"]["state"] == "confirmed"
    assert not worker.tick(lesson.apply)


def test_already_ready_and_disconnect(pending, monkeypatch):
    http, path, listener = pending
    assert worker.tick(lesson.apply)
    first = http.get(path).json()
    assert first["operation"]["state"] == "confirmed"

    async def disconnected(self):
        return True

    monkeypatch.setattr("starlette.requests.Request.is_disconnected", disconnected)
    assert http.get(path, params={"after": first["cursor"]}).status_code == 204
    assert not listener.waiters
