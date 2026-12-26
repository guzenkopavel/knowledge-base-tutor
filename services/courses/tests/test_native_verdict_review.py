"""A teacher's overall verdict is evidence of disagreement, never a grade."""

from services.courses.learning.meeting_review import _compare_native, _native_verdict
from services.courses.learning.port import Observation, Result


def test_native_verdict_is_bound_and_cannot_award_credit():
    result = Result(schemaVersion="2", scope={"app": "a", "tenant": "t", "subject": "s",
        "enrollmentId": "e"}, generation=2, stateVersion=0, editionId="ed", operationId="op",
        submissionId="sub", state="confirmed", reason="Проверено.", observations=[
            Observation(criterionId=k, revision=1, part=k, level="complete", reason="Верно.",
                        uncertain=False, assistance=[]) for k in ("stop", "distance")])
    signal = {"binding": "b", "generation": 2, "attemptId": "at", "workRevision": 3,
              "submissionId": "sub", "questionId": "q", "pointId": "p", "correct": False}
    snapshot = {"conditions": {"binding": "b", "generation": 2, "questionId": "q", "nativeVerdict": signal},
                "context": {"nativePointId": "p"},
                "generation": 2, "attempt": "at", "workRevision": 3, "submission": "sub"}
    assert _native_verdict(snapshot) == "incorrect"
    disputed = _compare_native(result, snapshot)
    assert disputed.state == "requires_review" and all(o.uncertain for o in disputed.observations)
    assert result.state == "confirmed"
    signal["correct"] = True
    assert _compare_native(result, snapshot) == result
    signal["submissionId"] = "other"
    assert _compare_native(result, snapshot).state == "requires_review"
    signal["submissionId"] = "sub"
    signal["pointId"] = "other"
    assert _native_verdict(snapshot) is None
    assert _compare_native(result, snapshot).state == "requires_review"
    signal["pointId"] = "p"
    signal["correct"] = False
    signal["result"] = "partial"
    assert _native_verdict(snapshot) == "partial"
    assert _compare_native(result, snapshot).state == "requires_review"
    signal["result"] = "correct"
    assert _native_verdict(snapshot) is None
    signal.pop("result")
    signal["correct"] = True
    partial = result.model_copy(update={"observations": [result.observations[0],
        result.observations[1].model_copy(update={"level": "partial"})]})
    compared = _compare_native(partial, snapshot)
    assert not compared.observations[0].uncertain and compared.observations[1].uncertain
    snapshot["conditions"].pop("nativeVerdict")
    assert _compare_native(partial, snapshot) == partial
