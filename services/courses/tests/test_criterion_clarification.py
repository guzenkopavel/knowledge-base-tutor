from copy import deepcopy

import pytest

from services.courses.learning import appsec, reviews
from services.courses.learning import meeting_review as review
from services.courses.learning.contracts import Appeal, Review
from services.courses.tests.test_appsec_learning import command


def setup_source(monkeypatch):
    prior = {"criterionId": "authorship", "revision": 1, "part": "criterion:authorship",
             "level": "unobserved", "uncertain": True, "assistance": [], "reason": "Уточнить."}
    snapshot = {"mode": "assessment", "subject": "appsec.v1", "attempt": "attempt",
                "workRevision": 2, "conditions": {"nativeVerdict": {"result": "partial"}},
                "parts": {"criterion:authorship": "Исходная строка", "criterion:visibility": "Другая строка"},
                "provenance": {}}
    job = {"status": "review", "input": snapshot, "result": {"observations": [prior]}}
    monkeypatch.setattr(review, "row", lambda *_: job)
    monkeypatch.setattr(review, "_scope", lambda *_: (None, {"subject_id": "learner"}))
    monkeypatch.setattr(review, "_answers", lambda *_: ({"authorship": "criterion:authorship"}, {}))
    monkeypatch.setattr(reviews, "_parts", lambda *_: [{"id": "criterion:authorship", "author": "learner"}])
    return prior, snapshot, job


def test_clarification_is_separate_and_only_target_is_evaluated(monkeypatch):
    prior, snapshot, _ = setup_source(monkeypatch)
    original = deepcopy(snapshot)
    def evaluate(_actor, _enrollment, job):
        amended = job["input"]
        assert "nativeVerdict" not in amended["conditions"]
        assert amended["parts"]["criterion:visibility"] == "Другая строка"
        text = amended["parts"]["criterion:authorship"]
        case = {"variantId": "report", "revision": 1, "owner": "Ольга", "other": "Максим", "evaluationRef": "rubric"}
        result = appsec.evaluate(command({"authorship": text}, "report", ["authorship"]), case)
        return None, result.model_copy(update={"observations": [result.observations[0].model_copy(
            update={"part": "criterion:authorship"})]})
    monkeypatch.setattr(review, "_evaluate", evaluate)
    evidence = {"text": "Отложенное действие принадлежит Ольге.", "confirmed": True, "author": "learner"}
    assert review.clarification_evidence(None, "submission", "authorship", prior, evidence).level == "complete"
    assert snapshot == original
    for bad in (evidence | {"author": "other"}, evidence | {"confirmed": False},
                evidence | {"text": "Не знаю"}, evidence | {"text": ""}):
        assert review.clarification_evidence(None, "submission", "authorship", prior, bad) is None


@pytest.mark.parametrize("change", ["assistance", "late", "uncertain", "origin", "teacher", "foreign"])
def test_clarification_cannot_repair_unknown_delivery_or_foreign_work(monkeypatch, change):
    prior, snapshot, job = setup_source(monkeypatch)
    if change == "assistance":
        prior["assistance"] = ["hint"]
    elif change == "late":
        snapshot["lateEvidence"] = [{"criterion": "authorship", "kind": "uncertain"}]
    elif change == "uncertain":
        snapshot["conditions"]["uncertainAssistance"] = ["authorship"]
    elif change == "origin":
        snapshot["provenance"] = {"origins": {"criterion:authorship": {"source": "voice"}}}
    elif change == "teacher":
        monkeypatch.setattr(reviews, "_parts", lambda *_: [{"id": "criterion:authorship", "author": "teacher"}])
    else:
        job["result"]["observations"] = [prior | {"part": "other"}]
    assert review.clarification_source(None, "submission", "authorship", prior) is None


def test_only_learner_appeal_accepts_explicit_confirmation():
    data = {"submissionId": "s", "decisionRevision": 1, "criterionId": "authorship", "reason": "Прошу сверить"}
    assert Appeal(**data, clarification={"text": "Уточнение", "confirmed": True}).clarification
    with pytest.raises(ValueError):
        Appeal(**data, clarification={"text": "Уточнение", "confirmed": False})
    with pytest.raises(ValueError):
        Review(**data, resolution="uphold", clarification={"text": "Уточнение", "confirmed": True})
