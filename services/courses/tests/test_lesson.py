"""Run only against an idle synthetic pilot database with a dedicated worker."""

import json
import os
from functools import partial

import pytest

from services.courses import lesson, publication, worker
from services.courses.contracts import CONTRACTS, Failure, check
from services.courses.http.auth import authorize
from services.courses.storage import Store, connect, uid
from services.courses.storage.commands import accept

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_QUEUE_TEST") != "1", reason="requires idle dedicated queue"
)


@pytest.mark.parametrize("assisted", [False, True])
def test_lesson(assisted, monkeypatch):
    monkeypatch.setenv("COURSES_ENGINE", "reference")
    m = json.loads((CONTRACTS / "manifest.a1.json").read_text())
    m["course"] = "lesson-test-" + uid()
    owner = ("b", "demo", uid())
    with connect() as db:
        db.execute(
            "INSERT INTO accounts(app_id,tenant_id,subject_id,grants) VALUES (%s,%s,%s,%s)",
            (*owner, ["learn", "publish", "review"]),
        )
        s = Store(db, authorize(db, *owner, 1))
        assert not db.execute("SELECT 1 FROM outbox WHERE available<=now()").fetchone()
        draft = accept(
            s, uid(), "preview", None, {"manifest": m}, "publish", publication.preview
        )
        v = draft["version"]
        accept(
            s,
            uid(),
            "publish",
            v,
            {"digest": draft["digest"]},
            "publish",
            partial(publication.publish, expected=v),
        )
        initial = accept(
            s,
            uid(),
            "enroll",
            None,
            {"course": m["course"]},
            "learn",
            publication.enroll,
        )
        check("Enrollment", initial)
        eid = initial["enrollmentId"]
    assert worker.tick(lesson.apply)

    def read():
        with connect() as db:
            s = Store(db, authorize(db, *owner, 1))
            e = s.load(eid)
            view = lesson.view(s, e)
            check("Enrollment", view)
            return view

    def write(handler, body, *args, grant="learn", key=None, version=None):
        with connect() as db:
            s = Store(db, authorize(db, *owner, 1))

            def run(s, e, op, b):
                return handler(s, e, op, b, *args)

            r = accept(
                s,
                key or uid(),
                handler.__name__,
                version or s.load(eid)["version"],
                body,
                grant,
                run,
                eid,
            )
            check("Operation", r)
        if r["state"] == "accepted":
            assert worker.tick(lesson.apply)
            assert not read()["pendingOperation"]
        return r

    def act(name):
        write(lesson.actions, {"action": name})

    def ack(status="shown"):
        c = read()["current"]
        write(
            lesson.ack,
            {"attemptId": c["attemptId"], "digest": c["digest"], "status": status},
            c["deliveryId"],
        )

    def answer(text):
        v = read()
        aid = v["current"]["attemptId"]
        key = uid()
        body = {"action": "answer", "text": text}
        write(lesson.submit, body, aid, key=key)
        first = read()
        replay = write(lesson.submit, body, aid, key=key, version=v["version"])
        assert replay["state"] == "confirmed" and first == read()
        return first["feedback"]

    act("start")
    with pytest.raises(Failure, match="active_attempt"):
        answer("Tea.")
    ack()
    act("pause")
    act("resume")
    if assisted:
        act("hint")
        ack("interrupted")
        act("explain")
        ack()
        act("repeat")
        ack()
        assert answer("Can I have tea, please?")["credit"] == []
        act("next")
        assert read()["current"]["activity"] == "cafe.water"
        ack()
        answer("May I have some water, please?")
    else:
        answer("Could I get a cup of tea, please?")
    assert read()["state"] == "between_lessons"
    act("next")
    ack()
    if assisted:
        assert answer("Could I have one towel, please?")["credit"] == ["polite-request"]
        act("next")
        ack()
        answer("Could I get three pillows, please?")
    else:
        answer("Can I have two towels, please?")
    assert read()["state"] == "completed"

    def progress():
        with connect() as db:
            s = Store(db, authorize(db, *owner, 1))
            return lesson.progress(s, s.load(eid))

    p = progress()
    assert len(p["attempts"]) == (4 if assisted else 2)
    assert all(g["state"] == "met" and g["dueAt"] for g in p["goals"])
    assert p["attempts"][-1]["answer"].endswith("please?")
    last = p["attempts"][-1]
    write(
        lesson.review,
        {"attemptId": last["attemptId"], "revision": 1, "reason": "Synthetic review"},
        grant="review",
    )
    assert read()["state"] == "in_lesson"
    assert progress()["attempts"][-1]["state"] == "invalidated"
    assert {g["id"] for g in progress()["goals"] if g["state"] == "met"} == {
        "polite-request"
    }
