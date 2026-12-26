"""Private motion references and public question isolation."""

import json

import httpx
import pytest

from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.engine.deeptutor.mastery_gateway import (
    _decision_request,
    _decision_response,
)
from services.courses.engine.deeptutor.motion_reference import facts, validate_questions


def material():
    return {
        "kind": "motion.linear",
        "data": {"kind": "motion.linear", "units": ["s", "m"],
                 "t": [0, 1, 2, 3], "x": [1, 3, 3, 4]},
        "fields": [
            {"id": "stop", "title": "Остановка", "unit": "с", "scope": {"kind": "stops"}},
            {"id": "distance", "title": "Путь", "unit": "м", "scope": {"kind": "full"}},
            {"id": "mean-speed", "title": "Средняя скорость", "unit": "м/с",
             "scope": {"kind": "full"}},
            {"id": "justification", "title": "Обоснование", "unit": None},
        ],
    }


def native_body():
    return {"stream": False, "messages": [], "tools": [{"function": {
        "name": "mastery_quiz", "parameters": {"type": "object", "properties": {
            "knowledge_point_id": {"type": "string"}, "question": {"type": "string"},
            "expected_answer": {"type": "string"}, "question_type": {"type": "string"},
            "explanation": {"type": "string"}},
            "required": ["knowledge_point_id", "question", "expected_answer", "question_type"],
            "additionalProperties": False}}}]}


def response(args):
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": json.dumps(
            {"name": "mastery_quiz", "arguments": args}, ensure_ascii=False)}}]})


def test_verified_motion_key_and_public_questions_are_separate():
    m = material()
    refs = facts(m)
    assert refs["stop"] == "1–2 s"
    assert refs["distance"] == "3 m"
    assert refs["mean-speed"] == "1 m/s"
    questions = [
        {"field_id": "stop", "question": "Когда тело стояло?", "scope": "stops"},
        {"field_id": "distance", "question": "Какой путь за всё время?", "scope": "full"},
        {"field_id": "mean-speed", "question": "Какова скорость за всё время?", "scope": "full"},
        {"field_id": "justification", "question": "Как ты рассуждал?", "scope": "unspecified"},
    ]
    args = {"question_type": "open", "field_questions": {
        q["field_id"]: {k: v for k, v in q.items() if k != "field_id"} for q in questions}}
    wire = _decision_request(native_body(), "ru", m, "p")
    schema = wire["response_format"]["json_schema"]["schema"]["oneOf"][0]["properties"]["arguments"]
    assert not {"reference_answers", "expected_answer", "explanation"} & schema["properties"].keys()
    assert "Private grading facts" not in wire["messages"][-1]["content"]
    result = _decision_response(response(args), native_body(), m, "p").json()
    call = json.loads(result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    assert "reference_answers" not in call
    assert "999" not in call["expected_answer"]
    assert "1–2" not in call["question"] and "3 m" not in call["question"]
    assert "1–2 s" in call["expected_answer"] and "3 m" in call["expected_answer"]
    args["reference_answers"] = {**refs, "stop": "0–3 s"}
    with pytest.raises(GuardDenied):
        _decision_response(response(args), native_body(), m, "p")


@pytest.mark.parametrize("text", [
    "Путь равен 10 м.", "Средняя скорость составляет 5/3 м/с.",
    "The distance is 3 m.", "The average speed is 1 m/s.",
    "Тело стояло с 1 до 2 с.", "The body was stationary from 1 to 2 seconds.",
])
def test_answer_in_another_field_is_rejected(text):
    assert not validate_questions([{"field_id": "justification", "question": text}], facts(material()))


@pytest.mark.parametrize("text", [
    "Какой путь за всё время от 0 до 3 с?", "Средняя скорость (м/с): как её найти?",
    "What is the distance over the entire interval from 0 to 3 seconds?",
])
def test_time_bounds_and_units_are_not_answers(text):
    assert validate_questions([{"field_id": "distance", "question": text}], facts(material()))


@pytest.mark.parametrize("data", [{}, {"t": [0, 1]}, {"t": [1, 0], "x": [0, 1]},
                                  {"t": [0, 1], "x": [0]}])
def test_incomplete_motion_is_rejected_before_model_request(data):
    m = material() | {"data": data}
    with pytest.raises(GuardDenied, match="invalid_motion_reference"):
        _decision_request(native_body(), "ru", m, "p")


def test_case_keys_are_limited_to_approved_criteria():
    from services.courses.engine.deeptutor.criterion_reference import (
        compatible_text,
        valid,
    )

    m = {"kind": "case.events", "fields": [
        {"id": "retention", "title": "Проверить сохранность после входа"}]}
    assert valid(m, {"retention": "Владелец может продолжить работу с сохранённым черновиком."})
    assert not valid(m, {"retention": "Система обязана автоматически проверить сохранение."})
    assert not valid(m, {"retention": "The system must automatically verify persistence."})
    assert not valid(m, {"retention": "Ключевое правило: система автоматически проверяет, сохранилась ли работа."})
    assert not valid(m, {"retention": "The system automatically verifies persistence."})
    assert compatible_text(m, "Например, система автоматически проверяет сохранение.")
    assert compatible_text(m, "Система может автоматически проверить сохранение.")
    assert not valid(m, {"retention": "Черновик сохранён.", "extra": "Дополнительное условие."})
    m["fields"][0]["title"] = "Проверить автоматическую проверку"
    assert valid(m, {"retention": "Система должна автоматически проверить сохранение."})


def test_case_explanation_cannot_add_a_requirement_to_the_private_key():
    m = {"kind": "case.events", "fields": [
        {"id": "retention", "title": "Проверить сохранность после входа", "unit": None}]}
    args = {"question_type": "open", "field_questions": {
        "retention": {"question": "Как подтвердить сохранность черновика?"}},
        "criterion_answers": {"retention": "Черновик доступен после входа."}}
    with pytest.raises(GuardDenied):
        _decision_response(response({**args, "explanation": "Система автоматически проверяет сохранение."}),
                           native_body(), m, "p")
    with pytest.raises(GuardDenied):
        _decision_response(response({**args, "expected_answer": "Система автоматически проверяет сохранение."}),
                           native_body(), m, "p")
    result = _decision_response(response(args), native_body(), m, "p").json()
    call = json.loads(result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    assert "автоматически" not in str(call)
    assert "Черновик доступен после входа" in call["expected_answer"]
