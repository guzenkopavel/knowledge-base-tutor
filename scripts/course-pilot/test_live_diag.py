import json
import sqlite3
from uuid import uuid4

import httpx
import pytest

import latency_diag as diag
import latency_diag_client as client


def test_billing_run_cannot_change_or_mix(tmp_path):
    path = tmp_path / "cost.sqlite"
    run, other = str(uuid4()), str(uuid4())
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE billing_window(seq INTEGER,run TEXT); CREATE TABLE dispatch(run TEXT);")
        db.execute("INSERT INTO billing_window VALUES(1,?)", (run,))
        db.execute("INSERT INTO dispatch VALUES(?)", (run,))
    diag.validate_billing_run(run, path)
    with pytest.raises(ValueError):
        diag.validate_billing_run(other, path)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO dispatch VALUES(?)", (other,))
    with pytest.raises(ValueError):
        diag.validate_billing_run(run, path)


def test_caps_and_independent_plan_identity(tmp_path, monkeypatch):
    monkeypatch.setattr(diag, "OLD", tmp_path)
    billing = str(uuid4())
    policy = dict(requests=1, microUsd=22000, perRequest=22000)
    (tmp_path / "pilot.json").write_text(json.dumps(dict(run=billing, total=10_000_000,
        memory=policy, tutor=policy, grader=policy)))
    with sqlite3.connect(tmp_path / "cost.sqlite") as db:
        db.executescript("CREATE TABLE billing_window(seq INTEGER,run TEXT); CREATE TABLE dispatch(run TEXT);")
        db.execute("INSERT INTO billing_window VALUES(1,?)", (billing,))
        db.execute("INSERT INTO dispatch VALUES(?)", (billing,))
    run = str(uuid4())
    cfg = diag.config(diag.BASELINE, run)
    assert cfg["run"] != run
    assert cfg["total"] == 10_000_000 and cfg["profiles"] == {}
    assert cfg["memory"]["requests"] == 3279 and cfg["tutor"]["requests"] == 534
    assert cfg["grader"]["requests"] == 2266
    assert 90 * 22000 == 1980000
    rows = diag.slots(run)
    assert len({r["slot"] for r in rows}) == len({r["subject"] for r in rows}) == 3
    assert [r["arm"] for r in rows] == list("BCD")
    with pytest.raises(ValueError):
        diag.config(dict(diag.BASELINE, spent=0), run)


class FakeCourses:
    def __init__(self, state="ready"):
        self.state = state
        self.messages = []
        self.started = False
        self.pending = True

    def get(self, path):
        if path.endswith("/lesson"):
            return httpx.Response(200, json={"scopeRev":"scope"})
        if self.started and self.pending:
            self.pending = False
            return httpx.Response(200, json={"version":1,"pendingOperation":"op","state":"provisioning"})
        return httpx.Response(200, json={"version":1,"state":"active","allowedActions":[] if self.started else ["start"]})

    def post(self, path, json, headers):
        assert headers["Origin"] == "http://127.0.0.1:19950"
        assert headers["X-CSRF-Token"] == "csrf"
        if path.endswith("/enrollments"):
            return httpx.Response(200, json={"enrollmentId":"e"})
        assert headers["If-Match"] == '"1"'
        if path.endswith("/actions"):
            assert json == {"action":"start"}
            self.started = True
            return httpx.Response(200, json={"state":"accepted"})
        if path.endswith("/settings"):
            return httpx.Response(200, json={"scopeRev":"scope2"})
        if path.endswith("/messages"):
            self.messages.append(json["text"])
            return httpx.Response(200, json={"messageId":str(len(self.messages)), "contentRev":1,
                "digest":"d", "text":"Reply", "memoryState":self.state})
        if path.endswith("/shown"):
            return httpx.Response(200, json={"status":"shown"})
        raise AssertionError(path)


def test_setup_requires_confirmed_exact_receipts(monkeypatch):
    monkeypatch.setattr(client.time, "sleep", lambda _: None)
    fake = FakeCourses()
    seen = []
    def committed(eid, mid):
        seen.append((eid, mid))
        return mid == "1"
    with pytest.raises(RuntimeError, match="not committed"):
        client.setup_contact(fake, "http://127.0.0.1:19950", "csrf", "english-foundations", "2", committed)
    assert fake.messages == list(client.STIMULI)
    assert seen == [("e","1"), ("e","2")]
    fake = FakeCourses("pending")
    with pytest.raises(RuntimeError):
        client.setup_contact(fake, "http://127.0.0.1:19950", "csrf", "english-foundations", "2", lambda *_: True)
    assert len(fake.messages) == 1
    fake = FakeCourses()
    with pytest.raises(RuntimeError, match="not committed"):
        client.setup_contact(fake, "http://127.0.0.1:19950", "csrf", "english-foundations", "2", lambda *_: False)
    assert len(fake.messages) == 1


def test_setup_rejects_mismatched_identity_before_side_effects(tmp_path, monkeypatch):
    monkeypatch.setattr(client, "LL", tmp_path)
    base = tmp_path / "block3"
    base.mkdir()
    run = str(uuid4())
    row = diag.slots(run)[0]
    (base / "plan.json").write_text(json.dumps({"slots":[row]}))
    monkeypatch.setattr(client, "load_env", lambda _: {"COURSES_DSN":"expected"})
    for origin, dsn, subject, arm, slot in (
        ("http://127.0.0.1:19750", "expected", row["subject"], "B", row["slot"]),
        ("http://127.0.0.1:19950", "wrong", row["subject"], "B", row["slot"]),
        ("http://127.0.0.1:19950", "expected", row["subject"], "D", row["slot"]),
        ("http://127.0.0.1:19950", "expected", str(uuid4()), "B", row["slot"]),
        ("http://127.0.0.1:19950", "expected", row["subject"], "B", str(uuid4())),
        ("http://127.0.0.1:19750", "expected", row["subject"], "A", row["slot"]),
    ):
        with pytest.raises(ValueError):
            client.run(base, origin, dsn, subject, arm, slot)
    assert list(base.iterdir()) == [base / "plan.json"]
