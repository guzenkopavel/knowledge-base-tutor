"""Real confined DeepTutor and stdio MCP, with a scripted local model."""
# ruff: noqa: F811 - pytest fixture imported from the transport tests
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from services.courses.engine.deeptutor import mastery
from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.engine.deeptutor.tool_gate import (
    _consume_ticket,
    _scope_ticket,
    lesson_call,
)
from services.courses.tests.test_mastery_transport import native  # noqa: F401


def test_diagnostic_decision_is_scoped_by_phase_and_command():
    from services.courses.engine.deeptutor.mastery_gateway import _diagnostic_tools

    names = ("mcp_persea_lesson_present", "mastery_quiz", "ask_user", "mastery_status",
             "mastery_assess", "mcp_persea_lesson_observe")
    tools = [{"function": {"name": n}} for n in names]
    server = SimpleNamespace(lesson_operation="command", lesson_turn_id="turn",
        lesson_refs={"view1": {"type": "view", "mode": "assessment"}})
    def offered():
        projected, required = _diagnostic_tools(server, tools)
        return {t["function"]["name"] for t in projected}, required

    assert offered() == ({"mcp_persea_lesson_present", "ask_user", "mastery_status"}, True)
    server.lesson_refs["object1"] = {"type": "object", "mode": "assessment", "status": "queued"}
    assert offered() == ({"mastery_quiz", "ask_user", "mastery_status"}, True)
    server.lesson_diagnostic_deferred = ("command", "turn")
    assert offered() == (set(), False)
    server.lesson_operation = "another-command"
    assert offered()[1]
    server.lesson_refs = {"training": {"type": "object", "mode": "training"}}
    assert not offered()[1]


def test_diagnostic_material_is_reauthorized_and_rejects_private_fields():
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.mastery_gateway import _assessment_material

    calls = []
    data = {"kind": "motion.linear", "units": ["s", "m"], "t": [0, 2], "x": [0, 4]}
    def broker(_binding, op, args):
        calls.append((op, args))
        return {"status": "authorized", "id": "native", "revision": 1,
                "context": {"kind": "motion.linear", "data": data,
                            "fields": [{"id": "distance", "title": "Путь", "unit": "м"}]}}
    guard = replace(synthetic_guard(), lesson_tools=broker)
    server = SimpleNamespace(lesson_guard=guard, lesson_binding="binding",
        lesson_refs={"object1": {"nativeId": "native", "type": "object", "mode": "assessment"}})
    assert _assessment_material(server, "object1")["data"] == data
    assert _assessment_material(server, "object1")["fields"][0]["unit"] == "м"
    assert calls == [("assessment_context", {"presentationId": "native"})] * 2
    data["expected_answer"] = "private"
    with pytest.raises(GuardDenied, match="lesson_access_denied"):
        _assessment_material(server, "object1")
    server.lesson_guard = replace(guard, authorize=lambda *_: False)
    with pytest.raises(GuardDenied):
        _assessment_material(server, "object1")
    assert len(calls) == 3


def test_diagnostic_quiz_requires_all_current_field_references():
    from jsonschema import Draft202012Validator

    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.mastery_gateway import _project_tools
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    fields = [{"id": "stop", "title": "Интервал остановки", "unit": "с"},
              {"id": "distance", "title": "Путь", "unit": "м"}]
    def broker(_binding, op, args):
        if op == "assessment_context":
            return {"status": "authorized", "id": "native", "revision": 1,
                    "context": {"kind": "motion.linear", "fields": fields,
                        "data": {"kind": "motion.linear", "units": ["s", "m"], "t": [0, 2], "x": [0, 1]}}}
        if op == "assessment_question":
            return {"status": "authorized", "id": "native", "revision": 1}
        if op == "question":
            assert args == {"presentationId": "native", "goal": "goal", "revision": 1}
            return {"status": "queued", "id": "native"}
        raise AssertionError(op)
    guard = replace(synthetic_guard(), lesson_tools=broker)
    server = SimpleNamespace(lesson_guard=guard, lesson_binding="binding", lesson_mode="study",
        lesson_diagnostic=True, lesson_operation="command", lesson_scope_check=lambda: True,
        lesson_path_id="path", lesson_session_id="session", lesson_turn_id="turn", lesson_points={"point"},
        lesson_point_refs={"point": "goal"}, lesson_refs={"object1": {
            "type": "object", "mode": "assessment", "nativeId": "native"}})
    tool = {"type": "function", "function": {"name": "mastery_quiz", "parameters": {
        "type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}}}
    schema = _project_tools([tool], {"point"}, assessment_fields=fields)[0]["function"]["parameters"]
    Draft202012Validator.check_schema(schema)
    assert "field_ids" not in schema["properties"] and "field_ids" not in schema["required"]
    args = {"_mastery_path_id": "path", "_session_id": "session", "_turn_id": "turn",
            "knowledge_point_id": "point", "question": "Определи интервал и путь."}
    def allowed(ids):
        return authorize_tool(server, {"name": "mastery_quiz", "args": {**args, "field_ids": ids}})
    assert authorize_tool(server, {"name": "mastery_quiz", "args": args})
    assert allowed(["stop", "distance"])
    assert not allowed(["stop"]) and not allowed(["stop", "stop"]) and not allowed(["stop", "foreign"])


def test_native_diagnostic_field_refs_reach_the_pinned_tool(tmp_path, monkeypatch):
    import httpx

    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor import mastery_gateway as gateway

    calls = []
    def broker(_binding, op, args):
        if op == "options":
            return {"status": "available", "contextVersion": "v1", "activePresentations": [],
                    "options": [{"id": "option", "requestKey": "key", "operation": "physics.ruler@1",
                                 "mode": "assessment", "criterion": "stop"}]}
        if op == "present":
            return {"status": "queued", "id": "presentation"}
        if op == "assessment_context":
            return {"status": "authorized", "id": "presentation", "revision": 1,
                    "context": {"kind": "motion.linear", "data": {"kind": "motion.linear",
                        "units": ["s", "m"], "t": [0, 2], "x": [0, 1]},
                        "fields": [{"id": "stop", "title": "Остановка", "unit": "с"}]}}
        if op == "assessment_question":
            return {"status": "authorized", "id": "presentation", "revision": 1}
        if op == "question":
            return {"status": "queued", "id": "presentation"}
        raise AssertionError(op)

    async def infer(_guard, _binding, body):
        names = {branch["properties"]["name"]["enum"][0] for branch in
                 body["response_format"]["json_schema"]["schema"]["oneOf"]}
        if "mcp_persea_lesson_present" in names:
            name, args = "mcp_persea_lesson_present", {"optionId": "assessment1"}
        else:
            assert "mastery_quiz" in names
            schema = next(b["properties"]["arguments"] for b in
                          body["response_format"]["json_schema"]["schema"]["oneOf"]
                          if b["properties"]["name"]["enum"] == ["mastery_quiz"])
            assert "field_ids" not in schema["properties"]
            assert "knowledge_point_id" not in schema["properties"]
            name, args = "mastery_quiz", {
                "field_questions": {"stop": {"question": "Когда тело остановилось?"}},
                "question_type": "open"}
        calls.append(name)
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"role": "assistant",
            "content": json.dumps({"name": name, "arguments": args})}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110}})

    monkeypatch.setattr(gateway, "_infer", infer)
    adapter = mastery.MasteryAdapter(tmp_path, guard=replace(synthetic_guard(), lesson_tools=broker))
    try:
        topic = {"title": "Ф6", "objectives": [{"id": "goal", "title": "Остановка"}]}
        adapter.create("binding", topic)
        result = adapter.turn("binding", command_id="diagnostic", content="Проверь меня.", diagnostic=True)
        assert result["status"] == "ready" and result["state"]["pending_question"]["presentation_id"]
        assert calls == ["mcp_persea_lesson_present", "mastery_quiz"]
    finally:
        for key in list(mastery._LIVE):
            mastery._close(key)


def test_diagnostic_rejects_unissued_card_and_can_defer(monkeypatch):
    import httpx

    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor import mastery_gateway as gateway

    requests = []
    responses = [None, "mastery_status", None]

    async def infer(_guard, _binding, body):
        requests.append(body)
        selected = responses.pop(0)
        message = {"role": "assistant", "content": "Пока отложим."}
        if selected:
            message["content"] = json.dumps({"name": selected, "arguments": {}})
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": message}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}})

    monkeypatch.setattr(gateway, "_infer", infer)
    guard = replace(synthetic_guard(), lesson_tools=lambda *_: {})
    with gateway.mastery_gateway() as (profile, server, _), httpx.Client(trust_env=False) as client:
        server.lesson_guard, server.lesson_binding = guard, "binding"
        server.lesson_mode, server.lesson_operation, server.lesson_turn_id = "study", "command", "turn"
        server.lesson_diagnostic = True
        server.lesson_refs = {"view1": {"type": "view", "mode": "assessment"}}
        body = {"model": gateway.local_model.MODEL, "messages": [{"role": "user", "content": "Проверка"}],
                "tools": [{"type": "function", "function": {"name": name}} for name in
                          ("mcp_persea_lesson_present", "mastery_status", "ask_user")]}
        headers = {"Authorization": "Bearer " + profile["api_key"]}
        url = profile["base_url"] + "/chat/completions"
        # Plain text cannot claim a presentation when a structured decision is required.
        assert client.post(url, json=body, headers=headers).status_code == 403
        assert requests[-1]["response_format"]["type"] == "json_schema"
        assert not requests[-1].get("stream") and "tools" not in requests[-1]
        assert client.post(url, json=body, headers=headers).status_code == 403
        assert len(requests) == 1  # No second purchase for the rejected decision.
        server.lesson_operation = "explicit-new-command"
        # Status explicitly defers the decision; the next response can explain it.
        body["messages"].append({"role": "user", "content": "Уточни возможность."})
        assert client.post(url, json=body, headers=headers).status_code == 200
        body["messages"].append({"role": "tool", "content": "Status read."})
        assert client.post(url, json=body, headers=headers).status_code == 200
        assert "tools" not in requests[-1]
        assert not getattr(server, "lesson_queued", {})
        server.lesson_operation = "next-command"
        assert gateway._diagnostic_tools(server, body["tools"])[1]


def test_structured_decision_rejects_invalid_or_incomplete_model_output():
    import httpx

    from services.courses.engine.deeptutor.mastery_gateway import (
        _decision_request,
        _decision_response,
    )

    body = {"stream": True, "messages": [{"role": "user", "content": "Выбери действие"}],
            "tools": [{"type": "function", "function": {"name": "present", "description": "Показ",
                "parameters": {"type": "object", "properties": {"optionId": {"type": "string", "enum": ["view1"]}},
                               "required": ["optionId"], "additionalProperties": False}}}]}
    wire = _decision_request(body)
    assert "tools" not in wire and not wire["stream"]
    assert "view1" in wire["messages"][-1]["content"]
    grounded = {**body, "messages": [*body["messages"], {"role": "user", "content":
        "The learner requested an independent diagnostic.\n" + json.dumps({"selectedAssessment": {
            "kind": "case.events", "fields": [{"id": "visibility", "title": "Видимость", "unit": None}]}})}]}
    prompt = _decision_request(grounded, "ru", {"kind": "case.events", "fields": [
        {"id": "visibility", "title": "Видимость", "unit": None}]})["messages"][-1]["content"]
    assert "teaching language ru" in prompt and "Видимость" in prompt and "stimulus" in prompt
    def response(decision, finish="stop", **message):
        return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {
            "role": "assistant", "content": json.dumps(decision), **message}}]})
    valid = {"name": "present", "arguments": {"optionId": "view1"}}
    assert b'"tool_calls"' in _decision_response(response(valid), body).content
    for invalid in ({"name": "foreign", "arguments": {}},
                    {"name": "present", "arguments": {"optionId": "view2"}},
                    {"name": "present", "arguments": {"optionId": 1}},
                    {"name": "present", "arguments": {}},
                    {"name": "present", "arguments": {"optionId": "view1", "extra": True}}):
        with pytest.raises(GuardDenied):
            _decision_response(response(invalid), body)
    for bad in (response(valid, finish="length"), response(valid, tool_calls=[{}]),
                httpx.Response(200, json={"choices": [{}, {}]})):
        with pytest.raises(GuardDenied):
            _decision_response(bad, body)


def test_diagnostic_field_questions_are_model_authored_and_bound_in_order():
    import httpx

    from services.courses.engine.deeptutor.mastery_gateway import _decision_response

    material = {"kind": "motion.linear", "data": {"t": [0, 1, 2, 3], "x": [1, 3, 3, 4]}, "fields": [
        {"id": "stop", "title": "Интервал остановки", "unit": "с"},
        {"id": "distance", "title": "Путь.", "unit": "м"}]}
    body = {"stream": False, "tools": [{"function": {"name": "mastery_quiz", "parameters": {
        "type": "object", "properties": {
            "question": {"type": "string"}, "question_type": {"type": "string"},
            "knowledge_point_id": {"type": "string"},
            "expected_answer": {"type": "string"}},
        "required": ["question_type"], "additionalProperties": False}}}]}
    fields = [{"field_id": "stop", "question": "Когда тело стояло?"},
              {"field_id": "distance", "question": "Какой путь оно прошло?"}]

    def response(questions):
        args = {"field_questions": {q["field_id"]: {"question": q["question"]} for q in questions},
                "question_type": "open", "knowledge_point_id": "point"}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps({"name": "mastery_quiz", "arguments": args})}}]})

    result = _decision_response(response(fields), body, material).json()
    args = json.loads(result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    assert args["question"] == "Интервал остановки (с): Когда тело стояло?\nПуть (м): Какой путь оно прошло?"
    assert args["expected_answer"] == "Интервал остановки: 1–2 s\nПуть.: 3 m"
    material["fields"][0].update(title="Интервал остановки. ", unit=None)
    material["fields"][1].update(title="Путь:", unit=None)
    args = json.loads(_decision_response(response(fields), body, material).json()["choices"][0]
                      ["message"]["tool_calls"][0]["function"]["arguments"])
    assert args["question"] == "Интервал остановки: Когда тело стояло?\nПуть: Какой путь оно прошло?"
    reversed_result = _decision_response(response(fields[::-1]), body, material).json()
    assert json.loads(reversed_result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])["question"] == args["question"]
    for invalid in (fields[:1], [fields[0], fields[0]],
                    [fields[0], {"field_id": "other", "question": "Какой путь?"}],
                    [fields[0], {"field_id": "distance", "question": "x" * 321}]):
        with pytest.raises(GuardDenied):
            _decision_response(response(invalid), body, material)


def test_diagnostic_point_binding_requires_unique_current_goal():
    from services.courses.engine.deeptutor.mastery_gateway import _diagnostic_point
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    server = SimpleNamespace(lesson_diagnostic=True, lesson_points={"p"}, lesson_assess_point="p",
        lesson_point_refs={"p": "goal"}, lesson_operation="command", lesson_turn_id="turn",
        lesson_session_id="session", lesson_path_id="path", lesson_scope_check=lambda: True,
        lesson_mode="study", lesson_guard=SimpleNamespace(tools={"mastery_quiz"}))
    material = {"fields": [{"id": "a"}]}
    assert _diagnostic_point(server, material) == "p"
    server.lesson_points = {"p", "q"}
    assert _diagnostic_point(server, material) is None
    server.lesson_points = {"q"}
    assert _diagnostic_point(server, material) is None
    server.lesson_assess_point = "q"
    assert _diagnostic_point(server, material) is None
    server.lesson_point_refs["q"] = "new-goal"
    assert _diagnostic_point(server, material) == "q"
    server.lesson_refs = {"object": {"type": "object", "mode": "assessment", "goal": "foreign"}}
    assert _diagnostic_point(server, material) is None
    server.lesson_refs["other"] = {"type": "object", "mode": "assessment", "goal": "new-goal"}
    assert _diagnostic_point(server, material) is None
    server.lesson_refs = {"object": {"type": "object", "mode": "assessment", "goal": "new-goal"}}
    assert _diagnostic_point(server, material) == "q"
    server.lesson_diagnostic = False
    assert _diagnostic_point(server, material) is None
    server.lesson_diagnostic = True
    request = {"name": "mastery_quiz", "args": {"_mastery_path_id": "path",
        "_session_id": "session", "_turn_id": "turn", "knowledge_point_id": "foreign"}}
    assert not authorize_tool(server, request)
    assert server.lesson_diagnostic_rejected == ("command", "turn")


def test_diagnostic_projection_describes_all_authorized_goals():
    from services.courses.engine.deeptutor.mastery_gateway import (
        _diagnostic_context,
        _project_tools,
    )

    server = SimpleNamespace(lesson_diagnostic_goals={
        "stop": {"title": "Остановка"}, "distance": {"title": "Путь"}})
    body = {"messages": []}
    _diagnostic_context(body, server)
    text = body["messages"][-1]["content"]
    assert "for the current objective are available" not in text
    projected_goals = json.loads(text.rsplit("\n", 1)[1])["authorizedDiagnosticGoals"]
    assert {goal["goalId"] for goal in projected_goals} == {"stop", "distance"}
    tool = {"function": {"name": "mastery_quiz", "parameters": {"type": "object", "properties": {
        "knowledge_point_id": {"type": "string"}}}}}
    projected = _project_tools([tool], {"p", "q"}, diagnostic=True)[0]["function"]
    assert "selected authorized diagnostic goal" in projected["description"]
    assert "selected authorized diagnostic goal" in projected["parameters"]["properties"]["knowledge_point_id"]["description"]
    assert projected["parameters"]["properties"]["knowledge_point_id"]["enum"] == ["p", "q"]


def test_diagnostic_model_cannot_override_bound_point():
    import httpx

    from services.courses.engine.deeptutor.mastery_gateway import _decision_response

    material = {"fields": [{"id": "stop", "title": "Остановка", "unit": "с"}]}
    body = {"tools": [{"function": {"name": "mastery_quiz", "parameters": {
        "type": "object", "properties": {"knowledge_point_id": {"type": "string"},
            "question": {"type": "string"}, "question_type": {"type": "string"},
            "expected_answer": {"type": "string"}},
        "required": ["knowledge_point_id", "question", "question_type", "expected_answer"],
        "additionalProperties": False}}}]}

    def response(extra):
        args = {"field_questions": {"stop": {"question": "Когда тело стояло?"}},
                "question_type": "open", "expected_answer": "private", **extra}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps({"name": "mastery_quiz", "arguments": args})}}]})

    result = _decision_response(response({}), body, material, "current").json()
    args = json.loads(result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    assert args["knowledge_point_id"] == "current"
    with pytest.raises(GuardDenied):
        _decision_response(response({"knowledge_point_id": "foreign"}), body, material, "current")
    for invalid in ("", "  "):
        args = {"field_questions": {"stop": {"question": "Когда тело стояло?"}},
                "question_type": "open", "expected_answer": invalid}
        raw = httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps({"name": "mastery_quiz", "arguments": args})}}]})
        with pytest.raises(GuardDenied):
            _decision_response(raw, body, material, "current")


def test_real_native_quiz_schema_requires_private_answer_and_unbound_point(tmp_path):
    import os
    import subprocess
    from pathlib import Path

    from jsonschema import Draft202012Validator

    from services.courses.engine.deeptutor.mastery_gateway import _decision_arguments

    root = Path.home() / ".local/share/persea-deeptutor"
    python = root / "venv/bin/python"
    if not python.exists():
        pytest.skip("pinned DeepTutor environment is not installed")
    source = ("import json; from deeptutor.capabilities.mastery.tools import MasteryQuizTool; "
              "print(json.dumps(MasteryQuizTool().get_definition().to_openai_schema()['function']))")
    env = {**os.environ, "HOME": str(tmp_path), "DEEPTUTOR_HOME": str(tmp_path),
           "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    output = subprocess.run([str(python), "-B", "-c", source], capture_output=True, text=True, check=True, env=env)
    fn = json.loads(output.stdout)
    material = {"fields": [{"id": "stop", "title": "Остановка", "unit": "с"}]}
    answer = {"field_questions": {"stop": {"question": "Когда тело стояло?"}},
              "question_type": "open", "expected_answer": "private"}
    bound = Draft202012Validator(_decision_arguments(fn, material, "current"))
    assert bound.is_valid(answer)
    for bad in ({k: v for k, v in answer.items() if k != "expected_answer"},
                {**answer, "expected_answer": ""}, {**answer, "question_type": "choice"},
                {**answer, "options": []}):
        assert not bound.is_valid(bad)
    unbound = Draft202012Validator(_decision_arguments(fn, material))
    assert not unbound.is_valid(answer)
    assert unbound.is_valid({**answer, "knowledge_point_id": "point"})


def test_native_quiz_result_reports_only_fixed_codes_and_stops_repurchase():
    from services.courses.engine.deeptutor.supervise import quiz_result_category
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    assert quiz_result_category(SimpleNamespace(success=False, content="mastery_quiz needs private")) == "missing_contract"
    assert quiz_result_category(SimpleNamespace(success=False, content="secret details")) == "native_refused"
    assert quiz_result_category(SimpleNamespace(success=True, metadata={
        "mastery_quiz": {"status": "registered", "question_id": "private"}})) == "registered"
    server = SimpleNamespace(lesson_guard=object(), lesson_diagnostic=True, lesson_session_id="s",
        lesson_turn_id="t", lesson_path_id="p", lesson_operation="command")
    request = {"name": "mastery_quiz_result", "args": {
        "_session_id": "s", "_turn_id": "t", "_mastery_path_id": "p", "code": "missing_contract"}}
    assert authorize_tool(server, request)
    assert server.lesson_diagnostic_rejected == ("command", "t")
    for patch in ({"code": "secret details"}, {"code": []}, {"_turn_id": "foreign"}):
        assert not authorize_tool(server, {**request, "args": {**request["args"], **patch}})


def test_diagnostic_defer_keeps_available_assessment_distinct_from_display():
    from services.courses.engine.deeptutor.mastery_gateway import (
        _diagnostic_context,
        _diagnostic_tools,
    )

    server = SimpleNamespace(lesson_diagnostic=True, lesson_operation="command", lesson_turn_id="turn",
        lesson_diagnostic_deferred=("command", "turn"), lesson_refs={},
        lesson_discovery={"options": [{"id": "assessment1", "mode": "assessment", "criterion": "stop"}]})
    body = {"messages": [{"role": "user", "content": "Хочу попробовать самостоятельно."}]}
    _diagnostic_context(body, server)
    content = body["messages"][-1]["content"]
    assert '"assessment1"' in content and '"available_to_present"' in content
    projection = json.loads(content.rsplit("\n", 1)[1])
    assert projection["availableAssessmentOptions"][0]["canCreateCardAfterPresentation"] is True
    assert projection["presentationIds"] == []
    assert _diagnostic_tools(server, [{"function": {"name": "mastery_status"}}]) == ([], False)
    server.lesson_operation = "new-command"
    assert _diagnostic_tools(server, [{"function": {"name": "mastery_status"}}]) != ([], False)


def test_review_change_cancels_running_guidance_without_repurchase(monkeypatch):
    """A review arriving during generation invalidates the old guidance."""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import httpx

    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor import mastery_gateway as gateway

    revision, pinned, requests, settled = ["before"], ["before"], [], []

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            requests.append(revision[0])
            if len(requests) == 1:
                revision[0] = "after"
                time.sleep(0.25)
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"ok"}}]}')
            except OSError:
                pass

    guard = replace(synthetic_guard(),
        authorize=lambda _b, _s, _g: revision[0] == pinned[0],
        settle=lambda _b, _r, usage: settled.append(usage))
    monkeypatch.setattr(gateway, "_RECHECK_SECONDS", 0.03)
    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream:
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        monkeypatch.setattr(gateway.local_model, "URL", f"http://127.0.0.1:{upstream.server_port}/chat")
        try:
            with gateway.mastery_gateway() as (profile, server, _), httpx.Client(trust_env=False) as client:
                server.lesson_guard, server.lesson_binding = guard, "binding"
                server.lesson_operation = "old-command"
                url = profile["base_url"] + "/chat/completions"
                headers = {"Authorization": "Bearer " + profile["api_key"]}
                body = {"model": gateway.local_model.MODEL, "messages": [{"role": "user", "content": "test"}]}
                assert client.post(url, json=body, headers=headers).status_code == 403
                assert requests == ["before"] and settled == [None]
                assert client.post(url, json=body, headers=headers).status_code == 403
                assert requests == ["before"]
                pinned[0] = revision[0]
                server.lesson_operation = "new-command"
                assert client.post(url, json=body, headers=headers).status_code == 200
                assert requests == ["before", "after"]
        finally:
            upstream.shutdown()


def test_diagnostic_only_offers_approved_assessment_and_never_grades_control():
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.mastery_gateway import _study_tools
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    calls = []
    def broker(binding, operation, args):
        calls.append(operation)
        if operation == "options":
            return {"status": "available", "contextVersion": "v", "activePresentations": [{"id": "old"}],
                "options": [{"id": "t", "requestKey": "tk", "operation": "ruler", "mode": "training"},
                            {"id": "a", "requestKey": "ak", "operation": "ruler", "mode": "assessment",
                             "sourceTitle": "Отложенный отчёт", "stepPurpose": "transfer"}]}
        if operation == "present":
            return {"status": "queued", "id": "approved"}
        return {"status": "authorized", "id": "approved", "revision": 1}

    guard = replace(synthetic_guard(), lesson_tools=broker)
    server = SimpleNamespace(lesson_guard=guard, lesson_binding="binding", lesson_mode="study",
        lesson_diagnostic=True, lesson_operation="command", lesson_scope_check=lambda: True,
        lesson_path_id="path", lesson_session_id="session", lesson_turn_id="turn",
        lesson_points={"point"}, lesson_point_refs={"point": "goal"}, lesson_assess_point="point",
        lesson_assess_allowed=True, lesson_refs={})
    options = lesson_call(server, "options", {"goal": "goal"})
    assert [o["id"] for o in options["options"]] == ["assessment1"]
    assert options["options"][0]["sourceTitle"] == "Отложенный отчёт"
    assert options["options"][0]["stepPurpose"] == "transfer"
    assert options["activePresentations"] == []
    assert "mastery_quiz" not in _study_tools(server, guard)
    with pytest.raises(GuardDenied):
        lesson_call(server, "present", {"optionId": "view2"})
    with pytest.raises(GuardDenied):
        lesson_call(server, "observe", {"presentationId": "old"})
    identity = {"_mastery_path_id": "path", "_session_id": "session", "_turn_id": "turn",
                "knowledge_point_id": "point"}
    assert not authorize_tool(server, {"name": "mastery_assess", "args": {**identity, "passed": True}})
    assert not authorize_tool(server, {"name": "mastery_quiz", "args": identity})
    lesson_call(server, "present", {"optionId": "assessment1"})
    assert "mastery_quiz" in _study_tools(server, guard)
    assert calls == ["options", "present"]


def test_confined_mcp_roundtrip_and_turn_ticket(native):
    adapter, _, _, _, topic = native
    calls = []

    def lesson(binding, operation, args):
        calls.append((binding, operation))
        if operation == "options":
            return {"status": "available", "contextVersion": "v1", "options": [
                {"id": "option", "requestKey": "key", "operation": "physics.ruler@1"}]}
        if operation == "present":
            assert args == {"contextVersion": "v1", "requestKey": "key",
                            "optionId": "option", "operation": "physics.ruler@1"}
            return {"status": "queued", "id": "presentation"}
        if operation == "observe":
            assert args == {"presentationId": "presentation"}
            return {"status": "shown", "id": "presentation", "revision": 1, "requestKey": "control-key",
                    "control": {"revision": 1, "open": True, "controller": "teacher"}}
        if operation == "control":
            assert args == {"presentationId": "presentation", "revision": 1, "requestKey": "control-key",
                            "operation": {"type": "focus", "address": {"time": 2}}}
            return {"revision": 2, "status": "queued"}
        if operation == "question":
            assert args == {"presentationId": "presentation", "goal": "speed"}
            return {"id": "presentation", "status": "queued"}
        raise AssertionError(operation)

    adapter.guard = replace(adapter.guard, lesson_tools=lesson)
    topic = {**topic, "objectives": [{**topic["objectives"][0], "id": "speed"}]}
    adapter.create("mcp-binding", topic)
    folder = adapter.root / mastery._digest("mcp-binding")
    point = json.loads((folder / "journal.json").read_text())["path_id"] + "_m0_kp0"
    key = str(folder)
    server = mastery._LIVE[key][1][2]
    names = ["mcp_persea_lesson_options", "mcp_persea_lesson_present", "mcp_persea_lesson_observe"]
    scheduled = []
    offered = []

    def route(request, tools):
        offered.append(sorted(n for n in tools if n.startswith("mcp_") or n in {"load_tools", "call_tool"}))
        if request["messages"][-1].get("role") != "tool" or server.planned:
            return
        if not scheduled and names[0] in tools:
            scheduled.append("options")
            server.planned = (names[0], {"goal": "goal"})
        elif scheduled == ["options"] and calls:
            scheduled.append("present")
            server.planned = (names[1], {"optionId": "view1"})
        elif scheduled == ["options", "present"] and len(calls) >= 2:
            scheduled.append("observe")
            server.planned = (names[2], {"presentationId": "object1"})
        elif scheduled == ["options", "present", "observe"] and len(calls) >= 3:
            scheduled.append("control")
            server.planned = (names[1], {"optionId": "action2", "address": {"time": 2}})
        elif scheduled == ["options", "present", "observe", "control"] and len(calls) >= 4:
            scheduled.append("quiz")
            server.planned = ("mastery_quiz", {
                "knowledge_point_id": point, "question_type": "short",
                "question": "Какова средняя скорость за 6 секунд?",
                "expected_answer": "1,67 м/с", "presentation_id": "object1"})

    server.on_tool_request = route
    server.planned = ("load_tools", {"names": names})
    result = adapter.turn("mcp-binding", command_id="mcp-command", content="Покажи сравнение.")
    assert result["status"] == "ready"
    assert set(names) <= set(offered[0])
    assert calls == [("mcp-binding", "options"), ("mcp-binding", "options"), ("mcp-binding", "present"),
                     ("mcp-binding", "observe"), ("mcp-binding", "control"),
                     ("mcp-binding", "question")], (server.planned, scheduled, offered)
    assert result["state"]["pending_question"]["presentation_id"] == "presentation"


def test_ticket_cannot_cross_turn_command_or_expiry(monkeypatch):
    import services.courses.engine.deeptutor.tool_gate as gate

    clock = [10.0]
    monkeypatch.setattr(gate.time, "monotonic", lambda: clock[0])
    server = SimpleNamespace(lesson_binding="binding", lesson_operation="command",
        lesson_session_id="session", lesson_turn_id="turn", lesson_seen_turns={"old"})
    name = "mcp_persea_lesson_options"
    args = {"_session_id": "session", "_turn_id": "turn"}
    ticket = _scope_ticket(server, name, args, "secret")
    used = set()
    _consume_ticket(server, "secret", ticket, "options", used)
    with pytest.raises(GuardDenied):
        _consume_ticket(server, "secret", ticket, "options", used)
    ticket = _scope_ticket(server, name, args, "secret")
    server.lesson_operation = "next"
    with pytest.raises(GuardDenied):
        _consume_ticket(server, "secret", ticket, "options", used)
    server.lesson_operation = "command"
    server.lesson_turn_id = "next-turn"
    with pytest.raises(GuardDenied):
        _consume_ticket(server, "secret", ticket, "options", used)
    server.lesson_turn_id = "turn"
    clock[0] += 121
    with pytest.raises(GuardDenied):
        _consume_ticket(server, "secret", ticket, "options", used)
    server.lesson_turn_id = ""
    with pytest.raises(GuardDenied):
        _scope_ticket(server, name, {"_session_id": "session", "_turn_id": "old"}, "secret")


def test_existing_binding_cannot_silently_gain_mcp(native):
    adapter, _, _, _, _ = native
    original = adapter.guard
    assert adapter.read("binding")["status"] == "ready"
    adapter.guard = replace(original, lesson_tools=lambda *_: {})
    with pytest.raises(GuardDenied):
        adapter.read("binding")
    adapter.guard = original
    assert adapter.read("binding")["status"] == "ready"


def test_options_pagination_is_bounded_and_rechecked():
    from scripts.learning_lab.mastery_probe import synthetic_guard

    calls = []
    guard = replace(synthetic_guard(), lesson_tools=lambda binding, operation, args:
                    calls.append((binding, operation, args)) or {"status": "available"})
    server = SimpleNamespace(lesson_guard=guard, lesson_binding="binding", lesson_mode="study",
                             lesson_operation="command", lesson_scope_check=lambda: True)
    assert lesson_call(server, "options", {"goal": "motion", "offset": 8})["status"] == "available"
    for offset in (-1, True, [], 10001):
        with pytest.raises(GuardDenied):
            lesson_call(server, "options", {"goal": "motion", "offset": offset})
    server.lesson_scope_check = lambda: False
    with pytest.raises(GuardDenied):
        lesson_call(server, "options", {"goal": "motion"})
    assert len(calls) == 1


def test_visual_question_requires_matching_point_and_server_receipt():
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    def receipt(binding, operation, args):
        if operation == "question" and args == {"presentationId": "p", "goal": "goal"}:
            return {"id": "p", "status": "queued"}
        return {"status": "denied"}

    guard = replace(synthetic_guard(), lesson_tools=receipt)
    server = SimpleNamespace(lesson_guard=guard, lesson_binding="binding", lesson_mode="study",
        lesson_operation="command", lesson_path_id="path", lesson_session_id="session",
        lesson_turn_id="turn", lesson_points={"point"}, lesson_point_refs={"point": "goal"},
        lesson_refs={"object1": {"type": "object", "nativeId": "p"}})
    args = {"_mastery_path_id": "path", "_session_id": "session", "_turn_id": "turn",
            "knowledge_point_id": "point", "presentation_id": "object1"}
    assert authorize_tool(server, {"name": "mastery_quiz", "args": args})
    server.lesson_point_refs["point"] = "other"
    assert not authorize_tool(server, {"name": "mastery_quiz", "args": args})
    server.lesson_point_refs.clear()
    assert not authorize_tool(server, {"name": "mastery_quiz", "args": args})


@pytest.mark.parametrize("case,allowed,linked", [
    ("unique", True, True), ("wrong_id", False, False), ("two", False, False),
    ("changed_goal", False, False), ("stale_revision", False, False),
    ("training", True, False),
])
def test_assessment_binding_requires_unique_current_server_authority(case, allowed, linked):
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    calls = []
    def broker(binding, operation, args):
        calls.append((operation, args))
        if operation == "assessment_question":
            if case == "changed_goal":
                return {"status": "none"}
            return {"status": "authorized", "id": "p", "revision": 2}
        if operation == "question" and args == {"presentationId": "p", "goal": "goal", "revision": 2}:
            return {} if case == "stale_revision" else {"id": "p", "status": "queued"}
        raise AssertionError(operation)

    refs = {"object1": {"type": "object", "nativeId": "p",
                        "mode": "training" if case == "training" else "assessment"}}
    if case == "two":
        refs["object2"] = {"type": "object", "nativeId": "other", "mode": "assessment"}
    server = SimpleNamespace(lesson_guard=replace(synthetic_guard(), lesson_tools=broker),
        lesson_binding="binding", lesson_mode="study", lesson_operation="command",
        lesson_path_id="path", lesson_session_id="session", lesson_turn_id="turn",
        lesson_points={"point"}, lesson_point_refs={"point": "goal"}, lesson_refs=refs,
        lesson_scope_check=lambda: True)
    args = {"_mastery_path_id": "path", "_session_id": "session", "_turn_id": "turn",
            "knowledge_point_id": "point", "presentation_id": "other" if case == "wrong_id" else ""}
    assert authorize_tool(server, {"name": "mastery_quiz", "args": args}) is allowed
    assert bool(getattr(server, "lesson_presentation", None)) is linked
    if case == "training":
        assert not calls


def test_unknown_presentation_and_option_are_never_brokered():
    from scripts.learning_lab.mastery_probe import synthetic_guard

    calls = []
    guard = replace(synthetic_guard(), lesson_tools=lambda *a: calls.append(a) or {})
    server = SimpleNamespace(lesson_guard=guard, lesson_binding="binding", lesson_mode="study",
                             lesson_operation="command", lesson_scope_check=lambda: True)
    with pytest.raises(GuardDenied):
        lesson_call(server, "observe", {"presentationId": "invented"})
    with pytest.raises(GuardDenied):
        lesson_call(server, "present", {"contextVersion": "v", "requestKey": "k",
                                        "optionId": "invented", "operation": "physics.ruler@1"})
    with pytest.raises(GuardDenied):
        lesson_call(server, "present", {"presentationId": "invented", "revision": 1,
                                        "requestKey": "k", "operation": {"type": "close"}})
    assert not calls


def test_reobserving_never_reassigns_an_old_action():
    from scripts.learning_lab.mastery_probe import synthetic_guard

    calls = []
    revision = [1]

    def broker(binding, operation, args):
        calls.append(operation)
        if operation == "options":
            return {"status": "available", "contextVersion": "v", "options": [
                {"id": "o", "requestKey": "k", "operation": "physics.ruler@1"}]}
        if operation == "present":
            return {"status": "queued", "id": "p"}
        if operation == "observe":
            return {"status": "shown", "id": "p", "requestKey": str(revision[0]),
                    "control": {"revision": revision[0], "open": True, "controller": "teacher"}}
        raise AssertionError(operation)

    server = SimpleNamespace(lesson_guard=replace(synthetic_guard(), lesson_tools=broker),
        lesson_binding="b", lesson_mode="study", lesson_operation="c", lesson_scope_check=lambda: True)
    options = lesson_call(server, "options", {"goal": "motion"})["options"]
    assert options[0]["baseParts"] == ["time cursor", "ruler showing the body's coordinate"]
    assert options[0]["panelDescriptions"] == {}
    obj = lesson_call(server, "present", {"optionId": "view1"})["id"]
    first = lesson_call(server, "observe", {"presentationId": obj})["actions"][0]["id"]
    revision[0] = 2
    second = lesson_call(server, "observe", {"presentationId": obj})["actions"][0]["id"]
    assert first != second
    with pytest.raises(GuardDenied):
        lesson_call(server, "present", {"optionId": first})
    assert calls == ["options", "present", "observe", "observe"]


def test_previous_display_requires_a_current_authorized_reference():
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    calls = []

    def broker(binding, operation, args):
        calls.append(operation)
        if operation == "options":
            return {"status": "available", "contextVersion": "v", "options": [],
                    "activePresentations": [{"id": "previous", "revision": 2}]}
        if operation == "question" and args == {"presentationId": "previous", "goal": "speed"}:
            return {"id": "previous", "status": "queued"}
        raise GuardDenied("stale")

    server = SimpleNamespace(lesson_guard=replace(synthetic_guard(), lesson_tools=broker),
        lesson_binding="b", lesson_mode="study", lesson_operation="new-command",
        lesson_scope_check=lambda: True, lesson_path_id="path", lesson_session_id="session",
        lesson_turn_id="turn", lesson_points={"point"}, lesson_point_refs={"point": "speed"})
    result = lesson_call(server, "options", {"goal": "speed"})
    assert result["activePresentations"] == ["object1"]
    args = {"_mastery_path_id": "path", "_session_id": "session", "_turn_id": "turn",
            "knowledge_point_id": "point", "presentation_id": "object1"}
    assert authorize_tool(server, {"name": "mastery_quiz", "args": args})
    server.lesson_scope_check = lambda: False
    assert not authorize_tool(server, {"name": "mastery_quiz", "args": args})
    assert calls == ["options", "question"]


def test_training_panels_are_scoped_and_validated_before_broker():
    from scripts.learning_lab.mastery_probe import synthetic_guard

    calls = []

    def broker(binding, operation, args):
        calls.append((operation, args))
        if operation == "options":
            return {"status": "available", "contextVersion": "v", "options": [
                {"id": "o", "requestKey": "k", "operation": "physics.ruler@1",
                 "mode": "training", "panels": ["position", "distance"]},
                {"id": "a", "requestKey": "j", "operation": "physics.ruler@1", "mode": "assessment"}]}
        return {"status": "queued", "id": "p", "template": "physics.ruler@1",
                "parts": ["ruler", "position"]}

    server = SimpleNamespace(lesson_guard=replace(synthetic_guard(), lesson_tools=broker),
        lesson_binding="b", lesson_mode="study", lesson_operation="c", lesson_scope_check=lambda: True)
    options = lesson_call(server, "options", {"goal": "motion"})["options"]
    assert options[0]["panelDescriptions"] == {
        "position": "coordinate versus time graph", "distance": "accumulated distance versus time graph"}
    assert options[1]["panelDescriptions"] == {}
    for alias, panels in (("view1", ["position", "position"]), ("view1", ["unknown"]),
                          ("view2", ["position"]), ("view1", [[]])):
        with pytest.raises(GuardDenied):
            lesson_call(server, "present", {"optionId": alias, "panels": panels})
    assert len(calls) == 1
    queued = lesson_call(server, "present", {"optionId": "view1", "panels": ["distance"]})
    assert queued == {"status": "queued", "id": "object1", "template": "physics.ruler@1",
                      "parts": ["ruler", "position"]}
    assert calls[-1][1]["panels"] == ["distance"]


def test_followup_quiz_uses_prefetched_current_display(native):
    adapter, _, _, _, topic = native
    calls = []

    def broker(binding, operation, args):
        calls.append(operation)
        if operation == "options":
            return {"status": "available", "contextVersion": "v", "options": [],
                    "activePresentations": [{"id": "shown", "revision": 1}]}
        if operation == "question" and args["presentationId"] == "shown":
            return {"id": "shown", "status": "queued"}
        raise GuardDenied("stale")

    adapter.guard = replace(adapter.guard, lesson_tools=broker)
    topic = {**topic, "objectives": [{**topic["objectives"][0], "id": "speed"}]}
    adapter.create("followup", topic)
    folder = adapter.root / mastery._digest("followup")
    point = json.loads((folder / "journal.json").read_text())["path_id"] + "_m0_kp0"
    server = mastery._LIVE[str(folder)][1][2]
    server.plain_text = "Посмотрим на движение."
    first = adapter.turn("followup", command_id="first", content="Покажи движение.")
    assert first["status"] == "ready"
    server.planned = ("mastery_quiz", {"knowledge_point_id": point, "question_type": "short",
        "question": "Какова средняя скорость за 6 секунд?", "expected_answer": "1,67 м/с"})
    second = adapter.turn("followup", command_id="second", content="Хочу решить задачу.",
                          example_task=True, lesson_context={"presentationId": "shown"})
    assert second["state"]["pending_question"], (second["status"], calls, server.planned, second["events"])
    assert second["state"]["pending_question"]["presentation_id"] == "shown"
    assert calls == ["options", "options", "question"]


def test_guidance_fingerprint_and_pending_question_are_fenced(native):
    adapter, _, _, _, topic = native
    topic = {**topic, "objectives": [{**topic["objectives"][0], "id": "speed"}]}
    adapter.create("guidance", topic)
    folder = adapter.root / mastery._digest("guidance")
    server = mastery._LIVE[str(folder)][1][2]
    server.plain_text = "Продолжим занятие."
    guidance = {"revision": "a" * 64, "openCriteria": [
        {"criterionId": "unit", "action": "Назвать единицу", "reasonCode": "partial",
         "assistancePolicy": "unassisted"}], "confirmedCriteria": [], "repeatRecommendations": []}
    first = adapter.turn("guidance", command_id="one", content="Продолжим.", assessment_guidance=guidance)
    assert first["status"] == "ready" and not first["state"]["attempts"]
    with pytest.raises(mastery.MasteryRejected, match="command_conflict"):
        adapter.turn("guidance", command_id="one", content="Продолжим.",
                     assessment_guidance={**guidance, "revision": "b" * 64})
    point = first["state"]["active_point_id"]
    data = json.loads((folder / "journal.json").read_text())
    native_point = next(k for k in data["native_refs"] if mastery._id("guidance", "point", k) == point)
    server.planned = ("mastery_quiz", {"knowledge_point_id": native_point, "question_type": "short",
        "question": "Какова скорость?", "expected_answer": "2 м/с"})
    pending = adapter.turn("guidance", command_id="card", content="Дай задачу.")
    assert pending["state"]["pending_question"]
    with pytest.raises(mastery.MasteryRejected, match="assessment_guidance_pending"):
        adapter.turn("guidance", command_id="two", content="Продолжим.", assessment_guidance=guidance)


def test_selected_example_requires_exact_display_reference():
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.mastery_gateway import _project_tools
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    tool = {"type": "function", "function": {"name": "mastery_quiz", "parameters": {
        "type": "object", "properties": {"question": {"type": "string"}, "questions": {"type": "array"}},
        "required": ["question"]}}}
    schema = _project_tools([tool], {"point"}, True, ["object1", "object2"],
                            example_id="object2")[0]["function"]["parameters"]
    assert "presentation_id" not in schema["properties"]
    assert "questions" not in schema["properties"]
    assert "presentation_id" not in schema["required"]
    calls = []
    def broker(binding, operation, args):
        calls.append((operation, args))
        return {"id": "shown", "status": "queued"}
    server = SimpleNamespace(lesson_guard=replace(synthetic_guard(), lesson_tools=broker),
        lesson_mode="study", lesson_operation="c", lesson_path_id="p", lesson_session_id="s",
        lesson_turn_id="t", lesson_points={"point"}, lesson_example_id="shown", lesson_binding="b",
        lesson_point_refs={"point": "speed"},
        lesson_refs={"object1": {"type": "object", "nativeId": "other", "active": True},
                     "object2": {"type": "object", "nativeId": "shown", "active": True}})
    args = {"_mastery_path_id": "p", "_session_id": "s", "_turn_id": "t", "knowledge_point_id": "point"}
    for ref in ("", "object1", "unknown"):
        attempt = {**args, "presentation_id": ref}
        assert not authorize_tool(server, {"name": "mastery_quiz", "args": attempt})
    assert authorize_tool(server, {"name": "mastery_quiz", "args": args})
    assert calls == [("question", {"presentationId": "shown", "goal": "speed"})]
    server.lesson_example_id = None
    assert authorize_tool(server, {"name": "mastery_quiz", "args": args})
    assert len(calls) == 1


def test_diagnostics_never_emit_unrecognized_values(monkeypatch, capsys):
    from services.courses.engine.deeptutor.mastery_gateway import diagnostic

    monkeypatch.setenv("COURSES_MASTERY_DIAGNOSTICS", "1")
    diagnostic("request", mode="study", offered=["mastery_quiz", "private-value"],
               messages=3, prompt="private-value", input_bytes="private-value")
    diagnostic("response", status=200, usage={"total_tokens": 10, "private-value": 5},
               tools=["private-value"])
    diagnostic("private-value", reason="private-value")
    output = capsys.readouterr().out
    assert "private-value" not in output
    assert json.loads(output.splitlines()[1])["status"] == 200


def test_observe_preserves_confirmed_reference_for_quiz_and_refresh():
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    shown = [True]
    def broker(binding, operation, args):
        if operation == "options":
            return {"status": "available", "contextVersion": "v", "options": [],
                    "activePresentations": [{"id": "p1", "template": "physics.ruler@1",
                                            "shownParts": ["ruler"]}] if shown[0] else []}
        if operation == "observe":
            return {"id": "p1", "status": "shown", "requestKey": "key",
                    "control": {"revision": 1, "open": True, "shownParts": ["ruler"]}}
        if operation == "question":
            assert args == {"presentationId": "p1", "goal": "speed"}
            return {"id": "p1", "status": "queued"}
        raise AssertionError(operation)

    server = SimpleNamespace(lesson_guard=replace(synthetic_guard(), lesson_tools=broker),
        lesson_binding="b", lesson_mode="study", lesson_operation="c", lesson_scope_check=lambda: True,
        lesson_path_id="path", lesson_session_id="s", lesson_turn_id="t",
        lesson_points={"point"}, lesson_point_refs={"point": "speed"}, lesson_example_id="p1")
    assert lesson_call(server, "options", {"goal": "speed"})["activePresentations"] == ["object1"]
    lesson_call(server, "observe", {"presentationId": "object1"})
    assert server.lesson_refs["object1"]["active"] is True
    assert server.lesson_refs["object1"]["template"] == "physics.ruler@1"
    args = {"_mastery_path_id": "path", "_session_id": "s", "_turn_id": "t", "knowledge_point_id": "point"}
    assert authorize_tool(server, {"name": "mastery_quiz", "args": args})
    shown[0] = False
    assert lesson_call(server, "options", {"goal": "speed"})["activePresentations"] == []
    assert not authorize_tool(server, {"name": "mastery_quiz", "args": args})


def test_selected_example_receipt_follows_history_without_rewriting_it():
    from services.courses.engine.deeptutor.mastery_gateway import (
        _append_selected_example,
    )

    history = [{"role": "system", "content": "rules"},
               {"role": "assistant", "content": "Показ не удался."},
               {"role": "user", "content": "Задание по этому примеру."}]
    body = {"messages": list(history)}
    server = SimpleNamespace(lesson_example_id="private-id", lesson_selected_context={
        "presentationId": "private-id", "kind": "motion.linear", "template": "physics.ruler@1",
        "data": {"t": [0, 6], "x": [0, 10]}, "address": {"interval": [0, 6]},
        "lastObservation": {"address": {"time": 3}, "parts": ["ruler"]}, "lastShownParts": ["ruler"]})
    _append_selected_example(body, server)
    assert body["messages"][:-1] == history
    receipt = body["messages"][-1]["content"]
    assert "private-id" not in receipt
    assert '"interval": [0, 6]' in receipt and '"time": 3' in receipt


def test_mcp_schema_is_narrowed_to_issued_references():
    from services.courses.engine.deeptutor.mastery_gateway import _project_tools

    def schema(name):
        return {"type": "function", "function": {"name": name, "parameters": {
            "type": "object", "properties": {k: {"type": "string"} for k in
                ("requestKey", "operation", "contextVersion", "optionId", "presentationId", "revision")}}}}

    options = {"o": {"id": "o", "contextVersion": "v", "requestKey": "k", "operation": "physics.ruler@1"}}
    known = {"p": {"type": "object", "status": "shown", "revision": 2, "requestKey": "r"}}
    tools = _project_tools([schema("mcp_persea_lesson_present"), schema("mcp_persea_lesson_observe")],
                           set(), True, options=options, known=known)
    props = tools[0]["function"]["parameters"]["properties"]
    assert props["optionId"]["enum"] == ["o"]
    assert "requestKey" not in props
    assert "presentationId" not in props
    assert tools[1]["function"]["parameters"]["properties"]["presentationId"]["enum"] == ["p"]


@pytest.mark.parametrize(("enabled", "presentations"), [(False, ()), (True, ()), (True, ("object1",))])
def test_projected_quiz_schema_is_valid(enabled, presentations):
    from jsonschema import Draft202012Validator

    from services.courses.engine.deeptutor.mastery_gateway import _project_tools

    fields = ("knowledge_point_id", "question", "expected_answer", "question_type", "explanation", "difficulty")
    tool = {"type": "function", "function": {"name": "mastery_quiz", "parameters": {
        "type": "object", "properties": {k: {"type": "string"} for k in fields},
        "required": ["question"]}}}
    schema = _project_tools([tool], {"point"}, enabled, presentations)[0]["function"]["parameters"]
    Draft202012Validator.check_schema(schema)
    assert ("presentation_id" in schema["properties"]) == bool(enabled and presentations)
    assert schema["required"].count("presentation_id") == int(bool(enabled and presentations))
