"""Controlled Courses journal and request races on an isolated PostgreSQL."""

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from services.courses.contracts import Failure
from services.courses.http.auth import resolve
from services.courses.interaction import session
from services.courses.http.auth import hashed
from services.courses.interaction import dispatch, messages
from services.courses.storage import connect, digest, uid
from .test_feedback_delivery import grade, patch_turn_pump

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_FEEDBACK_TEST") != "1",
    reason="requires isolated Courses PostgreSQL",
)


def prepare(monkeypatch, memory):
    monkeypatch.delenv("COURSES_DISPATCH_ASYNC", raising=False)
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    c, p, _, token = grade(False)
    path = p + "/lesson"
    state = c.get(path)
    state = c.post(
        path + "/settings",
        {"scope": "personal", "scopeRev": state["scopeRev"], "memory": memory},
        c.get(p)["version"],
    )
    return c, p, token, c.get(p)["version"], {
        "scopeRev": state["scopeRev"], "text": "My instrument is the viola.",
        "modality": "text",
    }


@pytest.mark.parametrize("fast", [True, False])
def test_worker_lease_is_observed_without_second_write(monkeypatch, fast):
    c, p, _, version, body = prepare(monkeypatch, True)
    entered, release = threading.Event(), threading.Event()
    writes, contexts, generated, threads = [], [], [], []

    class Memory:
        def __init__(self, *args):
            pass

        @staticmethod
        def enabled(app):
            return True

        def write(self, **payload):
            writes.append(payload["source_id"])
            entered.set()
            assert release.wait(3)
            return {"source": {"id": uid(), "rev": 1}}

        def context(self, query):
            contexts.append(query)
            return {"packet_id": "synthetic", "coverage": {"semantic": "ready"}}

        def valid(self, packet):
            return True

        def check_reference(self):
            return {"id": "synthetic"}

    monkeypatch.setattr(dispatch, "Companion", Memory)
    monkeypatch.setattr(messages, "contact", lambda *args: Memory())
    monkeypatch.setattr(messages, "_style", lambda *args: None)
    monkeypatch.setattr(messages, "generate",
                        lambda *a, **kw: (generated.append(a[3]) or "Synthetic reply", None))
    real_pump = dispatch.pump
    first = True

    def raced(source):
        nonlocal first
        if not first:
            return real_pump(source)
        first = False
        thread = threading.Thread(target=real_pump, args=(source,))
        threads.append(thread)
        thread.start()
        assert entered.wait(2)
        if fast:
            threading.Timer(0.08, release.set).start()
        return False

    patch_turn_pump(monkeypatch, messages, raced)
    key = uid()
    try:
        if fast:
            reply = c.post(p + "/lesson/messages", body, version, key)
            assert reply["memoryState"] == "ready"
        else:
            start = time.monotonic()
            c.post(p + "/lesson/messages", body, version, key, status=503)
            assert 0.35 <= time.monotonic() - start < 2
            assert not contexts and not generated
            release.set()
            threads[0].join(2)
            reply = c.post(p + "/lesson/messages", body, version, key)
            assert reply["memoryState"] == "ready"
        assert len(writes) == len(contexts) == len(generated) == 1
        assert generated[0]["packet_id"] == "synthetic"
    finally:
        release.set()
        for thread in threads:
            thread.join(3)


def test_duplicate_generation_and_revocation(monkeypatch):
    c, p, token, version, body = prepare(monkeypatch, False)
    entered, release = threading.Event(), threading.Event()
    calls = []

    def generate(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(3)
        return "Synthetic reply", None

    monkeypatch.setattr(messages, "generate", generate)
    key = uid()
    path = p + "/lesson/messages"
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(c.post, path, body, version, key)
        try:
            assert entered.wait(2)
            c.post(path, body, version, key, status=503)
            conflict = c.post(path, dict(body, text="Different"), version, key, status=409)
            assert conflict["code"] == "key_reused"
        finally:
            release.set()
        reply = first.result(timeout=3)
    assert c.post(path, body, version, key) == reply and calls == [1]
    with connect() as db:
        db.execute("UPDATE accounts SET revoked=true WHERE login_hash=%s", (hashed(token),))
    c.post(path, body, version, key, status=401)


def test_live_assessment_and_current_ack_share_wait_budget(monkeypatch):
    c, p, _, version, body = prepare(monkeypatch, True)
    card_entered, card_release, card_done = (threading.Event() for _ in range(3))
    user_entered, user_release, user_done = (threading.Event() for _ in range(3))
    writes, generated, threads = [], [], []

    class Memory:
        def __init__(self, *args):
            pass

        @staticmethod
        def enabled(app):
            return True

        def write(self, **payload):
            writes.append(payload["role"])
            entered, release = (
                (card_entered, card_release)
                if payload["role"] == "agent"
                else (user_entered, user_release)
            )
            entered.set()
            assert release.wait(3)
            return {"source": {"id": uid(), "rev": 1}}

        def context(self, query):
            return {"packet_id": "synthetic"}

        def valid(self, packet):
            return True

        def check_reference(self):
            return {"id": "synthetic"}

    monkeypatch.setattr(dispatch, "Companion", Memory)
    monkeypatch.setattr(messages, "contact", lambda *args: Memory())
    monkeypatch.setattr(messages, "_style", lambda *args: None)
    monkeypatch.setattr(
        messages,
        "generate",
        lambda *a, **kw: (generated.append(a[3]) or "Synthetic reply", None),
    )
    eid = p.rsplit("/", 1)[-1]
    assessment = uid()
    with connect() as db:
        actor = resolve(db, c.c.cookies["courses_session"])
        from services.courses.storage import Store

        store = Store(db, actor)
        enrollment = store.load(eid, lock=True)
        current = session(store, enrollment)
        current.update(scope="role", scene_id="assessment-" + current["scene_id"])
        assert (
            dispatch.enqueue(
                store, enrollment, current, assessment, "agent", "task.shown"
            )
            == "pending"
        )

    def deliver(source, done):
        try:
            dispatch.pump(source)
        finally:
            done.set()

    card_worker = threading.Thread(target=deliver, args=(assessment, card_done))
    threads.append(card_worker)
    card_worker.start()
    assert card_entered.wait(2)

    class Clock:
        now = time.monotonic()
        waits = []

        def monotonic(self):
            return self.now

        def __getattr__(self, name):
            return getattr(time, name)

        def sleep(self, seconds):
            # Advance the request's clock only after the observed lease has
            # been released and committed. Real DB time is not a test budget.
            self.waits.append(seconds)
            self.now += seconds
            if not card_release.is_set():
                card_release.set()
                assert card_done.wait(3)
            else:
                user_release.set()
                assert user_done.wait(3)

    clock = Clock()
    monkeypatch.setattr(messages, "time", clock)
    initial = clock.monotonic()
    deadlines = {}
    real_card = messages._settle_card
    real_delivery = messages._settle_delivery

    def observe_card(*args):
        deadlines["card_in"] = args[-1]
        result = real_card(*args)
        deadlines["card_out"] = result
        return result

    def observe_delivery(*args):
        deadlines["delivery_in"] = args[-1]
        return real_delivery(*args)

    monkeypatch.setattr(messages, "_settle_card", observe_card)
    monkeypatch.setattr(messages, "_settle_delivery", observe_delivery)

    def raced(source):
        if source == assessment:
            return dispatch.pump(source)
        worker = threading.Thread(target=deliver, args=(source, user_done))
        threads.append(worker)
        worker.start()
        assert user_entered.wait(2)
        return False

    patch_turn_pump(monkeypatch, messages, raced)
    try:
        reply = c.post(p + "/lesson/messages", body, version)
        assert reply["memoryState"] == "ready"
        assert writes == ["agent", "user"]
        assert generated == [{"packet_id": "synthetic"}]
        assert len(clock.waits) >= 2
        assert deadlines["card_in"] == pytest.approx(initial + 0.4)
        assert deadlines["card_out"] == pytest.approx(deadlines["card_in"])
        assert deadlines["delivery_in"] == pytest.approx(deadlines["card_out"])
    finally:
        card_release.set()
        user_release.set()
        for worker in threads:
            worker.join(3)


def test_failure_and_connection_close_release_request_lock(monkeypatch):
    c, p, _, version, body = prepare(monkeypatch, False)
    key = uid()
    eid = p.rsplit("/", 1)[-1]
    with connect() as db:
        owner = db.execute(
            "SELECT app_id,tenant_id,subject_id FROM lesson_sessions WHERE eid=%s", (eid,)
        ).fetchone()
    lock = digest(["course-message", owner, key])
    abandoned = connect()
    assert abandoned.execute(
        "SELECT pg_try_advisory_lock(hashtextextended(%s,0))", (lock,)
    ).fetchone()[0]
    abandoned.close()

    def fail(*args, **kwargs):
        raise Failure(503, "unavailable")

    monkeypatch.setattr(messages, "generate", fail)
    path = p + "/lesson/messages"
    c.post(path, body, version, key, status=503)
    monkeypatch.setattr(messages, "generate", lambda *a, **kw: ("Recovered", None))
    assert c.post(path, body, version, key)["text"] == "Recovered"


@pytest.mark.parametrize("user_finish", [0.35, 0.50])
def test_assessment_and_user_share_deadline_on_virtual_clock(monkeypatch, user_finish):
    from types import SimpleNamespace

    class Clock:
        now = 0.0

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    clock = Clock()

    class Cursor:
        def __init__(self, result):
            self.result = result

        def fetchall(self):
            return self.result

        def fetchone(self):
            return self.result

    class Store:
        u = ("a", "demo", "subject")
        db = SimpleNamespace(commit=lambda: None)

        def q(self, query, args):
            if "ORDER BY created_at" in query:
                return Cursor([("card",)])
            if "SKIP LOCKED" in query:
                return Cursor(
                    ("committed", None)
                    if clock.now >= 0.2
                    else ("sent_unknown", "lease")
                )
            if "next_try>now()" in query:
                return Cursor(
                    ("committed", False)
                    if clock.now >= user_finish
                    else ("sent_unknown", True)
                )
            raise AssertionError(query)

    monkeypatch.setattr(messages, "time", clock)
    patch_turn_pump(monkeypatch, messages, lambda source: False)
    store = Store()
    enrollment = {"enrollmentId": "e"}
    lesson = {"lesson_id": "l", "agent_id": "teacher"}
    deadline = messages._settle_card(store, enrollment, lesson, 0.4)
    assert deadline == pytest.approx(0.4)
    assert clock.now >= 0.2
    if user_finish < deadline:
        messages._settle_delivery(store, enrollment, "user", deadline)
        assert clock.now < deadline
    else:
        with pytest.raises(Failure) as err:
            messages._settle_delivery(store, enrollment, "user", deadline)
        assert err.value.status == 503
        assert clock.now == pytest.approx(deadline)
