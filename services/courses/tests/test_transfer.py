"""Dedicated idle database only. Real adapters. Never run against a shared queue."""

import json
import os

import pytest

from services.courses import lesson, worker
from services.courses.engine.routes import engine
from services.courses.http.auth import hashed
from services.courses.pilot import GRANTS, seed
from services.courses.storage import connect, uid
from services.courses.transfer.stage import cleanup, stage

from .client import Client, fixture

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_TRANSFER_TEST") != "1", reason="needs isolated real adapters"
)


class Journey:
    def __init__(self, monkeypatch, route="reference"):
        monkeypatch.setenv("COURSES_ENGINE", route)
        seed()
        token = uid()
        self.subject = uid()
        with connect() as db:
            db.execute(
                "INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES('a','demo',%s,%s,%s)",
                (self.subject, GRANTS, hashed(token)),
            )
        self.client = Client(token)
        m = fixture()
        m["course"] = "migration-" + uid()
        self.ed = self.client.publish(m)
        e = self.client.post("/enrollments", {"course": m["course"]})
        self.eid = e["enrollmentId"]
        self.path = "/enrollments/" + self.eid
        self.wait()
        self.previous = []

    def view(self):
        return self.client.get(self.path)

    def stats(self):
        return self.client.get(self.path + "/progress")

    def wait(self):
        for _ in range(3):
            if not self.view().get("pendingOperation"):
                return
            assert worker.tick(lesson.apply)
        assert not self.view().get("pendingOperation")

    def write(self, path, body, wait=True):
        key = uid()
        op = self.client.post(self.path + path, body, self.view()["version"], key)
        if wait:
            self.wait()
        self.previous.append((key, op["operationId"]))
        return op

    def action(self, action):
        self.write("/actions", {"action": action})
        self.show()

    def show(self):
        c = self.view().get("current")
        if c and not c["shown"]:
            self.write(
                "/deliveries/" + c["deliveryId"] + "/ack",
                {"status": "shown", "attemptId": c["attemptId"], "digest": c["digest"]},
            )

    def submit(self, text=None, wait=True):
        a = self.view()["current"]["attemptId"]
        data = {"action": "answer", "text": text} if text else {"action": "skip"}
        return self.write("/attempts/" + a + "/submissions", data, wait)

    def begin(self, target):
        return self.client.post(
            self.path + "/transfers", {"target": target}, self.view()["version"]
        )

    def report(self, t):
        return self.client.get("/transfers/" + t["transferId"])

    def move(self, t, action="commit", key=None):
        return self.client.post(
            "/transfers/" + t["transferId"] + "/actions",
            {"action": action},
            t["version"],
            key,
        )

    def complete(self, t, registry=engine):
        assert stage(registry)
        verified = self.report(t)
        assert verified["state"] == "verified", verified
        key = uid()
        result = self.move(verified, key=key)
        assert self.move(verified, key=key) == result
        assert result["state"] == "committed"
        assert self.view()["editionId"] == self.ed
        with connect() as db:
            assert db.execute(
                "SELECT count(*) FROM bindings WHERE eid=%s AND active", (self.eid,)
            ).fetchone() == (1,)
        for key, op in self.previous:
            assert self.client.get("/operations/by-key/" + key)["operationId"] == op
        return result


def test_open_return_and_fence(monkeypatch):
    j = Journey(monkeypatch)
    j.action("start")
    j.action("hint")
    before = j.view()["current"]
    t = j.begin("deeptutor")
    j.client.post(
        j.path + "/actions", {"action": "pause"}, j.view()["version"], status=409
    )
    committed = j.complete(t)
    assert j.view()["current"] == before
    j.submit("Can I have tea, please?")
    assert j.view()["feedback"]["credit"] == []
    old = j.stats()
    j.complete(j.move(committed, "rollback"))
    assert j.stats() == old
    j.action("next")
    assert j.view()["current"]["activity"] == "cafe.water"
    j.submit("May I have some water, please?")
    assert j.view()["state"] == "between_lessons"


def test_replacement(monkeypatch):
    j = Journey(monkeypatch, "deeptutor")
    j.action("start")
    j.action("hint")
    before = j.view()["current"]
    r = engine("reference")
    monkeypatch.setattr(r, "exact", False)
    j.complete(j.begin("reference"))
    after = j.view()["current"]
    assert (
        after["attemptId"] != before["attemptId"]
        and after["activity"] != before["activity"]
    )
    assert j.stats()["attempts"][0]["state"] == "replaced"
    j.show()
    j.submit("May I have some water, please?")
    assert j.view()["state"] == "between_lessons"


def test_revocation(monkeypatch):
    j = Journey(monkeypatch)
    t = j.begin("deeptutor")
    assert stage()
    assert j.report(t)["state"] == "verified"
    with connect() as db:
        db.execute(
            "UPDATE accounts SET revoked=true, revision=revision+1 WHERE subject_id=%s",
            (j.subject,),
        )
    j.client.get("/transfers/" + t["transferId"], 401)
    for _ in range(20):
        if not cleanup():
            break
    with connect() as db:
        assert db.execute(
            "SELECT generation,cleanup,active FROM bindings WHERE eid=%s ORDER BY generation",
            (j.eid,),
        ).fetchall() == [(1, "erased", False), (2, "erased", False)]


def test_repeated_import(monkeypatch):
    from services.courses.transfer.stage import acquire, compare

    j = Journey(monkeypatch)
    t = j.begin("deeptutor")
    job = acquire()
    compare(*job)
    # Simulate losing the report after the external write.
    with connect() as db:
        db.execute(
            """UPDATE transfers SET doc=jsonb_set(doc,'{until}','0') WHERE tid=%s""",
            (t["transferId"],),
        )
    j.complete(t)
    assert j.view()["state"] == "ready"
    again = j.move(j.report(t), "rollback")
    j.complete(again)
    j.action("start")
    assert j.view()["current"]["activity"] == "cafe.order"


@pytest.mark.parametrize("point", ["ready", "open", "between", "completed"])
def test_real_cutover(point, monkeypatch):
    j = Journey(monkeypatch, "deeptutor")
    other = Journey(monkeypatch)
    untouched = other.view()
    if point != "ready":
        j.action("start")
    if point in ("between", "completed"):
        j.submit("Could I get a cup of tea, please?")
    if point == "completed":
        j.action("next")
        j.submit("Can I have two towels, please?")
    before = j.view()
    old = j.stats()
    j.complete(j.begin("reference"))
    engine.cache_clear()
    monkeypatch.setenv("COURSES_ROUTES", "reference")
    monkeypatch.setenv("COURSES_ENGINE", "reference")
    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    from services.courses.contracts import Failure

    with pytest.raises(Failure):
        engine("deeptutor")
    j.client = ClientFromSession(j.client)
    assert j.stats() == old
    after = j.view()
    for field in (
        "current",
        "allowedActions",
        "lesson",
        "state",
        "feedback",
        "next",
        "editionId",
    ):
        assert after[field] == before[field]
    assert other.view() == untouched
    if point == "ready":
        j.action("start")
    if point in ("ready", "open"):
        j.submit("Could I get a cup of tea, please?")
        assert j.view()["state"] == "between_lessons"
    if point == "between":
        j.action("next")
        j.submit("Can I have two towels, please?")
    if point in ("between", "completed"):
        assert j.view()["state"] == "completed"


def ClientFromSession(old):
    from fastapi.testclient import TestClient

    from services.courses.http import create_app

    new = Client.__new__(Client)
    new.c = TestClient(create_app(), base_url=os.environ["COURSES_ORIGIN"])
    new.c.cookies.update(old.c.cookies)
    new.c.headers.update(old.c.headers)
    return new


def test_history_and_conflict(monkeypatch):
    j = Journey(monkeypatch)
    j.action("start")
    j.submit()
    j.action("next")
    j.submit("May I have some water, please?", wait=False)
    lease = worker.claim()
    result = worker.dispatch(lease)
    worker.finish(lease, result, lesson.apply)
    a = j.stats()["attempts"][-1]
    j.write(
        "/reviews",
        {"attemptId": a["attemptId"], "revision": a["revision"], "reason": "control"},
    )
    before = j.stats()
    assert [a["state"] for a in before["attempts"]] == ["skipped", "invalidated"]
    t = j.complete(j.begin("deeptutor"))
    worker.finish(lease, result, lesson.apply)
    assert j.stats() == before
    j.action("next")
    j.submit("Can I have tea, please?")
    delta = j.stats()
    assert len(delta["attempts"]) == 3
    back = j.move(t, "rollback")

    # Negative fixture removes a goal only at the receiving boundary.
    class Incompatible:
        def execute(self, c):
            assert c.action == "validateImport"
            changed = json.loads(c.model_dump_json())
            changed["payload"]["snapshot"]["goals"].pop("quantity")
            return engine("reference").execute(type(c).model_validate(changed))

    assert stage(lambda name: Incompatible() if name == "reference" else engine(name))
    blocked = j.report(back)
    assert blocked["state"] == "blocked" and blocked["diff"] == [
        "validateImport_unconfirmed"
    ]
    assert not j.view()["allowedActions"] and j.stats() == delta
    j.client.post(
        "/transfers/" + back["transferId"] + "/actions",
        {"action": "commit"},
        blocked["version"],
        status=409,
    )
    with connect() as db:
        assert db.execute(
            "SELECT adapter FROM bindings WHERE eid=%s AND active", (j.eid,)
        ).fetchall() == [("deeptutor",)]


def test_unknown_fences(monkeypatch):
    j = Journey(monkeypatch)
    j.action("start")
    j.submit("Tea.", wait=False)
    lease = worker.claim()
    worker.defer(lease, park=True)
    j.client.post(
        j.path + "/transfers", {"target": "deeptutor"}, j.view()["version"], status=409
    )
    assert j.view()["pendingOperation"] == lease.op
    assert j.stats()["attempts"][0]["state"] == "submitted"


def test_undo_replacement_without_target(monkeypatch):
    j = Journey(monkeypatch, "deeptutor")
    j.action("start")
    j.action("hint")
    before = j.view()["current"]
    monkeypatch.setattr(engine("reference"), "exact", False)
    switched = j.complete(j.begin("reference"))
    assert j.view()["current"]["activity"] != before["activity"]
    back = j.move(switched, "rollback")

    def only_original(name):
        assert name == "deeptutor"
        return engine(name)

    j.complete(back, only_original)
    assert j.view()["current"] == before
    j.submit("Can I have tea, please?")
    assert j.view()["feedback"]["credit"] == []


def test_cancel_after_permission_refresh(monkeypatch):
    j = Journey(monkeypatch)
    t = j.begin("deeptutor")
    token = uid()
    with connect() as db:
        db.execute(
            "UPDATE accounts SET revision=revision+1,login_hash=%s WHERE subject_id=%s",
            (hashed(token), j.subject),
        )
    j.client = Client(token)
    j.move(j.report(t), "cancel")
    assert j.view()["allowedActions"] == ["start"]


def test_operator_recheck(monkeypatch):
    from services.courses.diagnostics import operation, reconcile

    j = Journey(monkeypatch)
    j.action("start")
    j.submit("Tea.", wait=False)
    lease = worker.claim()
    result = worker.dispatch(lease)
    assert result.state == "confirmed"
    worker.defer(lease, park=True)
    assert operation(lease.op)["state"] == "reconciling"
    assert reconcile(lease.op)
    assert worker.tick(lesson.apply)
    assert operation(lease.op)["tries"] == 2
    assert not reconcile(lease.op)
    assert len(j.stats()["attempts"]) == 1
    with connect() as db:
        db.execute("UPDATE evidence SET expires=now() WHERE op=%s", (lease.op,))
    cleanup()
    with connect() as db:
        assert db.execute(
            "SELECT payload,proof FROM evidence WHERE op=%s", (lease.op,)
        ).fetchone() == ({}, None)


def test_retry_transient_rollback(monkeypatch):
    j = Journey(monkeypatch)
    j.action("start")
    initial = j.view()["current"]
    committed = j.complete(j.begin("deeptutor"))
    back = j.move(committed, "rollback")

    def offline(_):
        raise TimeoutError()

    assert stage(offline)
    blocked = j.report(back)
    assert blocked["state"] == "blocked" and not j.view()["allowedActions"]
    retry = j.move(blocked, "rollback")
    assert retry["transferId"] == back["transferId"]
    j.complete(retry)
    assert j.view()["current"] == initial
