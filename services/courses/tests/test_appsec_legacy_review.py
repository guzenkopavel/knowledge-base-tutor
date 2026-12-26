"""An explicit review can recheck a narrow legacy parser miss."""

from services.courses.learning import meeting_review as review
from services.courses.learning import reviews
from services.courses.learning.port import Observation, Result


def test_legacy_appsec_review_requires_pinned_independent_evidence(monkeypatch):
    observation = Observation(criterionId="authorship", revision=1, part="criterion:authorship",
                              level="complete", reason="Указан владелец действия.",
                              uncertain=False, assistance=[])
    base = Result(schemaVersion="2", scope={"app": "a", "tenant": "t", "subject": "s",
        "enrollmentId": "e"}, generation=2, stateVersion=1, editionId="ed", operationId="op",
        submissionId="sub", state="confirmed", reason="Проверено.", observations=[observation])
    signal = {"binding": "b", "generation": 2, "attemptId": "at", "workRevision": 3,
              "submissionId": "sub", "questionId": "q", "pointId": "p", "correct": False,
              "result": "partial"}
    snapshot = {"conditions": {"binding": "b", "generation": 2, "questionId": "q",
                               "nativeVerdict": signal}, "context": {"nativePointId": "p"},
                "generation": 2, "attempt": "at", "workRevision": 3, "submission": "sub",
                "mode": "assessment", "subject": "appsec.v1"}
    prior = observation.model_dump() | {"level": "unobserved", "uncertain": True,
        "reason": "Чьё действие будет записано при отправке?"}
    job = {"status": "review", "input": snapshot, "result": {"observations": [prior]}}
    monkeypatch.setattr(review, "row", lambda *_: job)
    monkeypatch.setattr(review, "_scope", lambda *_: (None, {"subject_id": "s"}))
    monkeypatch.setattr(reviews, "_parts", lambda *_: [{"id": "criterion:authorship", "author": "learner"}])
    monkeypatch.setattr(review, "_evaluate", lambda *_: (None, base))
    assert review.disagreement_evidence(None, "sub", "authorship", prior).level == "complete"
    assert review.disagreement_evidence(None, "sub", "authorship", prior | {"reason": "Иная причина"}) is None
    coded = prior | {"reasonCode": "appsec.v1:authorship-unresolved", "reason": "Localized text"}
    job["result"]["observations"] = [coded]
    assert review.disagreement_evidence(None, "sub", "authorship", coded).level == "complete"
    wrong = coded | {"reasonCode": "appsec.v1:visibility-unresolved"}
    assert review.disagreement_evidence(None, "sub", "authorship", wrong) is None
    job["result"]["observations"] = [prior]
    snapshot["conditions"]["uncertainAssistance"] = ["authorship"]
    assert review.disagreement_evidence(None, "sub", "authorship", prior) is None
    snapshot["conditions"]["uncertainAssistance"] = []
    snapshot["provenance"] = {"origins": {"criterion:authorship": {"source": "voice_transcript"}}}
    assert review.disagreement_evidence(None, "sub", "authorship", prior) is None
    snapshot["provenance"] = {}
    monkeypatch.setattr(reviews, "_parts", lambda *_: [{"id": "criterion:authorship", "author": "teacher"}])
    assert review.disagreement_evidence(None, "sub", "authorship", prior) is None
