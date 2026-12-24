import json
import os

import pytest

from services.courses.contracts import CONTRACTS, Failure
from services.courses.engine.reference import make_engine
from services.courses.http.auth import login, resolve
from services.courses.pilot import seed
from services.courses.storage import J, Store, connect, uid
from services.courses.storage.commands import accept
from services.courses.worker import claim, dispatch, finish

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_QUEUE_TEST") != "1", reason="requires idle dedicated queue"
)


def test_lost_ack(tmp_path):
    m = json.loads((CONTRACTS / "manifest.a1.json").read_text())
    token = seed()["a-pilot"]
    ed, eid, key = uid(), uid(), uid()
    with connect() as db:
        actor = resolve(db, login(db, token))
        db.execute(
            "INSERT INTO editions VALUES (%s,%s,%s,%s,'1','x',%s,DEFAULT)",
            (*actor.scope, ed, ed, J(m)),
        )
        db.execute(
            "INSERT INTO materials VALUES(%s,%s,%s,'test',false,1,'v1')",
            (*actor.scope, ed),
        )
        db.execute(
            "INSERT INTO enrollments VALUES (%s,%s,%s,%s,%s,0,1,%s)",
            (
                *actor.owner,
                eid,
                ed,
                J(
                    {
                        "enrollmentId": eid,
                        "generation": 1,
                        "version": 0,
                        "editionId": ed,
                    }
                ),
            ),
        )
        db.execute(
            "INSERT INTO bindings VALUES(%s,%s,%s,%s,1,'reference',true,NULL)",
            (*actor.owner, eid),
        )

        def handler(s, e, op, b):
            s.enqueue(op, e, "bindEnrollment", {"manifest": m})
            s.save(e, "accepted", op)
            return {"operationId": op, "state": "accepted"}

        def submit(k=key, body=None):
            body = body or {}
            return accept(Store(db, actor), k, "bind", 0, body, "learn", handler, eid)

        receipt = submit()
        assert submit() == receipt
        with pytest.raises(Failure, match="key_reused"):
            submit(body={"a": 1})
        with pytest.raises(Failure, match="stale_version"):
            submit(uid())
    old = claim()
    assert old.eid == eid and claim() is None
    registry = lambda _: make_engine(tmp_path)
    result = dispatch(old, registry)
    assert result.state == "confirmed"
    with connect() as db:
        db.execute("UPDATE outbox SET available=now() WHERE op=%s", (old.op,))
    new = claim()
    assert new.tries == 2 and dispatch(new, registry) == result

    def apply(s, e, l, r, data):
        assert l == new
        return {"operationId": l.op, "state": "confirmed"}

    finish(old, result, apply)
    finish(new, result, apply)
    finish(new, result, apply)
    with connect() as db:
        assert submit()["state"] == "confirmed"
        assert db.execute(
            "SELECT count(*) FROM inbox WHERE op=%s", (old.op,)
        ).fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM events WHERE op=%s", (old.op,)
        ).fetchone() == (2,)


@pytest.mark.parametrize(
    "route",
    [
        "reference",
        pytest.param(
            "deeptutor",
            marks=pytest.mark.skipif(
                os.getenv("COURSES_TRANSFER_TEST") != "1",
                reason="requires isolated DeepTutor",
            ),
        ),
    ],
)
def test_claim_without_dispatch_is_not_a_send(monkeypatch, route):
    from services.courses import lesson
    from services.courses.tests.test_transfer import Journey

    j = Journey(monkeypatch, route)
    j.action("start")
    j.submit("May I have tea, please?", wait=False)
    lost = claim()
    with connect() as db:
        db.execute("UPDATE outbox SET available=now() WHERE op=%s", (lost.op,))
    live = claim()
    assert live.tries == 2 and lost.op == live.op
    assert dispatch(lost).state == "unknown"
    actual = dispatch(live)
    assert actual.state == "confirmed"
    with connect() as db:
        db.execute("UPDATE outbox SET available=now() WHERE op=%s", (live.op,))
    recovery = claim()
    assert recovery.tries == 3
    assert dispatch(recovery) == actual
    finish(live, actual, lesson.apply)
    finish(recovery, actual, lesson.apply)
    assert j.view()["state"] == "between_lessons"
    assert len(j.stats()["attempts"]) == 1


def test_predispatch_failure_survives_operator_resume(monkeypatch):
    from services.courses import lesson, worker
    from services.courses.diagnostics import reconcile
    from services.courses.tests.test_transfer import Journey

    j = Journey(monkeypatch)
    j.action("start")
    j.submit("Can I have tea, please?", wait=False)
    lease = claim()
    worker.defer(lease, park=True)
    assert reconcile(lease.op)
    assert worker.tick(lesson.apply)
    assert j.view()["state"] == "between_lessons"
    assert len(j.stats()["attempts"]) == 1


@pytest.mark.parametrize(
    "path",
    [
        "reference",
        "confirmed",
        "exhausted",
        pytest.param(
            "transfer",
            marks=pytest.mark.skipif(
                os.getenv("COURSES_TRANSFER_TEST") != "1",
                reason="requires isolated DeepTutor",
            ),
        ),
    ],
)
def test_revisit_after_hotel_hint(monkeypatch, path):
    from services.courses.tests.test_transfer import Journey

    j = Journey(monkeypatch)
    j.action("start")
    j.submit("Could I get a cup of tea, please?")
    first = j.stats()["attempts"][0]
    j.action("next")
    j.action("hint")
    j.submit("Can I have two towels, please?")
    j.action("next")
    if path == "exhausted":
        j.action("hint")
    if path in ("exhausted", "confirmed"):
        j.submit("May I have three pillows, please?")
    else:
        j.submit("May I have one pillow, please?")
    if path == "exhausted":
        assert j.view()["next"]["action"] == "review"
    elif path == "confirmed":
        assert j.view()["state"] == "completed"
    else:
        assert j.view()["state"] == "in_lesson"

    def hotel_due():
        return next(g["dueAt"] for g in j.stats()["goals"] if g["id"] == "quantity")

    previous_due = hotel_due()
    assert previous_due
    j.write(
        "/reviews",
        {
            "attemptId": first["attemptId"],
            "revision": first["revision"],
            "reason": "wrong input",
        },
    )
    assert j.client.get(j.path + "/lesson")["acceptedText"] is None
    j.action("next")
    j.submit("May I have tea, please?")
    assert hotel_due() == previous_due
    if path == "confirmed":
        assert j.view()["state"] == "completed"
        assert j.view()["next"]["action"] == "summary"
        assert len(j.stats()["attempts"]) == 4
        return
    if path == "exhausted":
        assert j.view()["next"]["action"] == "review"
        assert j.view()["state"] != "completed"
        assert "next" not in j.view()["allowedActions"]
        return
    if path == "transfer":
        j.complete(j.begin("deeptutor"))
        assert hotel_due() == previous_due
    j.action("next")
    assert j.view()["current"]["activity"] == "hotel.pillows"
    j.submit("Can I have three pillows, please?")
    assert j.view()["state"] == "completed"
