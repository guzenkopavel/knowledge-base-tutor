"""Synthetic PG tests for the post-ACK assessment hint."""

import os
import pytest
from fastapi.testclient import TestClient
from services.courses.http import create_app
from services.courses.http.assessment_dispatch import AssessmentDispatch
from services.courses.interaction import dispatch, messages
from services.courses.storage import Store, connect, uid
from services.courses.http.auth import resolve
from services.courses.tests.test_feedback_delivery import grade
from services.courses.tests.test_editions import act

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_FEEDBACK_TEST") != "1", reason="isolated Courses PG"
)


def test_ack_hint_committed_once_and_replay(monkeypatch):
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    c, p, _, token = grade(False)
    act(c, p, "next")
    c.get(p + "/lesson")
    monkeypatch.setenv("COURSES_ASSESSMENT_EARLY_DISPATCH", "1")
    monkeypatch.setattr(dispatch.Companion, "enabled", staticmethod(lambda _: True))
    # The ACK itself is the only source of an assessment hint.
    view = c.get(p)
    with connect() as db:
        db.execute(
            "UPDATE lesson_sessions SET memory_enabled=true WHERE eid=%s",
            (view["enrollmentId"],),
        )
    hints = []

    def offer(self, hint):
        with connect() as db:
            row = db.execute(
                "SELECT state FROM memory_dispatch WHERE source_id=%s", (hint[-1],)
            ).fetchone()
        hints.append((hint, row))

    monkeypatch.setattr(AssessmentDispatch, "offer", offer)
    origin = os.environ["COURSES_ORIGIN"]
    with TestClient(create_app(), base_url=origin, headers={"Origin": origin}) as http:
        login = http.post(
            "/v1/courses/session",
            json={"token": token},
            headers={"Idempotency-Key": uid()},
        )
        assert login.status_code == 200
        http.headers["X-CSRF-Token"] = login.json()["csrf"]
        card = view["current"]
        key = uid()
        path = "/v1/courses" + p + "/deliveries/" + card["deliveryId"] + "/ack"
        body = {
            "attemptId": card["attemptId"],
            "digest": card["digest"],
            "status": "shown",
        }
        headers = {"Idempotency-Key": key, "If-Match": f'"{view["version"]}"'}
        first = http.post(path, json=body, headers=headers)
        assert first.status_code == 200, first.text
        assert len(hints) == 1 and hints[0][1] == ("queued",)
        second = http.post(path, json=body, headers=headers)
        assert second.status_code == 200 and len(hints) == 1


def test_enqueue_conflict_has_no_hint(monkeypatch):
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    c, p, _, token = grade(False)
    act(c, p, "next")
    c.get(p + "/lesson")
    monkeypatch.setattr(dispatch.Companion, "enabled", staticmethod(lambda _: True))
    with connect() as db:
        actor = resolve(db, c.c.cookies["courses_session"])
        st = Store(db, actor)
        e = st.load(p.rsplit("/", 1)[-1], lock=True)
        db.execute(
            "UPDATE lesson_sessions SET memory_enabled=true WHERE eid=%s",
            (e["enrollmentId"],),
        )
        first = dispatch.teaching_event(st, e)
        assert first and dispatch.teaching_event(st, e) is None


@pytest.mark.parametrize("timeout", [False, True])
def test_uncommitted_assessment_claim_is_observed(monkeypatch, timeout):
    import threading
    import time

    from services.courses.contracts import Failure

    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    client, path, _, _ = grade(False)
    act(client, path, "next")
    client.get(path + "/lesson")
    monkeypatch.setattr(dispatch.Companion, "enabled", staticmethod(lambda _: True))
    with connect() as db:
        actor = resolve(db, client.c.cookies["courses_session"])
        store = Store(db, actor)
        enrollment = store.load(path.rsplit("/", 1)[-1], lock=True)
        db.execute(
            "UPDATE lesson_sessions SET memory_enabled=true WHERE eid=%s",
            (enrollment["enrollmentId"],),
        )
        hint = dispatch.teaching_event(store, enrollment)
        assert hint
        lesson = {"lesson_id": hint[3], "agent_id": hint[4]}
        lesson["lesson_id"] = db.execute(
            "SELECT lesson_id FROM memory_dispatch WHERE source_id=%s", (hint[-1],)
        ).fetchone()[0]

    class Memory:
        calls = []

        def __init__(self, *args):
            pass

        def write(self, **payload):
            self.calls.append(payload["source_id"])
            return {"source": {"id": uid(), "rev": 1}}

    monkeypatch.setattr(dispatch, "Companion", Memory)
    locked, release = threading.Event(), threading.Event()
    original = dispatch.authorize

    def slow_authorize(*args):
        result = original(*args)
        locked.set()
        assert release.wait(3)
        return result

    monkeypatch.setattr(dispatch, "authorize", slow_authorize)
    worker = threading.Thread(target=dispatch.pump, args=(hint[-1],))
    worker.start()
    assert locked.wait(2)
    timer = None
    try:
        if not timeout:
            timer = threading.Timer(0.08, release.set)
            timer.start()
        with connect() as db:
            store = Store(db, actor)
            if timeout:
                with pytest.raises(Failure) as err:
                    messages._settle_card(
                        store, enrollment, lesson, time.monotonic() + 0.05
                    )
                assert err.value.status == 503
            else:
                messages._settle_card(store, enrollment, lesson, time.monotonic() + 1)
    finally:
        release.set()
        worker.join(3)
        if timer:
            timer.join()
    assert not worker.is_alive()
    assert Memory.calls == [hint[-1]]
