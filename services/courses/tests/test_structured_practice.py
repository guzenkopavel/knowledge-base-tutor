"""Converted practice retains the issued fields only with current consent."""

from services.courses.contracts import Failure
from services.courses.learning import mastery, training_consent


def test_structured_fields_require_current_practice_consent(monkeypatch):
    binding, actor = {"id": "binding"}, object()
    assessment = {"mode": "assessment", "context": {}}
    practice = {"mode": "training", "context": {"previousMode": "assessment"}}
    assert mastery._structured_answers(None, actor, binding, assessment)
    assert not mastery._structured_answers(None, actor, binding, {"mode": "training", "context": {}})

    def allowed(db, who, b, attempt):
        assert who is actor and b is binding and attempt is practice
        return True

    monkeypatch.setattr(training_consent, "allowed", allowed)
    assert mastery._structured_answers(None, actor, binding, practice)
    monkeypatch.setattr(training_consent, "allowed", lambda *_: False)
    assert not mastery._structured_answers(None, actor, binding, practice)

    def stale(*_):
        raise Failure(409, "conflict")

    monkeypatch.setattr(training_consent, "allowed", stale)
    assert not mastery._structured_answers(None, actor, binding, practice)
    assert not mastery._structured_answers(None, actor, binding, {"mode": "training", "context": {"previousMode": "training"}})
