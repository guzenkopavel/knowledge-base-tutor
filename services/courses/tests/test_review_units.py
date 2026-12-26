"""The answer form, not a client assertion, supplies a printed unit."""

from fractions import Fraction

import pytest

from scripts.learning_lab import dt4_programs, programs
from services.courses.learning import meeting_review, motion


def test_issued_unit_and_unlabelled_number_remain_distinct():
    editions = {m["edition"]: m for m in dt4_programs.editions()}
    for edition in ("physics-9-new-F4-1-dt2-dt4", "physics-9-new-F2-1-dt2-dt4"):
        assert editions[edition]["steps"]["diagnostic"]["variant"] == {
            "id": "F1-graph", "revision": 1}
    assert motion.model(programs.variants()["F1-graph"]["points"])["mean-speed"] == Fraction(5, 3)
    snapshot = {
        "criteria": {"mean-speed": 1}, "subject": "motion.v1",
        "variant": "F1-graph", "variantRevision": 1,
        "context": {"answerForm": {"revision": 1, "edition": "physics-9-new-F4-1-dt2-dt4",
                                  "units": {"mean-speed": "м/с"}}},
        "conditions": {"criterionParts": {"mean-speed": "criterion:mean-speed"}},
        "parts": {"criterion:mean-speed": "1,67"},
    }
    _, labelled = meeting_review._answers(snapshot)
    expected = {"mean-speed": Fraction(5, 3)}
    assert motion.score("mean-speed", labelled["mean-speed"], expected, 2)[0] == "complete"
    assert snapshot["parts"]["criterion:mean-speed"] == "1,67"
    unlabelled = {**snapshot, "context": {"answerForm": {
        "revision": 1, "edition": "physics-9-new-F2-1-dt2-dt4", "units": {}}}}
    _, answers = meeting_review._answers(unlabelled)
    assert motion.score("mean-speed", answers["mean-speed"], expected, 2)[0] == "partial"
    forged = {**unlabelled, "context": {"answerForm": {
        **unlabelled["context"]["answerForm"], "units": {"mean-speed": "м/с"}}}}
    with pytest.raises(ValueError):
        meeting_review._answers(forged)
    with pytest.raises(ValueError):
        motion.issued_units(snapshot["context"], "F1-graph", 1, "motion.v1",
                            "physics-9-new-F2-1-dt2-dt4")
    explicit = {**snapshot, "parts": {"criterion:mean-speed": "1,67 м"}}
    _, answers = meeting_review._answers(explicit)
    assert motion.score("mean-speed", answers["mean-speed"], expected, 2)[0] == "partial"
