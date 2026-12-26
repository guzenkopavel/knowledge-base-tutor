import json
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor import mastery_gateway
from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.engine.deeptutor.mastery_gateway import _native_grade_wire


def test_native_grade_wire_requires_authorized_question_and_exact_answer():
    server = SimpleNamespace(lesson_guard=replace(synthetic_guard(), grade_max_output_tokens=2048), lesson_grade_submission={
        "question_ids": ["q"], "answers": {"q": "written answer"}})
    item = dict.fromkeys(("question_id", "knowledge_point_id", "module_id", "prompt", "question_type",
                          "expected_answer", "explanation", "accepted_answers", "visual_context", "options",
                          "answer", "source_evidence"))
    item.update(question_id="q", answer="written answer")
    body = {"messages": [{"role": "system", "content": "Assess each actual learner answer"},
                         {"role": "user", "content": json.dumps([item])}]}
    wire = _native_grade_wire(body, server)
    assert wire["max_tokens"] == server.lesson_guard.grade_output_limit() == 2048
    for limit in ("max_tokens", "max_completion_tokens", "num_predict"):
        assert _native_grade_wire({**body, limit: 512}, server)["max_tokens"] == 512
    schema = wire["response_format"]["json_schema"]["schema"]
    props = schema["properties"]["verdicts"]["items"]["properties"]
    assert props["question_id"]["enum"] == ["q"]
    assert set(props["result"]["enum"]) == {"correct", "partial", "incorrect", "ungraded"}
    assert [props[k]["maxLength"] for k in ("feedback", "reference_answer", "missing")] == [240, 384, 160]
    assert "Keep feedback concise" in wire["messages"][0]["content"]
    assert "response_format" not in body
    item["answer"] = "substituted"
    body["messages"][1]["content"] = json.dumps([item])
    with pytest.raises(GuardDenied):
        _native_grade_wire(body, server)
    server.lesson_grade_submission = None
    with pytest.raises(GuardDenied):
        _native_grade_wire(body, server)
    assert _native_grade_wire({"messages": [{"role": "user", "content": "hello"}]}, server) is None


def test_grade_reservation_is_bounded_and_separate_from_normal_calls():
    amounts = []
    guard = replace(synthetic_guard(), reserve=lambda binding, request, amount: amounts.append(amount) or True,
                    grade_max_output_tokens=2048)
    body = {"max_tokens": guard.grade_output_limit(), "messages": []}
    guard.begin("binding", "operation", body, grade=True)
    assert amounts[-1] == len(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()) + 2048
    with pytest.raises(GuardDenied, match="invalid_model_limit"):
        guard.begin("binding", "operation", {**body, "max_tokens": 8192}, grade=True)
    guard.begin("binding", "operation", {**body, "max_tokens": 512}, grade=True)
    assert amounts[-1] == len(json.dumps({**body, "max_tokens": 512}, ensure_ascii=False, sort_keys=True).encode()) + 512
    assert synthetic_guard().grade_output_limit() == synthetic_guard().max_output_tokens
    guard.begin("binding", "operation", body)
    assert amounts[-1] == len(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()) + guard.max_output_tokens


@pytest.mark.parametrize("reason,allowed", [("stop", True), ("length", False)])
def test_grade_transport_reports_only_structure_and_rejects_truncation(monkeypatch, reason, allowed):
    async def infer(*_args):
        return httpx.Response(200, json={"choices": [{"finish_reason": reason, "message": {
            "content": json.dumps({"verdicts": [{"feedback": "private text"}]})}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}})

    monkeypatch.setattr(mastery_gateway, "_infer", infer)
    guard = replace(synthetic_guard(), grade_max_output_tokens=2048)
    server = SimpleNamespace(lesson_operation="operation", lesson_grade_lock=__import__("threading").Lock())
    sent = []
    handler = SimpleNamespace(server=server, send_error=lambda status: sent.append(status),
                              send_response=lambda status: sent.append(status),
                              send_header=lambda *_: None, end_headers=lambda: None,
                              wfile=SimpleNamespace(write=lambda _: None))
    mastery_gateway._forward_native_grade(handler, guard, "binding", {"max_tokens": 2048})
    assert sent == [200 if allowed else 502]
    assert server.lesson_grade_diagnostics["response_allowed"] is allowed
    assert server.lesson_grade_diagnostics["finish_reason"] == reason
    assert "private text" not in json.dumps(server.lesson_grade_diagnostics)
