import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from services.courses.engine.deeptutor import mastery_gateway as gateway
from services.courses.engine.deeptutor import tool_gate


def test_native_confirmation_requires_exact_path_question_and_point():
    from services.courses.engine.deeptutor.mastery import _confirmed_question_scope

    topic = {"path_id": "path", "next": {"knowledge_point_id": "point",
             "pending_question": {"question_id": "question"}}}
    assert _confirmed_question_scope(topic, "path", "question", "point", {"point"})
    assert not _confirmed_question_scope(topic, "other", "question", "point", {"point"})
    assert not _confirmed_question_scope(topic, "path", "other", "point", {"point"})
    assert not _confirmed_question_scope(topic, "path", "question", "other", {"point", "other"})
    assert not _confirmed_question_scope(topic, "path", "question", "point", set())


def test_status_after_grade_requires_a_verified_submission():
    guard = SimpleNamespace(tools={"mastery_status", "mastery_quiz"}, check=lambda *_: None)
    server = SimpleNamespace(lesson_guard=guard, lesson_mode="study", lesson_operation="reply",
        lesson_binding="binding", lesson_path_id="path", lesson_session_id="session", lesson_turn_id="turn",
        lesson_scope_check=lambda: False, lesson_status_scope_check=lambda: True)
    args = {"_mastery_path_id": "path", "_session_id": "session", "_turn_id": "turn"}
    assert tool_gate.authorize_tool(server, {"name": "mastery_status", "args": args})
    assert not tool_gate.authorize_tool(server, {"name": "mastery_quiz", "args": args})
    server.lesson_status_scope_check = lambda: False
    assert not tool_gate.authorize_tool(server, {"name": "mastery_status", "args": args})


@pytest.mark.parametrize(("long_history", "task"), [(False, "motion"), (True, "appsec"), (True, "f9")])
def test_real_sdk_explicit_goal_then_present_then_quiz(tmp_path, monkeypatch, long_history, task):
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor import mastery

    calls = []
    broker_calls = []
    if task == "appsec":
        from services.courses.learning.tool_sources import ASSESSMENT_REVIEWED

        material = {"kind": "case.events", "data": ASSESSMENT_REVIEWED["A-17"][1], "fields": [
            {"id": "visibility", "title": "Определить видимость превью", "unit": None}]}
        quiz = {"field_questions": {"visibility": {"question": "Что увидит второй пользователь?"}},
                "criterion_answers": {"visibility": "Превью зависит от разрешений второго пользователя."},
                "question_type": "open"}
    elif task == "f9":
        from scripts.learning_lab.pilot_f9 import edition
        from services.courses.learning.tool_sources import ASSESSMENT_REVIEWED

        manifest = edition("F2")
        fields = [{"id": k, "title": manifest["criteria"][k]["action"], "unit": None,
                   **({"scope": {"kind": "stops"}} if k == "stop" else
                      {"scope": {"kind": "full"}} if k in {"distance", "displacement", "mean-speed"} else {})}
                  for k in manifest["steps"]["transfer"]["criteria"]]
        material = {"kind": "motion.linear", "data": ASSESSMENT_REVIEWED["F2-graph"][1], "fields": fields}
        text = {"stop": "Когда тело стояло?", "distance": "Какой путь за всё время?",
                "velocity": "Каковы проекции скорости на каждом участке?",
                "displacement": "Каково перемещение за всё время?", "justification": "Как ты рассуждал?",
                "mean-speed": "Какова средняя скорость за всё время?"}
        quiz = {"field_questions": {f["id"]: {"question": text[f["id"]],
            "scope": f.get("scope", {}).get("kind", "unspecified")} for f in fields}, "question_type": "open"}
    else:
        material = {"kind": "motion.linear", "data": {"kind": "motion.linear",
            "units": ["s", "m"], "t": [0, 2], "x": [0, 1]},
            "fields": [{"id": "stop", "title": "Остановка", "unit": "с"}]}
        quiz = {"field_questions": {"stop": {"question": "Когда тело остановилось?"}}, "question_type": "open"}

    if long_history:
        original_decision = gateway._decision_request

        def extended_decision(body, *args, pinned=(), **kwargs):
            # Exercise the real SDK's system and injected context with a
            # long, synthetic AppSec conversation and paired tool results.
            history = []
            for i in range(40):
                history.extend([
                    {"role": "user", "content": f"Ранее {i}: проверить условия доступа."},
                    {"role": "assistant", "content": "Обсудим разрешения и ограничения."},
                    {"role": "assistant", "content": None, "tool_calls": [{"id": f"old-{i}",
                        "type": "function", "function": {"name": "mastery_status", "arguments": "{}"}}]},
                    {"role": "tool", "tool_call_id": f"old-{i}", "content": "данные " * 150},
                ])
            extended = {**body, "messages": [body["messages"][0], *history, *body["messages"][1:]]}
            assert len(json.dumps(extended, ensure_ascii=False).encode()) > 84000
            shifted = {i + len(history) if i >= 1 else i for i in pinned}
            wire = original_decision(extended, *args, pinned=shifted, **kwargs)
            assert len(json.dumps(wire["messages"], ensure_ascii=False).encode()) <= gateway._DECISION_MESSAGE_BYTES
            assert any(m.get("content") == "Ранее 39: проверить условия доступа." for m in wire["messages"])
            for i, message in enumerate(wire["messages"]):
                if message.get("tool_calls"):
                    assert wire["messages"][i + 1]["tool_call_id"] == message["tool_calls"][0]["id"]
            return wire

        monkeypatch.setattr(gateway, "_decision_request", extended_decision)

    def broker(_binding, operation, args):
        broker_calls.append(operation)
        if operation == "options":
            return {"status": "ready", "goal": args["goal"], "contextVersion": "v", "options": [
                    {"id": "option", "mode": "assessment", "operation": "physics.compare@1", "requestKey": "key"}]}
        if operation == "present":
            return {"status": "queued", "id": "presentation"}
        if operation == "assessment_context":
            return {"status": "authorized", "id": "presentation", "revision": 1,
                    "context": material}
        if operation == "assessment_question":
            return {"status": "authorized", "id": "presentation", "revision": 1}
        if operation == "question":
            return {"status": "queued", "id": "presentation"}
        raise AssertionError(operation)

    async def infer(_guard, _binding, body):
        branches = body["response_format"]["json_schema"]["schema"]["oneOf"]
        names = {b["properties"]["name"]["enum"][0] for b in branches}
        if "mcp_persea_lesson_options" in names:
            schema = next(b["properties"]["arguments"] for b in branches
                          if b["properties"]["name"]["enum"] == ["mcp_persea_lesson_options"])
            assert schema["properties"]["goal"]["enum"] == ["first", "second"]
            name, args = "mcp_persea_lesson_options", {"goal": "second"}
        elif "mcp_persea_lesson_present" in names:
            name, args = "mcp_persea_lesson_present", {"optionId": "assessment1"}
        else:
            assert "mastery_quiz" in names
            name, args = "mastery_quiz", quiz
        calls.append(name)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps({"name": name, "arguments": args})}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}})

    monkeypatch.setattr(gateway, "_infer", infer)
    adapter = mastery.MasteryAdapter(tmp_path, guard=replace(synthetic_guard(), lesson_tools=broker))
    try:
        adapter.create("binding", {"title": "Ф6", "objectives": [
            {"id": "first", "title": "Первое"}, {"id": "second", "title": "Второе"}]})
        result = adapter.turn("binding", command_id="diagnostic", content="Проверь вторую цель.",
            diagnostic=True, diagnostic_goals=[{"goalId": "first", "title": "Первое"},
                                               {"goalId": "second", "title": "Второе"}])
        assert result["status"] == "ready"
        assert result["state"]["pending_question"]["presentation_id"] == "presentation"
        assert calls == ["mcp_persea_lesson_options", "mcp_persea_lesson_present", "mastery_quiz"]
        assert broker_calls[-2:] == ["assessment_question", "question"]
    finally:
        for key in list(mastery._LIVE):
            mastery._close(key)


def test_explicit_goal_discovery_present_quiz_and_empty_result(monkeypatch):
    names = ("mcp_persea_lesson_options", "mcp_persea_lesson_present", "mastery_quiz",
             "ask_user", "mastery_status")
    tools = [{"function": {"name": n, "parameters": {"type": "object", "properties": {}}}}
             for n in names]
    server = SimpleNamespace(lesson_operation="one", lesson_turn_id="turn", lesson_diagnostic=True,
        lesson_diagnostic_goals={"privacy": {"title": "Видимость"}, "retain": {"title": "Сохранность"}},
        lesson_refs={"view1": {"type": "view", "mode": "assessment", "contextVersion": "old"}})

    def offered():
        selected, structured = gateway._diagnostic_tools(server, tools)
        assert structured
        return {t["function"]["name"] for t in selected}

    assert offered() == {names[0], "ask_user", "mastery_status"}
    projected = gateway._diagnostic_goal_schema([{"function": {"name": names[0],
        "parameters": {"type": "object", "properties": {}}}}], server.lesson_diagnostic_goals)
    schema = projected[0]["function"]["parameters"]
    assert schema["properties"]["goal"]["enum"] == ["privacy", "retain"]
    assert schema["required"] == ["goal"]
    wire = gateway._decision_request({"messages": [{"role": "user", "content": "История"}], "tools": projected},
        diagnostic_context={"learnerRequest": "Проверить видимость", "goals": ["privacy"]})
    assert "Проверить видимость" in wire["messages"][-1]["content"]

    result = {"status": "ready", "goal": "privacy", "contextVersion": "new", "options": [
        {"id": "native", "mode": "assessment", "operation": "appsec.timeline@1"}]}
    monkeypatch.setattr(tool_gate, "_lesson_call", lambda *_: result)
    tool_gate.lesson_call(server, "options", {"goal": "privacy"}, model=True)
    assert server.lesson_diagnostic_selected_goal == "privacy"
    assert offered() == {names[1], "ask_user", "mastery_status"}
    server.lesson_refs["object1"] = {"type": "object", "mode": "assessment", "status": "queued"}
    assert offered() == {"mastery_quiz", "ask_user", "mastery_status"}

    # A new command starts with no selected goal. Empty discovery cannot loop.
    server.lesson_operation = "two"
    server.lesson_diagnostic_selected_goal = None
    server.lesson_refs = {}
    result.update(options=[], goal="retain")
    assert offered() == {names[0], "ask_user", "mastery_status"}
    tool_gate.lesson_call(server, "options", {"goal": "retain"}, model=True)
    assert offered() == {"ask_user", "mastery_status"}
