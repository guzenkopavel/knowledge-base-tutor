"""Native grade receipts must prove the exact committed revision transition."""

from copy import deepcopy

import pytest

from services.courses.engine.deeptutor.mastery import _answer_transition, _id


def fixture():
    binding = "binding"
    question = _id(binding, "question", "native-question")
    point = _id(binding, "point", "native-point")
    operation = {"answer_question": question, "turn_id": "turn"}
    data = {"path_id": "path", "session_id": "session",
            "terminal": {"turn_id": "turn", "status": "completed"}}
    state = {"path_revision": 7, "attempts": [{"question_id": question,
        "knowledge_point_id": point, "result": "incorrect", "correct": False, "voided": False}]}
    events = [{"path_id": "path", "session_id": "session", "turn_id": "turn",
               "revision": revision, "event_type": kind, "payload": payload}
              for revision, kind, payload in [
                  (6, "interaction.answered", {"interaction_id": "native-question"}),
                  (7, "attempt.recorded", {"interaction_id": "native-question",
                                            "knowledge_point_id": "native-point", "is_correct": False}),
                  (7, "evidence.recorded", {"knowledge_point_id": "native-point", "result": "incorrect"}),
                  (7, "interaction.graded", {"knowledge_point_id": "native-point",
                                              "result": "incorrect", "final": True,
                                              "needs_clarification": False, "is_correct": False}),
              ]]
    return binding, "command", operation, data, state, events


def test_committed_native_grade_proves_revision_transition():
    args = fixture()
    receipt = _answer_transition(*args)
    assert receipt == {"command_id": "command", "question_id": args[2]["answer_question"],
                       "point_id": args[4]["attempts"][0]["knowledge_point_id"],
                       "from_revision": 5, "to_revision": 7}


def test_partial_native_grade_has_no_boolean_verdict():
    args = fixture()
    args[4]["attempts"][0].update(result="partial", correct=False)
    args[5][1]["payload"]["is_correct"] = None
    args[5][2]["payload"]["result"] = "partial"
    args[5][3]["payload"].update(result="partial", is_correct=None)
    assert _answer_transition(*args)
    args[5][1]["payload"]["is_correct"] = False
    assert _answer_transition(*args) is None
    args[5][1]["payload"]["is_correct"] = None
    del args[5][3]["payload"]["is_correct"]
    assert _answer_transition(*args) is None


@pytest.mark.parametrize("change", [
    "other_turn", "other_session", "other_path", "other_question", "other_point",
    "revision_gap", "extra_event", "missing_grade", "voided", "ungraded",
    "mismatched_grade", "incomplete", "duplicate_attempt",
])
def test_unrelated_or_incomplete_native_events_cannot_prove_grade(change):
    args = deepcopy(fixture())
    _, _, _, data, state, events = args
    if change == "other_turn":
        events[0]["turn_id"] = "other"
    elif change == "other_session":
        events[0]["session_id"] = "other"
    elif change == "other_path":
        events[0]["path_id"] = "other"
    elif change == "other_question":
        events[0]["payload"]["interaction_id"] = "other"
    elif change == "other_point":
        events[2]["payload"]["knowledge_point_id"] = "other"
    elif change == "revision_gap":
        events[0]["revision"] = 5
    elif change == "extra_event":
        events.append(deepcopy(events[0]))
    elif change == "missing_grade":
        events.pop()
    elif change == "voided":
        state["attempts"][0]["voided"] = True
    elif change == "ungraded":
        state["attempts"][0]["result"] = "ungraded"
    elif change == "mismatched_grade":
        events[3]["payload"]["result"] = "correct"
    elif change == "incomplete":
        data["terminal"]["status"] = "failed"
    elif change == "duplicate_attempt":
        state["attempts"].append(deepcopy(state["attempts"][0]))
    assert _answer_transition(*args) is None
