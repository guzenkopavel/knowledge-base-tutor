"""Goal navigation uses whole-work evidence and a fresh command grant."""

from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace as NS

import pytest

from services.courses.contracts import Failure
from services.courses.learning import lesson_presentations, meeting_review, progress


def test_guidance_uses_whole_goal_and_respects_prerequisites(monkeypatch):
    def skill(cid, confirmed):
        return NS(criterionId=cid, confirmed=confirmed, mandatory=True, independent=True,
                  action=cid, history=[])

    def goal(skills, confirmed, evidence="combined"):
        return NS(criteria=skills, confirmed=confirmed, evidence=evidence)

    manifest = {
        "criteria": {c: {"mandatory": True} for c in ("a", "b", "c", "d")},
        "goals": {
            "first": {"criteria": ["a"], "prerequisites": []},
            "joint": {"criteria": ["a", "b"], "prerequisites": [], "evidence": "single-work"},
            "next": {"criteria": ["c"], "prerequisites": ["joint"]},
            "ready": {"criteria": ["d"], "prerequisites": ["first"]},
        },
        "placements": {
            g: {"goal": g, "purpose": "assess", "mandatory": True, "assists": [],
                "resource": {"objectId": "pilot-f1-assess"}}
            for g in ("first", "joint", "next", "ready")
        },
    }
    record = NS(manifest=manifest, enrollment={"edition_id": "edition"})
    monkeypatch.setattr(progress, "_read", lambda *_: {"e": record})
    monkeypatch.setattr(progress, "_sources", lambda *_: [(NS(rows=[
        {"observation": "o", "revision": 1, "status": "current"}]), None)])
    monkeypatch.setattr(progress, "score", lambda *_: [
        goal([skill("a", True)], True),
        goal([skill("a", True), skill("b", True)], False, "single-work"),
        goal([skill("c", False)], False),
        goal([skill("d", False)], False),
    ])
    guidance = meeting_review.guidance(None, NS(owner=("app", "tenant", "user")), "e")
    assert guidance["confirmedGoals"] == ["first"]
    assert {g["goalId"] for g in guidance["eligibleGoals"]} == {"first", "joint", "ready"}
    assert "a" not in guidance["confirmedCriteria"]
    assert {c["criterionId"] for c in guidance["openCriteria"]} == {"a", "b", "c", "d"}


def test_requested_goal_requires_current_command_guidance(monkeypatch):
    guidance = {"eligibleGoals": [{"goalId": "next"}]}
    monkeypatch.setattr(lesson_presentations, "_row", lambda *_: {
        "payload": {"assessment_guidance": guidance}})
    monkeypatch.setattr(meeting_review, "guidance", lambda *_: guidance)
    args = (None, None, {"id": "e"}, {"id": "b"}, {"goals": {"current": {}, "next": {}}}, "current", "cmd")
    assert lesson_presentations._authorized_goal(*args, "next") == "next"
    with pytest.raises(Failure):
        lesson_presentations._authorized_goal(*args, "other")
    monkeypatch.setattr(meeting_review, "guidance", lambda *_: {"eligibleGoals": []})
    with pytest.raises(Failure):
        lesson_presentations._authorized_goal(*args, "next")


@pytest.mark.parametrize("course", ["physics-intro", "physics-9", "mobile-appsec"])
def test_optional_criteria_do_not_break_native_guidance(monkeypatch, course):
    from scripts.learning_lab.programs import mastery_programs
    from services.courses.engine.deeptutor.mastery import _assessment_guidance

    manifest = deepcopy(mastery_programs()[course])
    first = next(iter(manifest["criteria"]))
    manifest["criteria"][first]["mandatory"] = False
    record = progress.RecordSet({"edition_id": "edition"}, manifest, [], 0, {})
    scores = progress.score(manifest, [], datetime.now(UTC))
    monkeypatch.setattr(progress, "_read", lambda *_: {"e": record})
    monkeypatch.setattr(progress, "_sources", lambda *_: [(NS(rows=[
        {"observation": "o", "revision": 1, "status": "current"}]), None)])
    monkeypatch.setattr(progress, "score", lambda *_: scores)
    guidance = meeting_review.guidance(None, NS(owner=("app", "tenant", "user")), "e")
    assert all(first not in g["criteria"] for g in guidance["eligibleGoals"])
    assert _assessment_guidance(guidance) == guidance
