"""Only a verified disagreement can be resolved by an assigned reviewer."""

from services.courses.learning import meeting_review as review
from services.courses.learning.port import Observation, Result


def test_disagreement_requires_exact_recomputed_independent_evidence(monkeypatch):
    base = Result(schemaVersion="2", scope={"app": "a", "tenant": "t", "subject": "s",
        "enrollmentId": "e"}, generation=2, stateVersion=1, editionId="ed", operationId="op",
        submissionId="sub", state="confirmed", reason="Проверено.", observations=[
            Observation(criterionId="distance", revision=1, part="distance", level="complete",
                        reason="Верно.", uncertain=False, assistance=[])])
    signal = {"binding": "b", "generation": 2, "attemptId": "at", "workRevision": 3,
              "submissionId": "sub", "questionId": "q", "pointId": "p", "correct": False,
              "result": "incorrect"}
    snapshot = {"conditions": {"binding": "b", "generation": 2, "questionId": "q",
                               "nativeVerdict": signal}, "context": {"nativePointId": "p"},
                "generation": 2, "attempt": "at", "workRevision": 3, "submission": "sub",
                "mode": "assessment", "subject": "motion.v1"}
    disputed = review._compare_native(base, snapshot).observations[0].model_dump()
    job = {"status": "review", "input": snapshot,
           "result": {"observations": [disputed]}}
    monkeypatch.setattr(review, "row", lambda *_: job)
    monkeypatch.setattr(review, "_scope", lambda *_: (None, {"subject_id": "s"}))
    from services.courses.learning import reviews

    monkeypatch.setattr(reviews, "_parts", lambda *_: [{"id": "distance", "author": "learner"}])
    monkeypatch.setattr(review, "_evaluate", lambda *_: (None, base))
    assert review.disagreement_evidence(None, "sub", "distance", disputed).level == "complete"
    assert review.disagreement_evidence(None, "sub", "distance", {**disputed, "reason": "Чужое"}) is None
    job["status"] = "queued"
    assert review.disagreement_evidence(None, "sub", "distance", disputed) is None
    job["status"] = "review"
    snapshot["attempt"], snapshot["workRevision"] = "at", 3
    snapshot["provenance"] = {"origins": {"distance": {"source": "voice_transcript"}}}
    assert review.disagreement_evidence(None, "sub", "distance", disputed) is None
    snapshot["provenance"] = {}
    monkeypatch.setattr(review, "_evaluate", lambda *_: (None, base.model_copy(update={
        "state": "requires_review", "observations": [base.observations[0].model_copy(
            update={"uncertain": True})]})))
    assert review.disagreement_evidence(None, "sub", "distance", disputed) is None
    signal["pointId"] = "other"
    assert review.disagreement_evidence(None, "sub", "distance", disputed) is None
