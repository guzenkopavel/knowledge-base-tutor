"""Decision-only context projection preserves authority and native exchanges."""

import json
from copy import deepcopy

import pytest

from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.engine.deeptutor.mastery_gateway import (
    _DECISION_MESSAGE_BYTES,
    _DECISION_SCHEMA_BYTES,
    _decision_pinned,
    _decision_request,
)


def body_with_history():
    messages = [{"role": "system", "content": "Teach in Russian. Never reveal solutions."}]
    for i in range(40):
        messages.extend([
            {"role": "user", "content": f"Earlier request {i}: проверить доступ."},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"call-{i}", "type": "function", "function": {
                    "name": "mastery_status", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": f"call-{i}", "content": f"Result {i} " + "данные " * 500},
        ])
    pinned = []
    for content in (
        "Confirmed learner context: observe first; no questions before consent.",
        "Current authorized lesson views: assessment available, not yet shown.",
        "Authorized lesson reference data: shared tablet; access control.",
        "Сейчас хочу самостоятельно проверить условия доступа на русском языке.",
    ):
        pinned.append(len(messages))
        messages.append({"role": "user", "content": content})
    return {"messages": messages, "stream": True, "tools": [{"function": {
        "name": "lesson_options", "description": "Find approved options", "parameters": {
            "type": "object", "properties": {"goalId": {"type": "string", "enum": ["privacy"]}},
            "required": ["goalId"], "additionalProperties": False}}}]}, pinned


def test_long_appsec_decision_keeps_current_facts_and_complete_tool_pairs():
    body, pinned = body_with_history()
    original = deepcopy(body)
    pinned = set(pinned) | _decision_pinned(body["messages"], body["messages"])
    context = {"learnerRequest": "Хочу самостоятельно проверить условия доступа.",
               "goals": [{"id": "privacy", "title": "Условия доступа"}], "selectedGoal": None}
    material = {"kind": "case.events", "data": {"events": [{"id": "e1", "label": "Общий планшет"}]},
                "fields": [{"id": "access", "title": "Условия доступа", "unit": None}]}
    wire = _decision_request(body, "ru", material, diagnostic_context=context, pinned=pinned)
    assert body == original
    assert len(json.dumps(wire["messages"], ensure_ascii=False).encode()) <= _DECISION_MESSAGE_BYTES
    assert len(json.dumps(wire["response_format"], ensure_ascii=False).encode()) <= _DECISION_SCHEMA_BYTES
    assert len(wire["messages"]) < len(body["messages"])
    contents = [m.get("content") for m in wire["messages"]]
    assert all(body["messages"][i]["content"] in contents for i in pinned)
    assert "Never reveal solutions" in contents[0]
    assert all(s in contents[-1] for s in ("teaching language ru", "privacy", "Общий планшет", "Условия доступа"))
    for i, message in enumerate(wire["messages"]):
        if message.get("tool_calls"):
            assert wire["messages"][i + 1]["tool_call_id"] == message["tool_calls"][0]["id"]
        if message["role"] == "tool":
            assert wire["messages"][i - 1]["tool_calls"][0]["id"] == message["tool_call_id"]


def test_pinned_constraints_cannot_be_silently_dropped():
    body, pinned = body_with_history()
    body["messages"][pinned[-1]]["content"] = "важное " * 20000
    with pytest.raises(GuardDenied, match="model_input_limit"):
        _decision_request(body, "ru", pinned=pinned)


def test_incomplete_historical_tool_exchange_is_not_sent():
    body, pinned = body_with_history()
    body["messages"][2]["tool_call_id"] = "foreign"
    wire = _decision_request(body, "ru", pinned=pinned)
    assert not any(m.get("tool_call_id") == "foreign" or
                   any(c.get("id") == "call-0" for c in m.get("tool_calls", []))
                   for m in wire["messages"])


def test_long_native_dialogue_drops_old_turns_but_keeps_last_request_and_rules():
    body, _ = body_with_history()
    body["messages"][0]["content"] += " System rules." * 1000
    body["messages"].insert(-1, {"role": "assistant", "content": "Earlier explanation."})
    pinned = _decision_pinned(body["messages"], body["messages"])
    wire = _decision_request(body, "ru", diagnostic_context={
        "learnerRequest": "Хочу проверить условия доступа.",
        "goals": [{"id": "privacy", "title": "Условия доступа"}]}, pinned=pinned)
    contents = [m.get("content", "") for m in wire["messages"]]
    assert body["messages"][0]["content"] in contents
    assert body["messages"][-1]["content"] in contents
    assert "Earlier explanation." in contents
    assert len(json.dumps(body, ensure_ascii=False).encode()) > 84000
    assert len(wire["messages"]) < len(body["messages"])


def test_grammar_is_not_charged_to_message_context():
    body, _ = body_with_history()
    body["messages"] = [{"role": "system", "content": ""}]
    initial = _decision_request(body, "ru", pinned={0})
    overhead = len(json.dumps(initial["messages"], ensure_ascii=False).encode())
    body["messages"][0]["content"] = "x" * (_DECISION_MESSAGE_BYTES - overhead - 10)
    wire = _decision_request(body, "ru", pinned={0})
    assert len(json.dumps(wire["messages"], ensure_ascii=False).encode()) <= _DECISION_MESSAGE_BYTES
    assert len(json.dumps(wire, ensure_ascii=False).encode()) > _DECISION_MESSAGE_BYTES


def test_large_recent_dialogue_can_shrink_to_last_real_request():
    body, _ = body_with_history()
    body["messages"] = [{"role": "system", "content": "Правила преподавания."}, *[
        {"role": "assistant" if i % 2 else "user", "content": f"Реплика {i} " + "обсуждение " * 1000}
        for i in range(12)], {"role": "user", "content": "Хочу проверить условия доступа."}]
    original = list(body["messages"])
    body["messages"].append({"role": "user", "content": "Текущие разрешённые источники и ограничения."})
    pinned = _decision_pinned(original, body["messages"])
    wire = _decision_request(body, "ru", pinned=pinned)
    contents = [m.get("content") for m in wire["messages"]]
    assert "Правила преподавания." in contents
    assert "Хочу проверить условия доступа." in contents
    assert "Текущие разрешённые источники и ограничения." in contents
    assert len(wire["messages"]) < len(body["messages"])


@pytest.mark.parametrize("variant", ["F2-graph", "F4-graph"])
def test_f9_six_criterion_decision_fits_with_real_edition_data(variant):
    from scripts.learning_lab.pilot_f9 import edition
    from services.courses.learning import motion
    from services.courses.learning.tool_sources import ASSESSMENT_REVIEWED

    transfer = variant.split("-")[0]
    manifest = edition(transfer)
    step = manifest["steps"]["transfer"]
    units = motion.form_units(manifest["edition"], variant, step["variant"]["revision"])
    fields = [{"id": k, "title": manifest["criteria"][k]["action"], "unit": units.get(k)}
              for k in step["criteria"]]
    for field in fields:
        if field["id"] in {"distance", "displacement", "mean-speed"}:
            field["scope"] = {"kind": "full"}
        elif field["id"] == "stop":
            field["scope"] = {"kind": "stops"}
    material = {"kind": "motion.linear", "data": ASSESSMENT_REVIEWED[variant][1], "fields": fields}
    body, _ = body_with_history()
    body["messages"][0]["content"] = "System rules. " + "x" * 32200
    body["messages"].extend([{"role": "user", "content": "Текущие разрешённые данные. " + "я" * 6000},
                             {"role": "user", "content": "Проверь решение по всем полям."}])
    body["tools"] = [{"function": {"name": "mastery_quiz", "parameters": {"type": "object",
        "properties": {"question": {"type": "string"}, "question_type": {"type": "string"},
                       "knowledge_point_id": {"type": "string"}, "expected_answer": {"type": "string"}},
        "required": ["question_type", "knowledge_point_id"], "additionalProperties": False}}}]
    wire = _decision_request(body, "ru", material, "point", pinned={0, len(body["messages"]) - 2,
                                                                    len(body["messages"]) - 1})
    schema = wire["response_format"]["json_schema"]["schema"]["oneOf"][0]["properties"]["arguments"]
    questions = schema["properties"]["field_questions"]
    assert questions["required"] == step["criteria"] and len(questions["properties"]) == 6
    for field in ("stop", "distance"):
        assert set(questions["properties"][field]["properties"]) == {"question"}
        assert questions["properties"][field]["required"] == ["question"]
    assert len(json.dumps(wire["messages"], ensure_ascii=False).encode()) <= _DECISION_MESSAGE_BYTES
    assert len(json.dumps(wire["response_format"], ensure_ascii=False).encode()) <= _DECISION_SCHEMA_BYTES
