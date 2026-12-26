"""Explicit motion task scopes must match the reviewed rubric."""

import json

import httpx
import pytest

from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.engine.deeptutor.mastery_gateway import _decision_response
from services.courses.engine.deeptutor.question_scope import (
    compatible,
    explicit_full_scope,
    stop_method_spans,
)


def test_full_scope_adds_only_missing_pinned_bounds_to_public_question():
    field = {"id": "distance", "title": "Путь", "unit": "м", "scope": {"kind": "full"}}
    data = {"kind": "motion.linear", "units": ["s", "m"], "t": [0, 2, 4, 6], "x": [0, 6, 6, 2]}
    question = {"question": "Какой путь прошло тело?", "scope": "full", "field_id": "distance"}
    projected = explicit_full_scope(field, question, data, "ru")
    assert projected["question"] == "За весь интервал от 0 до 6 с: Какой путь прошло тело?"
    assert compatible(field, projected, data)
    assert question["question"] == "Какой путь прошло тело?"
    assert explicit_full_scope(field, projected, data, "ru") == projected
    english = {"question": "What distance did the body travel?", "scope": "full"}
    assert explicit_full_scope(field, english, data, "en")["question"].startswith(
        "Over the full interval from 0 s to 6 s:")

    for text in ("", "Какой путь за время остановки?", "Какой путь с 0 до 2 с?",
                 "Какой путь за первые 2 секунды?", "Какой путь только после остановки?",
                 "Назовите путь до 4 с", "Найдите путь за 2 с",
                 "Find the distance in the first 2 seconds", "What is the distance until 4 s?",
                 "Когда тело стояло?", "Какой цвет?", "Какое перемещение?"):
        original = {"question": text, "scope": "full"}
        assert explicit_full_scope(field, original, data, "ru") == original
    for invalid in ({**data, "t": [0, 0, 6]}, {**data, "units": ["s", "km"]}, {}):
        assert explicit_full_scope(field, question, invalid, "ru") == question
    assert explicit_full_scope(field, question, data, "fr") == question
    long_question = {"question": "Какой путь " + "x" * 250, "scope": "full"}
    assert explicit_full_scope(field, long_question, data, "ru") == long_question


def test_gateway_issues_the_same_explicit_scope_in_the_native_question():
    material = {"kind": "motion.linear",
                "data": {"kind": "motion.linear", "units": ["s", "m"],
                         "t": [0, 2, 4, 6], "x": [0, 6, 6, 2]},
                "fields": [{"id": "distance", "title": "Путь", "unit": "м",
                            "scope": {"kind": "full"}}]}
    body = {"tools": [{"function": {"name": "mastery_quiz", "parameters": {
        "type": "object", "properties": {"question": {"type": "string"},
        "question_type": {"type": "string"}, "knowledge_point_id": {"type": "string"},
        "expected_answer": {"type": "string"}},
        "required": ["question_type"], "additionalProperties": False}}}]}
    args = {"field_questions": {"distance": {"question": "Какой путь прошло тело?"}},
            "question_type": "open"}
    response = httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": json.dumps({"name": "mastery_quiz", "arguments": args})}}]})
    result = _decision_response(response, body, material, "point", "ru")
    public = json.loads(result.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    assert public["question"] == "Путь (м): За весь интервал от 0 до 6 с: Какой путь прошло тело?"


def test_full_motion_scope_rejects_stop_and_changed_intervals():
    field = {"id": "distance", "scope": {"kind": "full"}}
    data = {"t": [0, 1, 2, 3], "x": [1, 3, 3, 4]}

    def check(text, scope="full"):
        return compatible(field, {"question": text, "scope": scope}, data)

    assert check("Какой полный путь прошло тело?")
    assert check("What was the total distance?")
    assert check("Какой путь прошло тело с 0 до 3 с?")
    assert not check("Какой путь прошло тело за время остановки?")
    assert not check("Какой путь прошло тело во время покоя?")
    for text in ("Какой путь прошло тело во время стоянки?", "Какой путь за первую секунду?",
                 "Какой путь за последний участок?", "Какой путь с 1-й до 2-й секунды?",
                 "What distance while stationary?", "Какой полный путь за первую секунду?",
                 "Какой полный путь с 1-й до 2-й секунды?", "Total distance between 1 and 2?"):
        assert not check(text)
    assert not check("Какой путь прошло тело с 1 до 2 с?")
    assert not check("Какой путь прошло тело?", "stops")
    assert not check("How far did it travel during the stop?")
    assert not check("What distance did it cover from 1 to 2?")
    assert not check("Какой путь прошло тело?", "unspecified")
    assert compatible({"scope": {"kind": "stops"}}, {"scope": "stops", "question": "Когда оно стояло?"}, data)


@pytest.mark.parametrize("question", [
    "В какое время тележка останавливается и какое время это длится?",
    "Сколько секунд длилась остановка? Укажи её начало и конец.",
    "How long did the stop last? State its start and end.",
    "Когда тележка стояла и какой путь она прошла?",
    "When did it stop and what distance did it travel?",
])
def test_stop_question_cannot_require_unlisted_outputs(question):
    field = {"id": "stop", "scope": {"kind": "stops"}}
    assert not compatible(field, {"scope": "stops", "question": question}, {"t": [0, 1, 2]})
    assert compatible(field, {"scope": "stops", "question": "Когда тележка стояла? Укажи начало и конец."}, {})


@pytest.mark.parametrize("question", [
    ("Укажите промежутки времени, когда тело находится в покое, по графику координаты. "
     "Время покоя означает горизонтальные участки графика, и совпадение точек по высоте не означает покой между ними."),
    "Горизонтальный участок графика координаты означает покой. Когда тело стояло?",
    "Найдите горизонтальные участки. Когда тело стояло?",
    "Horizontal segments indicate rest. When was it stationary?",
    "Look for flat sections. State the stop intervals.",
])
def test_independent_stop_question_cannot_supply_reading_method(question):
    field = {"id": "stop", "scope": {"kind": "stops"}}
    assert not compatible(field, {"scope": "stops", "question": question}, {})
    assert compatible(field, {"scope": "stops", "question":
        "По графику координаты укажи все интервалы покоя."}, {})
    assert stop_method_spans(question)
    assert not stop_method_spans("По графику координаты укажи все интервалы покоя.")


def test_stop_method_spans_refer_to_original_public_text():
    text = "Укажи интервалы. Время покоя означает горизонтальные участки графика. Что дальше?"
    assert [text[a:b] for a, b in stop_method_spans(text)] == [
        "Время покоя означает горизонтальные участки графика."]


def test_field_heading_is_not_repeated_in_new_questions():
    from services.courses.engine.deeptutor.mastery_gateway import _field_question_line

    assert _field_question_line({"title": "Назвать владельца", "unit": None}, "Назвать владельца.") == "Назвать владельца."
    assert _field_question_line({"title": "Полный путь", "unit": "м"}, "Полный путь") == "Полный путь (м)."
    assert _field_question_line({"title": "Путь", "unit": "м"}, "Какой путь за всё время?") == (
        "Путь (м): Какой путь за всё время?")


def test_structured_quiz_rejects_scope_contradiction_without_rewriting():
    material = {"kind": "motion.linear", "data": {"t": [0, 1, 2, 3], "x": [1, 3, 3, 4]}, "fields": [
        {"id": "distance", "title": "Полный путь", "unit": "м", "scope": {"kind": "full"}}]}
    body = {"stream": False, "tools": [{"function": {"name": "mastery_quiz", "parameters": {
        "type": "object", "properties": {"question": {"type": "string"},
        "question_type": {"type": "string"}, "knowledge_point_id": {"type": "string"},
        "expected_answer": {"type": "string"}}, "required": ["question_type"],
        "additionalProperties": False}}}]}

    def response(question):
        args = {"field_questions": {"distance": {"question": question}},
                "question_type": "open", "knowledge_point_id": "point"}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps({"name": "mastery_quiz", "arguments": args})}}]})

    with pytest.raises(GuardDenied):
        _decision_response(response("Какой путь прошло тело за время остановки?"), body, material)
    result = _decision_response(response("Какой путь прошло тело за всё время?"), body, material)
    args = json.loads(result.json()["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    assert args["question"] == "Полный путь (м): Какой путь прошло тело за всё время?"


def test_structured_failure_categories_do_not_log_question_text(monkeypatch):
    from services.courses.engine.deeptutor import mastery_gateway as gateway

    material = {"kind": "motion.linear", "data": {"t": [0, 1, 2], "x": [0, 1, 1]}, "fields": [
        {"id": "stop", "title": "Покой", "scope": {"kind": "stops"}},
        {"id": "distance", "title": "Путь", "scope": {"kind": "full"}}]}
    body = {"tools": [{"function": {"name": "mastery_quiz", "parameters": {"type": "object",
        "properties": {"question_type": {"type": "string"}, "knowledge_point_id": {"type": "string"}},
        "required": ["question_type", "knowledge_point_id"], "additionalProperties": False}}}]}
    events = []
    monkeypatch.setattr(gateway, "diagnostic", lambda stage, **fields: events.append((stage, fields)))

    def check(entries, category):
        args = {"field_questions": entries, "question_type": "open"}
        raw = httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps({"name": "mastery_quiz", "arguments": args})}}]})
        with pytest.raises(GuardDenied):
            gateway._decision_response(raw, body, material, "point")
        assert events[-1] == ("decision_denied", {"category": category})

    stop = {"question": "Когда тело стояло?"}
    distance = {"question": "Какой полный путь?"}
    check({"stop": stop}, "fields")
    check({"stop": stop, "distance": distance | {"scope": "stops"}}, "scope_metadata")
    check({"stop": stop, "distance": distance | {"question": "Какой путь за время остановки?"}}, "scope_question")
    assert ("scope_field", {"field_index": 1, "reason": "stop_interval"}) in events
    check({"stop": stop, "distance": distance | {"question": stop["question"]}}, "duplicates")
    content = ('{"name":"mastery_quiz","arguments":{"question_type":"open",'
               '"field_questions":{"stop":{},"stop":{}}}}')
    raw = httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": content}}]})
    with pytest.raises(GuardDenied):
        gateway._decision_response(raw, body, material, "point")
    assert events[-1] == ("decision_denied", {"category": "duplicates"})


def test_motion_private_facts_never_enter_decision_and_public_questions_cannot_assert_them():
    from services.courses.engine.deeptutor.mastery_gateway import _decision_request
    from services.courses.engine.deeptutor.motion_reference import validate_questions

    material = {"kind": "motion.linear", "data": {"t": [0, 1, 2, 3], "x": [1, 3, 3, 4]},
                "fields": [{"id": "distance", "title": "Путь", "unit": "м"},
                           {"id": "mean-speed", "title": "Средняя скорость", "unit": "м/с"}]}
    tools = [{"function": {"name": n, "parameters": {"type": "object", "properties": {
        "expected_answer": {"type": "string"}, "question_type": {"type": "string"}}}}}
        for n in ("mastery_quiz", "ask_user")]
    wire = _decision_request({"messages": [{"role": "user", "content": "Проверить"}], "tools": tools},
                             material=material)
    schema = wire["response_format"]["json_schema"]["schema"]["oneOf"][0]["properties"]["arguments"]
    assert not {"expected_answer", "reference_answers", "explanation"} & schema["properties"].keys()
    assert "5/3 m/s" not in json.dumps(wire, ensure_ascii=False)
    assert "Private grading facts" not in json.dumps(wire, ensure_ascii=False)
    refs = {"distance": "3 m", "mean-speed": "1 m/s", "velocity": "2 m/s"}
    for text in ("Путь равен 3 м", "Средняя скорость составляет 1 м/с", "наклон равен 2 м/с",
                 "The slope is 2 m/s", "Distance is 3 m"):
        assert not validate_questions([{"field_id": "other", "question": text}], refs)
    assert validate_questions([{"field_id": "distance", "question": "Какой путь за 3 секунды?"}], refs)


def test_full_scope_is_given_as_boundaries_not_a_model_authored_field():
    from services.courses.engine.deeptutor.mastery_gateway import (
        _decision_arguments,
        _decision_request,
    )

    material = {"kind": "motion.linear", "data": {"t": [0, 2, 4, 6], "x": [0, 6, 6, 2]},
                "fields": [{"id": "distance", "title": "Путь", "scope": {"kind": "full"}}]}
    fn = {"name": "mastery_quiz", "parameters": {"type": "object", "properties": {
        "question_type": {"type": "string"}}}}
    question = _decision_arguments(fn, material)["properties"]["field_questions"]["properties"]["distance"]
    assert set(question["properties"]) == {"question"}
    assert "0 s to 6 s" in question["properties"]["question"]["description"]
    wire = _decision_request({"messages": [], "tools": [{"function": fn}]}, material=material)
    prompt = wire["messages"][-1]["content"]
    assert "copy its kind" not in prompt and "use unspecified" not in prompt
    assert "state those boundaries" in prompt
