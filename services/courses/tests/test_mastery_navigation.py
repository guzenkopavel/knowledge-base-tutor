"""Real native SDK after a portable submission, with a scripted model."""
# ruff: noqa: F811 - imported pytest fixture
import json
from dataclasses import replace

import pytest

from services.courses.engine.deeptutor import mastery
from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.learning.portable_mastery import PortableProvider
from services.courses.tests.test_mastery_transport import native, quiz  # noqa: F401


def test_unmapped_diagnostic_goal_does_not_poison_native_journal(native):
    adapter, server, point, _, _ = native
    path = adapter.root / mastery._digest("binding") / "journal.json"
    before = json.loads(path.read_text())
    with pytest.raises(mastery.MasteryRejected, match="diagnostic_goal_mismatch"):
        adapter.turn("binding", command_id="invalid", content="Проверка.", diagnostic=True,
                     diagnostic_goals=[{"goalId": "foreign", "title": "Другая цель"}])
    after = json.loads(path.read_text())
    assert after["commands"] == before["commands"]
    assert after.get("current_command") == before.get("current_command")
    quiz(server, point)
    result = adapter.turn("binding", command_id="legacy", content="Дай задачу.")
    assert result["status"] == "ready" and result["state"]["pending_question"]


def test_navigation_rejects_changed_prerequisites_and_ambiguous_mapping():
    from services.courses.engine.deeptutor.navigation import eligible_points

    topic = {"map": {"modules": [{"knowledge_points": [
        {"id": "p1", "name": "First", "prerequisite_ids": []},
        {"id": "p2", "name": "Next", "prerequisite_ids": ["p1"]}]}]}}
    refs = {"p1": {"client_ref": "first"}, "p2": {"client_ref": "next"}}
    guidance = {"confirmedGoals": ["first"], "confirmedCriteria": ["a"], "openCriteria": [],
                "eligibleGoals": [{"goalId": "first", "criteria": ["a"], "prerequisites": []},
                                  {"goalId": "next", "criteria": ["a"], "prerequisites": ["first"]}]}
    assert set(eligible_points(guidance, topic, refs)) == {"p1", "p2"}
    with pytest.raises(GuardDenied):
        eligible_points({**guidance, "confirmedGoals": []}, topic, refs)
    with pytest.raises(GuardDenied):
        eligible_points(guidance, topic, {**refs, "p2": {"client_ref": "first"}})
    assert not eligible_points(guidance, topic, {"p1": {"client_ref": None}})


def test_portable_evidence_authorizes_explicit_next_goal(native, monkeypatch):
    adapter, _, _, _, topic = native
    monkeypatch.setenv("COURSES_PILOT", "1")
    monkeypatch.setenv("COURSES_SERVER_A", "isolated-test-secret")
    adapter.guard = replace(adapter.guard, scope=("a", "tenant", "learner"))
    from scripts.learning_lab.programs import mastery_programs

    manifest = mastery_programs()["physics-intro"]
    topic = {**topic, "objectives": [
        {"id": k, "title": manifest["goals"][k]["title"],
         "prerequisite_ids": manifest["goals"][k]["prerequisites"]}
        for k in ("observe", "measure", "journey")]}
    calls = []

    def broker(_binding, op, args):
        calls.append((op, args))
        if op == "options":
            if args["goal"] == "Current lesson":
                return {"status": "available", "goal": "observe", "contextVersion": "initial", "options": []}
            assert args["goal"] == "journey"
            return {"status": "available", "goal": "journey", "contextVersion": "v1", "options": [
                {"id": "option", "requestKey": "key", "operation": "physics.ruler@1", "mode": "assessment"}]}
        if op == "present":
            assert args["goal"] == "journey"
            return {"status": "queued", "id": "presentation"}
        if op == "assessment_question":
            assert args == {"goal": "journey"}
            return {"status": "authorized", "id": "presentation", "revision": 1}
        if op == "question":
            assert args == {"presentationId": "presentation", "goal": "journey", "revision": 1}
            return {"status": "queued", "id": "presentation"}
        raise AssertionError(op)

    adapter.guard = replace(adapter.guard, lesson_tools=broker)
    adapter.create("source", topic)
    folder = adapter.root / mastery._digest("source")
    journal = json.loads((folder / "journal.json").read_text())
    refs = journal["native_refs"]
    point = next(p for p, r in refs.items() if r["client_ref"] == "observe")
    server = mastery._LIVE[str(folder)][1][2]
    quiz(server, point)
    first = adapter.turn("source", command_id="initial", content="Предложи задание.")
    exported = adapter.export_state("source")
    qid = first["state"]["pending_question"]["question_id"]
    criteria = sorted(manifest["steps"]["diagnostic"]["criteria"])
    link = {"native_question_id": qid, "point_id": exported["active_point_id"], "goal_id": "observe",
            "review_step": "diagnostic", "placement_id": "diagnostic-prompt", "variant_id": "start-ruler",
            "variant_revision": 1, "criteria": criteria,
            "criterion_revisions": {k: manifest["criteria"][k]["criterion"]["revision"] for k in criteria}}
    portable = PortableProvider(adapter.root, guard=adapter.guard, manifest=manifest, links={qid: link})
    portable.import_state("portable", topic, exported, command_id="move")
    portable.turn("portable", command_id="answer", content="", mastery_answer={"question_id": qid, "text": "ответ"})
    delta = portable.export_state("portable")
    adapter.import_state("returned", topic, delta, command_id="return")
    returned = adapter.root / mastery._digest("returned")
    server = mastery._LIVE[str(returned)][1][2]
    goal_point = next(p for p, r in refs.items() if r["client_ref"] == "journey")
    names = ["mcp_persea_lesson_options", "mcp_persea_lesson_present"]
    phases = []

    def route(_request, tools):
        if server.planned:
            return
        if not phases and names[0] in tools:
            phases.append("options")
            server.planned = (names[0], {"goal": "journey"})
        elif phases == ["options"] and calls and calls[-1][0] == "options":
            phases.append("present")
            server.planned = (names[1], {"optionId": "assessment1"})
        elif phases == ["options", "present"] and calls[-1][0] == "present":
            phases.append("quiz")
            server.planned = ("mastery_quiz", {"knowledge_point_id": goal_point, "presentation_id": "object1",
                "question_type": "short", "question": "Каков полный путь?", "expected_answer": "ответ"})

    server.on_tool_request = route
    server.planned = ("load_tools", {"names": names})
    guidance = {"revision": "a" * 64, "confirmedGoals": ["observe"], "confirmedCriteria": ["stop", "distance"],
                "openCriteria": [], "repeatRecommendations": [], "eligibleGoals": [
                    {"goalId": "journey", "criteria": ["stop", "distance"], "prerequisites": ["observe"]}]}
    result = adapter.turn("returned", command_id="next", content="Продолжим занятие.", assessment_guidance=guidance)
    assert result["status"] == "ready", (result["status"], phases, [op for op, _ in calls], server.planned)
    assert result["state"]["pending_question"]["presentation_id"] == "presentation"
    assert phases == ["options", "present", "quiz"]
    assert [op for op, _ in calls] == ["options", "options", "options", "present", "assessment_question", "question"]
    # Native mastery was never manufactured from portable evidence.
    assert len(result["state"]["attempts"]) == 1
    with pytest.raises(GuardDenied):
        from services.courses.engine.deeptutor.navigation import eligible_points
        eligible_points({**guidance, "confirmedGoals": []}, {"map": {"modules": []}}, refs)
