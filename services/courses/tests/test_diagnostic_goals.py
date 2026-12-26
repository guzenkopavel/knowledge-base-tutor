"""Diagnostic choice follows fresh authorized placements, not the active goal alone."""

import pytest

from services.courses.contracts import Failure
from services.courses.learning import (
    lesson_assessment,
    lesson_presentations,
    meeting_review,
)


def test_diagnostic_goals_are_fresh_and_scoped(monkeypatch):
    manifest = {"goals": {g: {"title": g, "criteria": [g]} for g in ("retain", "privacy", "dispatch")},
        "placements": {g: {"goal": g, "purpose": "assess", "mandatory": True,
            "assists": [], "resource": {"objectId": g}} for g in ("retain", "privacy", "dispatch")}}
    monkeypatch.setattr(lesson_assessment.assistance, "goal_for", lambda *_: "retain")
    monkeypatch.setattr(lesson_assessment, "ASSESSMENT_PLANS", {
        g: (g, "template", {g}) for g in manifest["goals"]})
    monkeypatch.setattr(lesson_assessment, "assessment_reference", lambda p: p["goal"])
    monkeypatch.setattr(lesson_assessment, "assessment_plan", lambda *_: True)
    monkeypatch.setattr(lesson_assessment.catalog, "supports", lambda *_: True)
    monkeypatch.setattr(lesson_assessment, "fresh_candidate", lambda db, actor, p: p["goal"] != "retain")
    monkeypatch.setattr(lesson_assessment, "AssessmentSources", lambda *_: lambda *_: True)
    guidance = {"eligibleGoals": [{"goalId": "privacy"}, {"goalId": "dispatch"}]}
    goals = lesson_assessment.diagnostic_goals(None, None, manifest, {}, ["input.text"], guidance)
    assert [g["goalId"] for g in goals] == ["dispatch", "privacy"]
    monkeypatch.setattr(lesson_presentations, "_row", lambda *_: {"payload": {
        "purpose": "diagnostic", "diagnosticGoals": goals, "assessment_guidance": guidance}})
    monkeypatch.setattr(meeting_review, "guidance", lambda *_: guidance)
    args = (None, None, {"id": "e"}, {"id": "b"}, manifest, "retain", "cmd")
    assert lesson_presentations._authorized_goal(*args, "privacy") == "privacy"
    with pytest.raises(Failure):
        lesson_presentations._authorized_goal(*args, "retain-not-authorized")
    monkeypatch.setattr(meeting_review, "guidance", lambda *_: {"eligibleGoals": []})
    with pytest.raises(Failure):
        lesson_presentations._authorized_goal(*args, "privacy")


def test_native_point_must_belong_to_selected_goal():
    state = {"pending_question": {"knowledge_point_id": "p"}, "map": [
        {"client_ref": "privacy", "knowledge_points": [{"id": "p"}]},
        {"client_ref": "dispatch", "knowledge_points": [{"id": "d"}]}]}
    assert lesson_assessment.native_point(state, "privacy") == "p"
    assert lesson_assessment.native_point(state, "dispatch") is None
    state["pending_question"] = {}
    state["active_point_id"] = "p"
    assert lesson_assessment.native_point(state, "privacy") is None
