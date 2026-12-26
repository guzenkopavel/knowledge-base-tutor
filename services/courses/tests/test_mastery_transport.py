"""Native HTTP/WS protocol tests using a scripted loopback model."""
import hashlib
import json
import runpy
import subprocess
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from websockets.sync.client import connect

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor import mastery
from services.courses.engine.deeptutor.guard import SourceFragment


def test_control_turns_cannot_assess_a_text_prompt():
    from services.courses.engine.deeptutor.mastery_gateway import _study_tools
    from services.courses.engine.deeptutor.tool_gate import authorize_tool

    guard = synthetic_guard()
    server = SimpleNamespace(lesson_guard=guard, lesson_binding="binding", lesson_mode="study",
        lesson_operation="command", lesson_path_id="path", lesson_session_id="session",
        lesson_turn_id="turn", lesson_points={"point"}, lesson_assess_point="point")
    state = {"text_prompt": {"action_id": "a"}, "pending_question": None, "active_action": None}
    request = {"name": "mastery_assess", "args": {"_mastery_path_id": "path",
        "_session_id": "session", "_turn_id": "turn", "knowledge_point_id": "point", "passed": True}}
    for content in ("Offer an independent diagnostic task", "Продолжи занятие.",
                    "Предложи карточку задания", "Уточни следующий шаг"):
        server.lesson_assess_allowed = mastery._allow_text_assessment(False, state, content)
        assert "mastery_assess" not in _study_tools(server, guard)
        assert not authorize_tool(server, request)
    assert not mastery._allow_text_assessment(True, state, "ответ", assessment_guidance={})
    assert not mastery._allow_text_assessment(True, {**state, "pending_question": {"id": "q"}}, "ответ")
    server.lesson_assess_allowed = mastery._allow_text_assessment(True, state, "Скорость 3 м/с")
    assert "mastery_assess" in _study_tools(server, guard)
    assert authorize_tool(server, request)
    assert "mastery_quiz" in _study_tools(server, guard)


def test_terminal_failure_and_unproven_legacy_receipts_are_not_success():
    assert mastery._terminal({"type": "error", "metadata": {
        "turn_terminal": True, "status": "failed"}}) == "failing"
    assert mastery._terminal({"type": "done", "metadata": {"status": "completed"}},
                             {"status": "failing"}) == "failed"
    assert mastery._terminal({"type": "done", "metadata": {}}) == "unknown"
    data = {"current_command": "c", "commands": {"c": {"status": "ready", "turn_id": "t"}},
            "terminal": {"turn_id": "t"}}
    assert mastery._legacy_uncertain(data)
    data["terminal"]["status"] = "completed"
    assert not mastery._legacy_uncertain(data)


def test_failed_reply_content_never_becomes_visible_on_later_success():
    def event(command, text):
        return {"type": "content", "data": {"command_id": mastery._id("b", "command", command),
                                           "turn_id": mastery._id("b", "turn", "t"), "text": text}}
    data = {"commands": {"first": {"status": "ready", "turn_id": "t"},
                         "failed": {"status": "failed", "turn_id": "t"},
                         "later": {"status": "ready", "turn_id": "t"}},
            "events": [event("first", "Первый вопрос"), event("failed", "Черновик"),
                       event("later", "Продолжение")]}
    visible = mastery._visible_events("b", data)
    assert [e["data"]["text"] for e in visible] == ["Первый вопрос", "Продолжение"]
    assert all("command_id" not in e["data"] for e in visible)


def test_structured_source_descriptors_are_rechecked_and_strict():
    from services.courses.engine.deeptutor.guard import GuardDenied
    from services.courses.engine.deeptutor.mastery_gateway import _tool_options

    option = {"source": {"id": "F1", "revision": 1, "digest": "a" * 64},
              "kind": "motion.linear", "units": ["s", "m"],
              "actions": ["seek"], "limits": {"maxPoints": 100}}
    options = [option]
    guard = replace(synthetic_guard(), tool_options=lambda: options)
    assert _tool_options(guard) == [option]
    options[:] = [{**option, "data": [1, 2]}]
    with pytest.raises(GuardDenied):
        _tool_options(guard)
    def revoked():
        raise PermissionError
    with pytest.raises(GuardDenied):
        _tool_options(replace(guard, tool_options=revoked))


def test_reviewed_catalog_descriptors_are_accepted():
    from services.courses.engine.deeptutor.mastery_gateway import _tool_options
    from services.courses.learning import tool_catalog as catalog
    from services.courses.learning.tool_sources import REVIEWED, reference

    caps = frozenset({"manual-frames", "numeric-position", "static-plot", "input.interval",
                      "input.event", "case.view", "input.text"})
    ctx = catalog.Context(("a", "b", "c"), "binding", 1, "current", "current", "current",
                          "training", caps, frozenset(catalog.TOOLS))
    options = []
    for (collection, obj, revision), (_, data) in REVIEWED.items():
        ref = reference({"collectionId": collection, "objectId": obj, "revision": revision})
        actions = sorted({action for tool in catalog.TOOLS.values() for action in tool.actions
                          if catalog.search(action, data["kind"], ctx)})
        options.append({"source": ref, "kind": data["kind"], "actions": actions,
                        "units": ["s", "m"] if data["kind"] == "motion.linear" else ["local-clock"],
                        "limits": {"maxPoints": 100} if data["kind"] == "motion.linear" else {"maxEvents": 100}})
    assert len(options) >= 3
    assert _tool_options(replace(synthetic_guard(), tool_options=lambda: options)) == options


def test_native_tool_schema_matches_execution_gate():
    from services.courses.engine.deeptutor.mastery_gateway import _project_tools

    tool = {"type": "function", "function": {"name": "mastery_quiz", "parameters": {
        "type": "object", "properties": {
            "visual": {"type": "object"}, "knowledge_point_id": {"type": "string"},
            "question": {"type": "string"}, "questions": {"type": "array", "items": {
                "type": "object", "properties": {"knowledge_point_id": {"type": "string"},
                                                "visual": {"type": "object"}},
                "required": ["knowledge_point_id", "visual"]}}}, "required": ["question"]}}}
    projected = _project_tools([tool], {"point"})[0]["function"]["parameters"]
    assert "visual" not in projected["properties"]
    assert projected["properties"]["knowledge_point_id"]["enum"] == ["point"]
    item = projected["properties"]["questions"]["items"]
    assert item["required"] == ["knowledge_point_id"]
    assert item["properties"]["knowledge_point_id"]["enum"] == ["point"]
    assert "visual" in tool["function"]["parameters"]["properties"]


def test_snipped_status_is_scoped_and_unknown_text_is_denied():
    from services.courses.engine.deeptutor.mastery_gateway import _compact_status

    def body(content):
        return {"messages": [
            {"role": "assistant", "tool_calls": [{"id": "c", "function": {"name": "mastery_status"}}]},
            {"role": "tool", "tool_call_id": "c", "content": content}]}

    request = body("[earlier tool result snipped to stay within context window; "
                   "call the same tool again if the content is still needed]")
    _compact_status(request, lambda: {"status": "active", "next": {
        "knowledge_point_id": "current", "private_answer": "hidden"}})
    projected = json.loads(request["messages"][1]["content"])
    assert projected["next"] == {"knowledge_point_id": "current"}
    assert "projection" in projected
    from services.courses.engine.deeptutor.guard import GuardDenied
    with pytest.raises(GuardDenied):
        _compact_status(body("unexpected non-json"))


def test_status_projects_subject_names_without_internal_labels():
    from services.courses.engine.deeptutor.mastery_gateway import _compact_status

    body = {"messages": [
        {"role": "assistant", "tool_calls": [{"id": "c", "function": {"name": "mastery_status"}}]},
        {"role": "tool", "tool_call_id": "c", "content": json.dumps({
            "status": "active", "next": {"knowledge_point_id": "p", "knowledge_point_name": "Время остановки",
            "knowledge_point_type": "procedure", "module_id": "m", "module_name": "Движение"}})}]}
    _compact_status(body)
    assert json.loads(body["messages"][1]["content"])["next"] == {
        "knowledge_point_id": "p", "lesson": "Движение", "focus": "Время остановки"}


def test_native_status_then_card_through_guarded_gateway(tmp_path, monkeypatch):
    import httpx

    from services.courses.engine.deeptutor import mastery_gateway as gateway

    calls = []
    async def infer(_guard, _binding, body):
        calls.append(body)
        if len(calls) == 1:
            name, args = "mastery_status", {}
        else:
            status = next(json.loads(m["content"]) for m in body["messages"]
                          if m["role"] == "tool" and m["content"].startswith("{"))
            name, args = "mastery_quiz", {
                "knowledge_point_id": status["next"]["knowledge_point_id"],
                "question": "За 6 секунд пройдено 10 метров. Какова средняя скорость?",
                "expected_answer": "1,67 м/с", "question_type": "short"}
        delta = {"role": "assistant", "content": "", "tool_calls": [{
            "index": 0, "id": "call_" + str(len(calls)), "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}
        chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
                  {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 10,
                                            "total_tokens": 110}}]
        raw = "".join("data: " + json.dumps(c, ensure_ascii=False) + "\n\n" for c in chunks)
        return httpx.Response(200, content=(raw + "data: [DONE]\n\n").encode(),
                              headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(gateway, "_infer", infer)
    adapter = mastery.MasteryAdapter(tmp_path, guard=synthetic_guard())
    try:
        adapter.create("binding", {"title": "Ф6", "objectives": [{"title": "Скорость"}]})
        first = adapter.turn("binding", command_id="start", content="Дай задачу с полем ответа.")
        assert first["status"] == "ready" and first["state"]["pending_question"], first["status"]
        assert len(calls) >= 2
    finally:
        for key in list(mastery._LIVE):
            mastery._close(key)


def test_native_execution_gate_denies_direct_loaded_and_revoked(tmp_path):
    from services.courses.engine.deeptutor import sandbox
    from services.courses.engine.deeptutor.tool_gate import tool_gate
    calls = []
    guard = replace(synthetic_guard("authoring"), authorize=lambda b, stage, g: calls.append(stage) or stage != "tool_execute")
    server = SimpleNamespace(lesson_guard=guard, lesson_binding="binding", lesson_mode="study",
                             lesson_operation="command", lesson_path_id="topic",
                             lesson_session_id="session", lesson_turn_id="turn", lesson_points={"point"})
    source = sandbox.verified_source(tmp_path)
    home = tmp_path / "private"
    home.mkdir()
    root = sandbox.installation()
    script = Path("services/courses/engine/deeptutor/supervise.py").resolve()
    code = """
import asyncio, runpy
runpy.run_path(SCRIPT)['install_tool_gate']()
from deeptutor.capabilities.mastery.tools import MasteryBuildTool, MasteryQuizTool
from deeptutor.runtime.registry.tool_registry import ToolRegistry
async def main():
    attempts = [
      MasteryBuildTool().execute(_mastery_path_id='topic', _mastery_session_mode='outline'),
      MasteryQuizTool().execute(_mastery_path_id='topic', _session_id='session', _turn_id='turn',
                                _mastery_session_mode='study', knowledge_point_id='point'),
      ToolRegistry().execute('unknown_tool'),
    ]
    for attempt in attempts:
        try:
            await attempt
        except PermissionError:
            continue
        raise AssertionError('tool executed')
asyncio.run(main())
""".replace("SCRIPT", repr(str(script)))
    with tool_gate(server) as (port, token):
        env = {"HOME": str(home), "DEEPTUTOR_HOME": str(home), "PYTHONPATH": str(source),
               "PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin",
               "PERSEA_TOOL_GATE_URL": f"http://127.0.0.1:{port}/authorize",
               "PERSEA_TOOL_GATE_TOKEN": token}
        argv = sandbox.command([str(root / "venv/bin/python"), "-B", "-c", code], home=home,
                               root=root, source=source, server_port=None, gateway_port=None,
                               tool_port=port, script=script)
        result = subprocess.run(argv, check=False, env=env, cwd=home, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stderr
    assert "tool_execute" in calls


def test_tool_gate_checks_scope_arguments_and_single_card_receipt():
    from services.courses.engine.deeptutor.tool_gate import authorize_tool
    server = SimpleNamespace(lesson_guard=synthetic_guard("authoring"), lesson_binding="binding",
        lesson_mode="study", lesson_operation="command", lesson_path_id="path",
        lesson_session_id="session", lesson_turn_id="turn", lesson_points={"point"},
        lesson_card_submission={"question_id": "q", "answer": "4"})
    identity = {"_mastery_path_id": "path", "_session_id": "session", "_turn_id": "turn"}
    quiz_request = {"name": "mastery_quiz", "args": {**identity, "knowledge_point_id": "point"}}
    assert authorize_tool(server, quiz_request)
    for change in ({"_mastery_path_id": "other"}, {"_session_id": "other"},
                   {"_turn_id": "other"}, {"knowledge_point_id": "other"}, {"extra": "value"}):
        assert not authorize_tool(server, {"name": "mastery_quiz", "args": {**quiz_request["args"], **change}})
    assert not authorize_tool(server, {"name": "mastery_build", "args": identity})
    assert not authorize_tool(server, {"name": "unknown", "args": identity})
    assert not authorize_tool(server, {"name": "mastery_grade", "args": {
        **identity, "question_id": "other", "answer": "x"}})
    assess = {"name": "mastery_assess", "args": {
        **identity, "knowledge_point_id": "point", "passed": True}}
    assert not authorize_tool(server, assess)
    server.lesson_assess_allowed, server.lesson_assess_point = True, "point"
    assert authorize_tool(server, assess)
    assert not authorize_tool(server, {**assess, "args": {**assess["args"], "knowledge_point_id": "other"}})
    grade = {"name": "mastery_grade", "direct": True,
             "args": {**identity, "question_id": "q", "answer": "4"}}
    assert not authorize_tool(server, {**grade, "args": {**grade["args"], "answer": "5"}})
    assert authorize_tool(server, grade)
    assert not authorize_tool(server, grade)


def test_sandbox_denies_fresh_sibling_and_external_process(tmp_path):
    from services.courses.engine.deeptutor import sandbox
    source = sandbox.verified_source(tmp_path)
    root = sandbox.installation()
    home = tmp_path / "private"
    home.mkdir()
    sibling = tmp_path / "new-private-file"
    script = Path("services/courses/engine/deeptutor/supervise.py").resolve()
    code = """
import subprocess
from pathlib import Path
try:
    Path(SIBLING).read_text()
except PermissionError:
    pass
else:
    raise AssertionError('sibling readable')
try:
    subprocess.run(['/bin/sh', '-c', 'exit 0'], check=True)
except PermissionError:
    pass
else:
    raise AssertionError('shell executable')
Path('allowed').write_text('ok')
""".replace("SIBLING", repr(str(sibling)))
    argv = sandbox.command([str(root / "venv/bin/python"), "-B", "-c", code], home=home,
                           root=root, source=source, server_port=None, gateway_port=None, script=script)
    sibling.write_text("synthetic")
    result = subprocess.run(argv, check=False, cwd=home, env={"HOME": str(home), "PYTHONPATH": str(source)},
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert (home / "allowed").read_text() == "ok"


def test_gateway_scopes_source_and_rechecks_revocation(monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import httpx

    from services.courses.engine.deeptutor import mastery_gateway as gateway
    received = []
    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}}).encode())
    def source(text, fragment):
        return SourceFragment("collection", "object", "revision", fragment, "explain",
                              text, hashlib.sha256(text.encode()).hexdigest())
    active, hidden = source("Разрешённая опора", "a"), source("Опора другой цели", "b")
    allowed = [True]
    guard = replace(synthetic_guard(), sources=(active, hidden), selected=(active.key,),
                    authorize=lambda *_: allowed[0])
    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream:
        thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        thread.start()
        monkeypatch.setattr(gateway.local_model, "URL", f"http://127.0.0.1:{upstream.server_port}/v1/chat/completions")
        try:
            with gateway.mastery_gateway() as (profile, server, _):
                server.lesson_guard, server.lesson_binding = guard, "binding"
                server.lesson_operation, server.lesson_mode = "command", "study"
                server.lesson_learner_context = {"goal": "Самостоятельно наблюдать за тележкой"}
                body = {"model": gateway.local_model.MODEL, "messages": [{"role": "user", "content": "Урок"}],
                        "tools": [{"type": "function", "function": {"name": "mastery_status"}},
                                  {"type": "function", "function": {"name": "unknown_tool"}}]}
                headers = {"Authorization": "Bearer " + profile["api_key"]}
                with httpx.Client(trust_env=False) as client:
                    assert client.post(profile["base_url"] + "/chat/completions", json=body, headers=headers).status_code == 200
                    title = {**body, "messages": [{"role": "system", "content":
                             "You generate a concise, descriptive title for a conversation. Output only the title."}]}
                    assert client.post(profile["base_url"] + "/chat/completions", json=title, headers=headers).status_code == 403
                    assert len(received) == 1
                    assert active.text in json.dumps(received, ensure_ascii=False)
                    assert "Самостоятельно наблюдать за тележкой" in json.dumps(received, ensure_ascii=False)
                    assert "address the learner directly" in json.dumps(received, ensure_ascii=False)
                    assert hidden.text not in json.dumps(received, ensure_ascii=False)
                    assert [t["function"]["name"] for t in received[-1]["tools"]] == ["mastery_status"]
                    server.lesson_diagnostic = True
                    assert client.post(profile["base_url"] + "/chat/completions", json=body, headers=headers).status_code == 200
                    assert active.text not in json.dumps(received[-1], ensure_ascii=False)
                    assert hidden.text not in json.dumps(received[-1], ensure_ascii=False)
                    server.lesson_diagnostic = False
                    server.lesson_mode = "help"
                    assert client.post(profile["base_url"] + "/chat/completions", json=body, headers=headers).status_code == 200
                    assert "tools" not in received[-1]
                    server.lesson_guard = replace(guard, purpose="intent", tools=frozenset(), sources=(), selected=())
                    server.lesson_mode = "intent"
                    server.lesson_teaching_language = "ru"
                    assert client.post(profile["base_url"] + "/chat/completions", json=body, headers=headers).status_code == 200
                    assert "tools" not in received[-1]
                    server.lesson_guard, server.lesson_mode = guard, "study"
                    server.lesson_scope_check = lambda: False
                    assert client.post(profile["base_url"] + "/chat/completions", json=body, headers=headers).status_code == 200
                    assert active.text not in json.dumps(received[-1], ensure_ascii=False)
                    assert hidden.text not in json.dumps(received[-1], ensure_ascii=False)
                    assert "tools" not in received[-1]
                    allowed[0] = False
                    assert client.post(profile["base_url"] + "/chat/completions", json=body, headers=headers).status_code == 403
                    assert len(received) == 5
        finally:
            upstream.shutdown()


def test_current_learner_context_deduplicates_only_exact_topic_copy():
    from services.courses.engine.deeptutor import mastery_gateway as gateway

    learner = {"goal": "Наблюдать самостоятельно"}
    encoded = json.dumps(learner, ensure_ascii=False, separators=(",", ":"))
    body = {"messages": [{"role": "system", "content": "Правила\nКонтекст ученика: " + encoded},
                         {"role": "user", "content": "Начнём"}]}
    gateway._append_learner_context(body, SimpleNamespace(lesson_learner_context=learner))
    assert body["messages"][0]["content"] == "Правила"
    assert sum(m["content"].count(encoded) for m in body["messages"]) == 1


def test_gateway_rejects_unknown_and_private_tool_arguments():
    from services.courses.engine.deeptutor.mastery_gateway import (
        _allowed_response,
        _draft_audit,
    )
    def response(name, args):
        return json.dumps({"choices": [{"message": {"tool_calls": [{"type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}]}}]}).encode()
    assert not _allowed_response(response("unknown_tool", {}), False, {"mastery_status"})
    assert not _allowed_response(response("mastery_status", {"_mastery_path_id": "other"}), False, {"mastery_status"})
    assert _allowed_response(response("mastery_status", {}), False, {"mastery_status"})
    raw = {"modules": [{"name": "График", "materials": ["S01", "S0"]}]}
    payload = json.dumps({"choices": [{"message": {"content": json.dumps(raw)}}]}).encode()
    assert _draft_audit(payload) == [{"name": "График", "materials": ["S01", "S0"]}]


def test_gateway_revokes_inflight_without_delivering(monkeypatch):
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import httpx

    from services.courses.engine.deeptutor import mastery_gateway as gateway
    settled = []
    class Slow(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(0.4)
            try:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"choices":[]}')
            except OSError:
                pass
    guard = replace(synthetic_guard(), authorize=lambda b, stage, g: stage != "model_running",
                    settle=lambda b, request, usage: settled.append(usage))
    monkeypatch.setattr(gateway, "_RECHECK_SECONDS", 0.05)
    with ThreadingHTTPServer(("127.0.0.1", 0), Slow) as upstream:
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        monkeypatch.setattr(gateway.local_model, "URL", f"http://127.0.0.1:{upstream.server_port}/chat")
        try:
            with gateway.mastery_gateway() as (profile, server, _):
                server.lesson_guard, server.lesson_binding = guard, "binding"
                server.lesson_operation = "command"
                with httpx.Client(trust_env=False) as client:
                    response = client.post(profile["base_url"] + "/chat/completions",
                        headers={"Authorization": "Bearer " + profile["api_key"]},
                        json={"model": gateway.local_model.MODEL, "messages": [{"role": "user", "content": "test"}]})
                    assert response.status_code == 403
                    assert settled == [None]
        finally:
            upstream.shutdown()


def test_local_model_deadline_does_not_retry(monkeypatch):
    import asyncio
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import httpx

    from services.courses.engine.deeptutor import mastery_gateway as gateway

    calls = []

    class Slow(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            calls.append(1)
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(0.4)

    monkeypatch.setattr(gateway, "_LOCAL_MODEL_SECONDS", 0.12)
    monkeypatch.setattr(gateway, "_RECHECK_SECONDS", 0.03)
    with ThreadingHTTPServer(("127.0.0.1", 0), Slow) as upstream:
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        monkeypatch.setattr(gateway.local_model, "URL", f"http://127.0.0.1:{upstream.server_port}/chat")
        try:
            with pytest.raises((TimeoutError, httpx.ReadTimeout)):
                asyncio.run(gateway._infer(synthetic_guard(), "binding", {"messages": []}))
            assert calls == [1]
        finally:
            upstream.shutdown()


def test_draft_lost_response_is_not_resubmitted(tmp_path, monkeypatch):
    import httpx
    adapter = mastery.MasteryAdapter(tmp_path, guard=synthetic_guard("authoring"))
    data = {}
    class API:
        calls = 0
        def post(self, *args, **kwargs):
            self.calls += 1
            assert kwargs["timeout"] == 210
            raise httpx.ReadTimeout("lost")
    api = API()
    @contextmanager
    def binding(_):
        yield str(tmp_path), tmp_path / "journal.json", data, (api, 0, SimpleNamespace())
    monkeypatch.setattr(adapter, "_binding", binding)
    monkeypatch.setattr(adapter, "_check", lambda *_: None)
    args = {"command_id": "draft", "name": "Физика", "goal": "Изучить движение"}
    assert adapter.read_draft("binding", "draft")["status"] == "absent"
    assert adapter.draft("binding", **args)["status"] == "unknown"
    assert adapter.read_draft("binding", "draft")["status"] == "unknown"
    assert adapter.draft("binding", **args)["status"] == "unknown"
    assert api.calls == 1


def test_missing_build_intent_can_resume(tmp_path, monkeypatch):
    from services.courses.engine.deeptutor import mastery_authoring
    adapter = mastery.MasteryAdapter(tmp_path, guard=synthetic_guard("authoring"))
    topic = {"title": "Движение", "objectives": [{"id": "goal", "title": "Вычислять скорость"}]}
    assert adapter.read("binding")["authoring"]["status"] == "absent"
    invoke = mastery_authoring._invoke
    def before_build(*args):
        raise OSError("crash_before_build")
    monkeypatch.setattr(mastery_authoring, "_invoke", before_build)
    with pytest.raises(OSError, match="crash_before_build"):
        adapter.prepare("binding", topic)
    monkeypatch.setattr(mastery_authoring, "_invoke", invoke)
    assert adapter.read("binding")["authoring"]["status"] == "absent"
    assert adapter.prepare("binding", topic)["authoring"]["status"] == "complete"


def test_native_authoring_source_and_recovery(tmp_path, monkeypatch):
    from services.courses.engine.deeptutor import mastery_authoring
    text = "График показывает зависимость расстояния от времени."
    source = SourceFragment("collection", "object", "revision", "fragment", "author",
                            text, hashlib.sha256(text.encode()).hexdigest())
    guard = replace(synthetic_guard("authoring"), sources=(source,), selected=(source.key,))
    adapter = mastery.MasteryAdapter(tmp_path, guard=guard)
    topic = {"title": "Движение", "objectives": [
        {"id": "second", "title": "Чтение графика", "source_refs": [source.key],
         "prerequisite_ids": ["first"], "required_visual_tasks": ["table_graph"]},
        {"id": "first", "title": "Чтение графика", "source_refs": [source.key],
         "required_visual_tasks": ["table_graph"]},
    ]}
    invoke = mastery_authoring._invoke
    def lost_receipt(folder, request, worker):
        result = invoke(folder, request, worker)
        if not request.get("_plan_only"):
            raise OSError("lost_receipt")
        return result
    monkeypatch.setattr(mastery_authoring, "_invoke", lost_receipt)
    result = adapter.prepare("outline", topic)
    assert result["authoring"]["status"] == "complete", result
    points = {p["client_ref"]: p for m in result["state"]["map"] for p in m["knowledge_points"]}
    assert points["second"]["prerequisite_ids"] == [points["first"]["id"]]
    assert points["second"]["source_refs"] == [source.key]
    assert points["first"]["required_visual_tasks"] == ["table_graph"]
    active = next(m for m in result["state"]["map"] if m["id"] == result["state"]["active_module_id"])
    assert active["client_ref"] == "first"
    # New process ownership reads the receipt and saved native map without rebuilding.
    recovered = adapter.read("outline")
    assert recovered["authoring"]["status"] == "complete"
    assert recovered["state"] == result["state"]
    folder = tmp_path / mastery._digest("outline")
    with adapter._binding("outline") as (_, journal, data, (api, *_)):
        native_topic = mastery._http(api, "topics/" + data["path_id"])
        assert native_topic["learner_profile"]["target_level"] == "Чтение графика"
        invoke(folder, {"path": data["path_id"], "session": "test-session", "turn": "test-turn",
                        "target": "Подтверждённая цель ученика"}, "mastery_profile_worker.py")
    assert adapter.prepare("outline", topic)["authoring"]["status"] == "complete"
    with adapter._binding("outline") as (_, _, data, (api, *_)):
        assert mastery._http(api, "topics/" + data["path_id"])["learner_profile"]["target_level"] == "Подтверждённая цель ученика"
    journal = folder / "journal.json"
    data = json.loads(journal.read_text())
    refs = list(data["native_refs"].values())
    refs[0]["client_ref"], refs[1]["client_ref"] = refs[1]["client_ref"], refs[0]["client_ref"]
    mastery._save(journal, data)
    assert adapter.read("outline")["authoring"]["status"] == "incomplete"


def test_profile_initialization_recovers_after_build(tmp_path, monkeypatch):
    from services.courses.engine.deeptutor import mastery_authoring
    adapter = mastery.MasteryAdapter(tmp_path, guard=synthetic_guard("authoring"))
    topic = {"title": "Движение", "objectives": [{"id": "goal", "title": "Вычислять скорость"}]}
    profile = mastery_authoring._profile
    def interrupted(*args):
        raise OSError("crash_after_build")
    monkeypatch.setattr(mastery_authoring, "_profile", interrupted)
    with pytest.raises(OSError, match="crash_after_build"):
        adapter.prepare("binding", topic)
    monkeypatch.setattr(mastery_authoring, "_profile", profile)
    assert adapter.read("binding")["authoring"]["status"] == "complete"
    with adapter._binding("binding") as (_, _, data, (api, *_)):
        assert mastery._http(api, "topics/" + data["path_id"])["learner_profile"]["target_level"] == "Вычислять скорость"


@pytest.fixture
def native(tmp_path, monkeypatch):
    experiment = runpy.run_path("KnowledgeBase/discovery/experiments/persea-deeptutor-dialogue.py")
    original_close = mastery._close
    servers = []

    @contextmanager
    def gateway():
        with experiment["scripted_gateway"]() as value:
            servers.append(value[1])
            yield value

    monkeypatch.setattr(mastery, "mastery_gateway", gateway)
    # Keep the same isolated native process through the test.
    monkeypatch.setattr(mastery, "_close", lambda key: None)
    adapter = mastery.MasteryAdapter(tmp_path, guard=synthetic_guard())
    topic = {"title": "Ф6", "description": "Движение", "objectives": [
        {"title": "Средняя путевая скорость", "description": "Вычислить среднюю путевую скорость"}
    ]}
    created = adapter.create("binding", topic)
    journal = json.loads((tmp_path / mastery._digest("binding") / "journal.json").read_text())
    point = journal["path_id"] + "_m0_kp0"
    try:
        yield adapter, servers[0], point, created, topic
    finally:
        for key in list(mastery._LIVE):
            original_close(key)


def quiz(server, point):
    server.planned = ("mastery_quiz", {
        "knowledge_point_id": point, "question_type": "short",
        "question": "За 6 секунд пройдено 10 метров. Какова средняя путевая скорость?",
        "expected_answer": "1,67 м/с", "explanation": "Раздели путь на время."
    })


def test_card_submission_and_idempotency(native):
    adapter, server, point, created, topic = native
    assert created["status"] == "ready"
    assert adapter.create("binding", topic)["state"] == created["state"]
    quiz(server, point)
    first = adapter.turn("binding", command_id="start", content="Дай задачу на скорость.")
    assert first["status"] == "ready"
    q = first["state"]["pending_question"]
    assert q and "1,67" not in json.dumps(first, ensure_ascii=False)
    assert point not in json.dumps(first, ensure_ascii=False)
    assert adapter.turn("binding", command_id="start", content="Дай задачу на скорость.") == first
    with pytest.raises(ValueError, match="command_conflict"):
        adapter.turn("binding", command_id="start", content="Другое")
    answer = {"question_id": q["question_id"], "text": "1,67 м/с"}
    result = adapter.turn("binding", command_id="answer", content="", mastery_answer=answer)
    assert len(result["state"]["attempts"]) == 1
    assert result["state"]["pending_question"] is None
    assert adapter.recover("binding", command_id="answer")["state"] == result["state"]
    assert adapter.recover("binding", command_id="missing")["status"] == "unknown"
    assert len({e["event_id"] for e in result["events"]}) == len(result["events"])


@pytest.mark.parametrize("cut", ["before", "session", "tool_result", "done"])
def test_replay_after_lost_stream(native, monkeypatch, cut):
    adapter, server, point, _, _ = native
    stream = adapter._stream
    triggered = False

    def interrupted(binding, journal, data, port, request):
        nonlocal triggered
        if triggered:
            return stream(binding, journal, data, port, request)
        triggered = True
        with connect(f"ws://127.0.0.1:{port}/ws", proxy=None) as ws:
            ws.send(json.dumps(dict(protocol_version="2.0", **request)))
            if cut == "before":
                # The server received the request, but the client lost its first event.
                ws.recv(timeout=60)
                return "unknown"
            while True:
                event = json.loads(ws.recv(timeout=60))
                adapter._record(binding, journal, data, event)
                if event["type"] == cut:
                    return "unknown"

    monkeypatch.setattr(adapter, "_stream", interrupted)
    quiz(server, point)
    partial = adapter.turn("binding", command_id="start", content="Дай задачу на скорость.")
    assert partial["status"] == "unknown"
    resumed = adapter.recover("binding", command_id="start")
    assert resumed["status"] == "ready"
    q = resumed["state"]["pending_question"]
    assert q
    answer = {"question_id": q["question_id"], "text": "1,67 м/с"}
    result = adapter.turn("binding", command_id="answer", content="", mastery_answer=answer)
    assert len(result["state"]["attempts"]) == 1
    assert len([e for e in result["events"] if e["type"] == "question"]) == 1


def test_ask_user_reply_in_same_turn(native):
    adapter, server, _, _, _ = native
    server.planned = ("ask_user", {"questions": [
        {"id": "units", "prompt": "В каких единицах ответить?",
         "options": [{"label": "м/с"}, {"label": "км/ч"}]},
        {"id": "detail", "prompt": "Нужно объяснение?",
         "options": [{"label": "Да"}, {"label": "Нет"}]},
    ]})
    first = adapter.turn("binding", command_id="ask", content="Уточни формат ответа.")
    assert first["status"] == "waiting_input", first
    action = first["state"]["active_action"]
    assert len(action["questions"]) == 2
    key = str(adapter.root / mastery._digest("binding"))
    live = mastery._LIVE[key]
    journal = Path(key) / "journal.json"
    saved = journal.read_bytes()
    adapter.read_schedule("binding")
    assert mastery._LIVE[key] is live
    assert journal.read_bytes() == saved
    assert adapter.read("binding")["status"] == "waiting_input"
    answers = {q["id"]: "м/с" if i == 0 else "Да" for i, q in enumerate(action["questions"])}
    result = adapter.turn("binding", command_id="reply", content="",
                          user_reply={"action_id": action["action_id"], "answers": answers})
    assert result["status"] == "ready"
    assert result["state"]["active_action"] is None
    assert not result["state"]["attempts"]
    with pytest.raises(ValueError, match="stale_action"):
        adapter.turn("binding", command_id="late", content="",
                     user_reply={"action_id": action["action_id"], "text": "Да"})


def test_help_preserves_native_ask_user_and_does_not_submit(native, monkeypatch):
    adapter, server, _, _, _ = native
    server.planned = ("ask_user", {"questions": [
        {"id": "unit", "prompt": "В каких единицах ответить?", "options": [{"label": "м/с"}]}]})
    first = adapter.turn("binding", command_id="ask", content="Уточни единицы.")
    action = first["state"]["active_action"]
    assert first["status"] == "waiting_input" and action
    requests = []
    request = mastery._request
    def observe(port, message, **kw):
        requests.append(message["type"])
        return request(port, message, **kw)
    monkeypatch.setattr(mastery, "_request", observe)
    server.plain_text = "Скорость показывает путь за единицу времени."
    help_result = adapter.help("binding", command_id="help", content="Объясни скорость.",
                               action_id=action["action_id"])
    assert help_result["status"] == "ready"
    assert adapter.recover_help("binding", command_id="help") == help_result
    assert adapter.help("binding", command_id="help", content="Объясни скорость.",
                        action_id=action["action_id"]) == help_result
    assert "submit_user_reply" not in requests
    assert adapter.read("binding")["state"]["active_action"] == action
    answer = adapter.turn("binding", command_id="answer", content="",
        user_reply={"action_id": action["action_id"], "text": "м/с"}, help_context=["help"])
    assert answer["status"] == "ready"
    assert requests.count("submit_user_reply") == 1
    assert answer["state"]["active_action"] is None
    with pytest.raises(ValueError, match="stale_help_context"):
        adapter.turn("binding", command_id="late", content="Продолжай.", help_context=["help"])


def test_existing_binding_accepts_confirmed_context_without_rebuilding(native):
    adapter, _server, _point, _, _ = native
    folder = adapter.root / mastery._digest("binding")
    journal = folder / "journal.json"
    old = json.loads(journal.read_text())
    old.pop("learner_context", None)
    mastery._save(journal, old)
    result = adapter.turn("binding", command_id="start-context", content="Начни занятие.",
                          learner_context={"goal": "Самостоятельно наблюдать за тележкой"})
    assert result["status"] == "ready"
    saved = json.loads(journal.read_text())
    assert saved["path_id"] == old["path_id"]
    assert saved["learner_context"]["goal"] == "Самостоятельно наблюдать за тележкой"
    with pytest.raises(ValueError, match="learner_context_conflict"):
        adapter.turn("binding", command_id="changed", content="Продолжай.",
                     learner_context={"goal": "Другая цель"})


def test_text_question_help_is_bound_to_completed_turn(native, monkeypatch):
    from services.courses.engine.deeptutor import mastery_help

    adapter, server, _, _, _ = native
    teacher_turn = "Тележка прошла десять метров. Скажите, какое значение скорости получилось?"
    server.text = teacher_turn
    first = adapter.turn("binding", command_id="text-question", content="Начни занятие.",
                         learner_context={"presentation": "Не раскрывай ответ."})
    state = first["state"]
    assert state["active_action"] is None and state["pending_question"] is None
    prompt = state["text_prompt"]
    journal = adapter.root / mastery._digest("binding") / "journal.json"
    assert json.loads(journal.read_text())["session_named"] is True
    assert "какое значение" in prompt["prompt"]
    stream = mastery_help._stream
    def inspect(adapter, binding, journal, data, port, command, request):
        context = json.loads(request["content"])
        assert context["teacher_turn"] == teacher_turn
        assert context["learner_context"]["presentation"] == "Не раскрывай ответ."
        return stream(adapter, binding, journal, data, port, command, request)
    monkeypatch.setattr(mastery_help, "_stream", inspect)
    server.text = server.plain_text = "Скорость показывает путь за единицу времени."
    help_result = adapter.help("binding", command_id="help-text", content="Объясни единицы.",
                               action_id=prompt["action_id"])
    assert help_result["status"] == "ready"
    assert adapter.read("binding")["state"]["text_prompt"] == prompt
    answer = adapter.turn("binding", command_id="answer-text", content="Пять метров в секунду.",
                          help_context=["help-text"])
    assert answer["status"] == "ready" and answer["state"]["text_prompt"] is None
    with pytest.raises(ValueError, match="stale_help"):
        adapter.help("binding", command_id="late-help", content="Объясни единицы.",
                     action_id=prompt["action_id"])


def test_native_receipt_shape(native):
    adapter, server, point, _, _ = native
    quiz(server, point)
    adapter.turn("binding", command_id="start", content="Дай задачу.")
    key = str(adapter.root / mastery._digest("binding"))
    api, _port, *_ = mastery._LIVE[key][1]
    journal = json.loads((Path(key) / "journal.json").read_text())
    sessions = api.get("topics/" + journal["path_id"] + "/sessions").json()
    assert [s["session_id"] for s in sessions["sessions"]] == [journal["session_id"]]
    sid = journal["session_id"]
    response = api.get(api.base_url.copy_with(path="/api/sessions/" + sid))
    response.raise_for_status()
    user = next(m for m in response.json()["messages"] if m["role"] == "user")
    assert user["metadata"]["client_submission_id"] == journal["commands"]["start"]["submission_id"]
    assert user["metadata"]["turn_id"] == journal["commands"]["start"]["turn_id"]


def test_revision_receipts_with_shared_base(native, monkeypatch):
    from services.courses.engine.deeptutor import mastery_revision as revisions

    original, *_ = native
    adapter = mastery.MasteryAdapter(original.root, guard=synthetic_guard("authoring"))
    topic = {"title": "Ф6", "objectives": [{"title": "Путь"}, {"title": "Время"}, {"title": "Скорость"}]}
    created = adapter.create("revision-binding", topic)
    order = [m["id"] for m in created["state"]["map"]]
    invoke = revisions._invoke
    calls = []

    def lose_receipt(folder, request):
        calls.append(request["action"])
        result = invoke(folder, request)
        assert result["success"], result
        raise OSError("receipt lost")

    monkeypatch.setattr(revisions, "_invoke", lose_receipt)
    lost = revisions.revise(adapter, "revision-binding", session_ref="session-a", command_id="p1",
                            action="preview", module_order=order[::-1])
    assert lost["status"] == "unknown"
    assert revisions.revise(adapter, "revision-binding", session_ref="session-a", command_id="p2",
                            action="preview", module_order=order[1:] + order[:1])["status"] == "unknown"
    first = revisions.recover_revision(adapter, "revision-binding", "p1", session_ref="session-a")
    assert first["status"] == "confirmed", first
    monkeypatch.setattr(revisions, "_invoke", invoke)
    second = revisions.revise(adapter, "revision-binding", session_ref="session-a", command_id="p2",
                              action="preview", module_order=order[1:] + order[:1])
    assert second["status"] == "confirmed", second
    assert first["receipt"]["base_revision"] == second["receipt"]["base_revision"]
    assert first["receipt"]["preview_id"] != second["receipt"]["preview_id"]
    with adapter._binding("revision-binding") as (_, _, data, (api, *_)):
        base = first["receipt"]["base_revision"]
        path = "progress/" + data["path_id"] + "/events"
        at_base = api.get(path, params={"after_revision": base}).json()["events"]
        overlap = api.get(path, params={"after_revision": base - 1}).json()["events"]
        assert not [e for e in at_base if e["event_type"] == "path.modules_previewed"]
        assert len([e for e in overlap if e["event_type"] == "path.modules_previewed"]) == 2
    with pytest.raises(ValueError, match="revision_session_mismatch"):
        revisions.revise(adapter, "revision-binding", session_ref="session-b", command_id="foreign",
                         action="commit", preview_id=first["receipt"]["preview_id"])
    with pytest.raises(ValueError, match="revision_session_mismatch"):
        revisions.recover_revision(adapter, "revision-binding", "p1", session_ref="session-b")
    monkeypatch.setattr(revisions, "_invoke", lose_receipt)
    commit = revisions.revise(adapter, "revision-binding", session_ref="session-a", command_id="commit",
                              action="commit", preview_id=first["receipt"]["preview_id"])
    assert commit["status"] == "unknown"
    confirmed = revisions.recover_revision(adapter, "revision-binding", "commit", session_ref="session-a")
    assert confirmed["status"] == "confirmed", confirmed
    assert revisions.revise(adapter, "revision-binding", session_ref="session-a", command_id="commit", action="commit",
                            preview_id=first["receipt"]["preview_id"]) == confirmed
    assert calls == ["preview", "commit"]
    state = adapter.read("revision-binding")["state"]
    assert [m["id"] for m in state["map"]] == order[::-1]
    assert state["path_revision"] == first["receipt"]["base_revision"] + 1


def test_private_personal_order_preserves_client_refs(native):
    original, *_ = native
    adapter = mastery.MasteryAdapter(original.root, guard=synthetic_guard("authoring"))
    topic = {"title": "Ф6", "objectives": [
        {"id": "path", "title": "Путь", "prerequisite_ids": [], "source_refs": []},
        {"id": "time", "title": "Время", "prerequisite_ids": [], "source_refs": []},
        {"id": "speed", "title": "Скорость", "prerequisite_ids": ["path"], "source_refs": []},
    ]}
    created = adapter.prepare("private-personal-order", topic)
    assert created["authoring"]["status"] == "complete", created
    state = created["state"]
    by_ref = {m["client_ref"]: m["id"] for m in state["map"]}
    order = [by_ref[k] for k in ("time", "path", "speed")]
    preview = adapter.revise("private-personal-order", session_ref="decision", command_id="preview",
                             action="preview", module_order=order, base_revision=state["path_revision"])
    assert preview["status"] == "confirmed", preview
    assert preview["receipt"]["proposed_module_order"] == order
    commit = adapter.revise("private-personal-order", session_ref="decision", command_id="commit",
                            action="commit", preview_id=preview["receipt"]["preview_id"],
                            base_revision=state["path_revision"])
    assert commit["receipt"]["current_matches"], commit
    assert [m["client_ref"] for m in commit["receipt"]["state"]["map"]] == ["time", "path", "speed"]
    assert adapter.recover_revision("private-personal-order", session_ref="decision",
                                    command_id="commit") == commit


def test_revision_content_preview_commit_and_stale_guard(native):
    original, *_ = native
    adapter = mastery.MasteryAdapter(original.root, guard=synthetic_guard("authoring"))
    created = adapter.create("edit-binding", {"title": "Ф6", "objectives": [
        {"title": "Путь"}, {"title": "Время"}]})
    state = created["state"]
    module = state["map"][0]
    point = module["knowledge_points"][0]["id"]
    edits = [{"module_id": module["id"], "rewrite": [
        {"knowledge_point_id": point, "name": "Пройденный путь", "type": "concept",
         "required_visual_tasks": ["table_graph"]}],
        "add": [{"name": "Единицы пути", "type": "memory"}]}]
    with pytest.raises(ValueError, match="stale_revision"):
        adapter.revise("edit-binding", session_ref="s", command_id="stale", action="preview",
                       modules=edits, base_revision=state["path_revision"] + 1)
    preview = adapter.revise("edit-binding", session_ref="s", command_id="preview",
        action="preview", modules=edits, base_revision=state["path_revision"])
    assert preview["status"] == "confirmed", preview
    receipt = preview["receipt"]
    assert receipt["changes"] and receipt["effects"] and receipt["expires_at"]
    assert adapter.read("edit-binding")["state"]["map"][0]["knowledge_points"][0]["name"] == "Путь"
    committed = adapter.revise("edit-binding", session_ref="s", command_id="commit",
                              action="commit", preview_id=receipt["preview_id"])
    assert committed["status"] == "confirmed", committed
    assert committed["receipt"]["current_matches"], committed
    points = committed["receipt"]["state"]["map"][0]["knowledge_points"]
    assert [p["name"] for p in points] == ["Пройденный путь", "Единицы пути"]
    assert points[0]["required_visual_tasks"] == ["table_graph"]
    assert adapter.recover_revision("edit-binding", session_ref="s", command_id="commit") == committed
    with pytest.raises(ValueError, match="preview_already_committed"):
        adapter.revise("edit-binding", session_ref="s", command_id="again",
                       action="commit", preview_id=receipt["preview_id"])


def test_revision_preserves_mapped_prerequisites(native):
    original, *_ = native
    adapter = mastery.MasteryAdapter(original.root, guard=synthetic_guard("authoring"))
    created = adapter.create("mapped-edit", {"title": "Ф6", "objectives": [
        {"id": "path", "title": "Путь"},
        {"id": "speed", "title": "Скорость", "prerequisite_ids": ["path"]}]})
    modules = created["state"]["map"]
    order = [m["id"] for m in modules]
    with pytest.raises(ValueError, match="prerequisite_order"):
        adapter.revise("mapped-edit", session_ref="s", command_id="bad",
                       action="preview", module_order=order[::-1])
    point = modules[0]["knowledge_points"][0]["id"]
    preview = adapter.revise("mapped-edit", session_ref="s", command_id="p", action="preview",
        modules=[{"module_id": order[0], "rewrite": [
            {"knowledge_point_id": point, "name": "Пройденный путь"}]}])
    assert preview["status"] == "confirmed", preview
    commit = adapter.revise("mapped-edit", session_ref="s", command_id="c",
        action="commit", preview_id=preview["receipt"]["preview_id"])
    assert commit["receipt"]["current_matches"], commit
    actual = commit["receipt"]["state"]["map"]
    assert actual[0]["knowledge_points"][0]["client_ref"] == "path"
    new_point = preview["receipt"]["point_replacements"][point]
    assert actual[0]["knowledge_points"][0]["id"] == new_point
    assert actual[1]["knowledge_points"][0]["prerequisite_ids"] == [new_point]
    assert adapter.read("mapped-edit")["state"]["map"] == actual


def test_unresolved_revision_does_not_resend(native, monkeypatch):
    from services.courses.engine.deeptutor import mastery_revision as revisions

    original, *_ = native
    adapter = mastery.MasteryAdapter(original.root, guard=synthetic_guard("authoring"))
    created = adapter.create("revision-binding", {"title": "Ф6", "objectives": [{"title": "Путь"}]})
    order = [m["id"] for m in created["state"]["map"]]
    calls = []

    def fail_before_send(folder, request):
        calls.append(request)
        raise OSError("outcome unknown")

    monkeypatch.setattr(revisions, "_invoke", fail_before_send)
    assert revisions.revise(adapter, "revision-binding", session_ref="session-a", command_id="p", action="preview",
                            module_order=order)["status"] == "unknown"
    assert revisions.recover_revision(adapter, "revision-binding", "p", session_ref="session-a")["status"] == "unknown"
    assert revisions.revise(adapter, "revision-binding", session_ref="session-a", command_id="p", action="preview",
                            module_order=order)["status"] == "unknown"
    assert len(calls) == 1


def test_gateway_rejects_unoffered_tools():
    from services.courses.engine.deeptutor.mastery_gateway import _allowed_response

    def event(name, index=0):
        return {"choices": [{"index": 0, "delta": {"tool_calls": [
            {"index": index, "type": "function", "function": {"name": name}}
        ]}}]}

    stream = lambda *rows: b"".join(b"data: " + json.dumps(r).encode() + b"\n\n" for r in rows)
    assert _allowed_response(stream(event("mastery_"), event("quiz")), True, {"mastery_quiz"})
    assert not _allowed_response(stream(event("mastery_quiz"), event("exec", 1)), True, {"mastery_quiz"})
    assert not _allowed_response(stream(event("load_tools")), True, set())


def test_answer_lost_before_done_and_cold_read(native, monkeypatch):
    import subprocess
    import sys

    adapter, server, point, _, _ = native
    quiz(server, point)
    first = adapter.turn("binding", command_id="begin", content="Дай задачу.")
    question = first["state"]["pending_question"]
    stream = adapter._stream

    def lose_after_send(binding, journal, data, port, request):
        if request["type"] != "start_turn" or "mastery_answer" not in request:
            return stream(binding, journal, data, port, request)
        with connect(f"ws://127.0.0.1:{port}/ws", proxy=None) as ws:
            ws.send(json.dumps(dict(protocol_version="2.0", **request)))
            while True:
                event = json.loads(ws.recv(timeout=60))
                adapter._record(binding, journal, data, event)
                if event["type"] == "tool_result":
                    return "unknown"

    monkeypatch.setattr(adapter, "_stream", lose_after_send)
    answer = {"question_id": question["question_id"], "text": "1,67 м/с"}
    lost = adapter.turn("binding", command_id="answer", content="", mastery_answer=answer)
    assert lost["status"] == "unknown"
    recovered = adapter.recover("binding", command_id="answer")
    assert recovered["status"] == "ready"
    assert len(recovered["state"]["attempts"]) == 1
    # A new interpreter has no monkeypatches and starts a fresh native process.
    for key in list(mastery._LIVE):
        stack, _ = mastery._LIVE.pop(key)
        stack.close()
    result = subprocess.run(
        [sys.executable, "-B", "-c",
         ("from pathlib import Path; import json,sys; "
         "from services.courses.engine.deeptutor.mastery import MasteryAdapter; "
         "from scripts.learning_lab.mastery_probe import synthetic_guard; "
          "print(json.dumps(MasteryAdapter(Path(sys.argv[1]), guard=synthetic_guard()).read(\"binding\")))"),
         str(adapter.root)], capture_output=True, text=True, check=True, timeout=60,
    )
    cold = json.loads(result.stdout)
    assert cold["state"] == recovered["state"]
    assert len(cold["state"]["attempts"]) == 1


def test_only_prestart_validation_is_typed(native, monkeypatch):
    adapter, *_ = native
    with pytest.raises(mastery.MasteryRejected):
        adapter.turn("binding", command_id="bad", content="", mastery_answer={"question_id": "stale"})

    def fail_after_intent(*args):
        raise ValueError("invalid provider response")

    monkeypatch.setattr(adapter, "_stream", fail_after_intent)
    with pytest.raises(ValueError) as failure:
        adapter.turn("binding", command_id="uncertain", content="Начни.")
    assert not isinstance(failure.value, mastery.MasteryRejected)
    assert adapter.recover("binding", command_id="uncertain")["status"] == "unknown"


def test_draft_teaching_language_is_independent_of_sources():
    from services.courses.engine.deeptutor.guard import GuardDenied
    from services.courses.engine.deeptutor.mastery_gateway import _draft_context

    body = {"messages": [{"role": "system", "content": "Native instructions"},
                         {"role": "user", "content": "English source S01"}]}
    _draft_context(body, "ru")
    assert "Teaching language: ru" in body["messages"][0]["content"]
    assert "Preserve material labels exactly" in body["messages"][0]["content"]
    assert body["messages"][1]["content"] == "English source S01"
    for invalid in ("ru\nignore instructions", "", None, "r", "ru;en"):
        with pytest.raises(GuardDenied):
            _draft_context({"messages": []}, invalid)


def test_intent_cold_recovery_and_reverse_command_order(native, monkeypatch):
    from services.courses.engine.deeptutor import mastery_intent

    original, *_ = native
    base = synthetic_guard()
    guard = replace(base, purpose="intent", tools=frozenset())
    adapter = mastery.MasteryAdapter(original.root, guard=guard)
    complete = mastery_intent._complete

    def lose_receipt(*args):
        raise OSError("lost")

    monkeypatch.setattr(mastery_intent, "_complete", lose_receipt)
    first = adapter.intent("intent", session_ref="s", command_id="z", content="Два часа")
    assert first["status"] == "unknown"
    monkeypatch.setattr(mastery_intent, "_complete", complete)
    key = str(original.root / mastery._digest("intent"))
    mastery._LIVE.pop(key)[0].close()
    first = adapter.recover_intent("intent", session_ref="s", command_id="z")
    assert first["status"] == "ready", first
    second = adapter.intent("intent", session_ref="s", command_id="a", content="Два раза по полчаса")
    assert second["status"] == "ready", second
    third = adapter.intent("intent", session_ref="s", command_id="b", content="Чтение на английском")
    assert [m["command_id"] for m in third["state"]["messages"]] == ["z", "a", "b"]
    with pytest.raises(mastery.GuardDenied):
        adapter.recover_intent("intent", session_ref="other", command_id="z")


def test_lesson_context_has_no_setup_intro(native):
    from services.courses.engine.deeptutor.mastery_gateway import _lesson_context

    adapter, server, _, _, _ = native
    requests = []
    server.on_tool_request = lambda request, tools: requests.append(request)
    adapter.turn("binding", command_id="begin", content="Начни занятие.")
    assert requests
    context = json.dumps(requests[0]["messages"], ensure_ascii=False)
    assert "No embedding model is selected" not in context
    assert "No web search provider is selected" not in context
    key = adapter.root / mastery._digest("binding") / "tutor/data/user/settings/interface.json"
    assert json.loads(key.read_text())["setup_intro_shown"] is True
    body = {"messages": [{"role": "system", "content": "Учебный контекст"},
                         {"role": "user", "content": "Начни занятие."}]}
    _lesson_context(body)
    assert "Web search and external services are unavailable" in body["messages"][0]["content"]
    assert body["messages"][1]["content"] == "Начни занятие."
