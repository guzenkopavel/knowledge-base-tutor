"""Delivery provenance never establishes criterion credit."""

from types import SimpleNamespace

from services.courses.learning import assistance, meeting_review, work
from services.courses.storage import digest


class RecordingDB:
    def __init__(self):
        self.calls = []

    def execute(self, *args):
        self.calls.append(args)


def test_delivery_source_is_idempotent_and_does_not_mark_assistance():
    db = RecordingDB()
    attempt = {"id": "attempt", "context": {"uncertainAssistance": ["visibility"]}, "assistance": {}}
    source = {"channel": "web", "delivery": "delivery", "sequence": 0,
              "fragment": "fragment", "command": "help-command", "from": 0, "to": 12}
    work.assistance_source(db, attempt, source)
    work.assistance_source(db, attempt, source)
    assert len(db.calls) == 1
    assert attempt["context"]["assistanceSources"] == [source]
    assert attempt["context"]["uncertainAssistance"] == ["visibility"]
    assert attempt["assistance"] == {}


def test_source_limit_keeps_existing_evidence_without_blocking_delivery():
    db = RecordingDB()
    sources = [{"delivery": str(n)} for n in range(256)]
    attempt = {"id": "attempt", "context": {"assistanceSources": sources}}
    work.assistance_source(db, attempt, {"delivery": "new"})
    assert not db.calls
    assert attempt["context"]["assistanceSources"] == sources


def test_late_voice_keeps_original_help_source_without_confirming_a_criterion(monkeypatch):
    db = RecordingDB()
    db.execute = lambda *args: (db.calls.append(args) or SimpleNamespace(rowcount=1))
    text = "Подсказка по превью."
    scope = {"version": 2, "generation": 1}
    output = {"call_id": "call", "request_id": "request", "last_seq": 3,
              "delivery_id": "delivery", "scope": scope, "span_end": len(text), "terminal": True,
              "termination": None, "projection_snapshot": {"fragmentId": "fragment", "actionId": "old",
              "from": 0, "length": len(text), "text": text},
              "content_rev": digest(["enrollment", 2, 1, "delivery", text])}
    submission = {"id": "submission", "attempt": "attempt", "criteria": {"visibility": 1, "retention": 1},
                  "context": {}, "evaluation_ref": "placement", "app_id": "app", "tenant_id": "tenant",
                  "subject_id": "learner", "operation": "operation", "created": "time",
                  "conditions": {"generation": 1, "accountRevision": 1, "helpSources": {"fragment": "help"}}}
    monkeypatch.setattr(meeting_review, "row", lambda *_: {"enrollment": "enrollment", "account_revision": 1,
                                                         "generation": 1})
    monkeypatch.setattr(meeting_review, "rows", lambda _db, sql, params:
                        ([submission] if params[-1] == "old" else []) if "FROM learning_submissions" in sql
                        else [output])
    monkeypatch.setattr(meeting_review, "authorize", lambda *_: SimpleNamespace(owner=("app", "tenant", "learner")))
    monkeypatch.setattr(meeting_review, "require", lambda *_: None)
    monkeypatch.setattr(assistance, "possible", lambda *_: {"visibility", "retention"})
    monkeypatch.setattr(assistance, "spans", lambda *_, **__: None)
    jobs = []
    monkeypatch.setattr(meeting_review, "enqueue", lambda *args: jobs.append(args))
    meeting_review.reconcile(db, "original-binding", "old")
    from psycopg.types.json import Jsonb

    evidence = [args[1][-1].obj for args in db.calls if isinstance(args[1][-1], Jsonb)]
    assert len(evidence) == 2 and all(e["kind"] == "uncertain" for e in evidence)
    assert all(e["helpCommand"] == "help" for e in evidence)
    assert len(jobs) == 1
    db.calls.clear()
    meeting_review.reconcile(db, "original-binding", "different-action")
    assert not db.calls
