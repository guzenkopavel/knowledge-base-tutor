import json

import pytest

from services.courses.engine.deeptutor import mastery
from services.courses.engine.deeptutor.mastery import _answer_event, _answer_status, _id


def test_completed_dialogue_does_not_prove_a_card_was_graded():
    op = {"answer_question": "current"}
    old = {"question_id": "previous", "correct": True, "voided": False}
    assert _answer_status("ready", {"attempts": [old]}, op) == "requires_review"
    assert _answer_status("waiting_input", {"attempts": []}, op) == "requires_review"
    assert _answer_status("ready", {"attempts": [{**old, "question_id": "current", "voided": True}]}, op) == "requires_review"
    assert _answer_status("ready", {"attempts": [{**old, "question_id": "current", "correct": None}]}, op) == "requires_review"
    assert _answer_status("ready", {"attempts": [{**old, "question_id": "current", "correct": False,
                                                 "result": "ungraded"}]}, op) == "requires_review"
    assert _answer_status("ready", {"attempts": [{**old, "question_id": "current"}]}, op) == "ready"
    assert _answer_status("ready", {"attempts": [{**old, "question_id": "current", "correct": None,
                                                 "result": "partial"}]}, op) == "ready"
    group = {**op, "answer_questions": ["one", "two"]}
    one = {**old, "question_id": "one"}
    two = {**old, "question_id": "two"}
    assert _answer_status("ready", {"attempts": [one]}, group) == "requires_review"
    assert _answer_status("ready", {"attempts": [one, two]}, group) == "ready"
    assert _answer_status("unknown", {"attempts": [old]}, op) == "unknown"
    assert _answer_status("ready", {"attempts": []}, {}) == "ready"


def test_only_matching_native_clarification_or_rejection_is_reported():
    op = {"answer_question": _id("binding", "question", "native")}
    event = {"type": "tool_result", "metadata": {"tool_metadata": {"mastery_grade": {
        "question_id": "native", "result": {"final": False, "needs_clarification": True}}}}}
    assert _answer_event("binding", op, event) == "clarification"
    assert _answer_event("other", op, event) is None
    event["metadata"]["tool_metadata"] = {"mastery_answer_rejected": {"question_id": "native"}}
    assert _answer_event("binding", op, event) == "rejected"
    event["type"] = "content"
    assert _answer_event("binding", op, event) is None


@pytest.mark.parametrize("turn,done,expected", [("turn", True, "requires_review"),
                                                ("other", True, "ready"), ("turn", False, "ready")])
def test_legacy_replay_only_accepts_matching_completed_native_receipt(monkeypatch, turn, done, expected):
    class Socket:
        def __enter__(self):
            self.events = iter([
                {"type": "tool_result", "turn_id": turn, "metadata": {"tool_metadata": {
                    "mastery_answer_rejected": {"question_id": "native"}}}},
                {"type": "done" if done else "error", "turn_id": "turn"},
            ])
            return self

        def __exit__(self, *_):
            pass

        def send(self, message):
            assert json.loads(message)["type"] == "subscribe_turn"

        def recv(self, **_):
            return json.dumps(next(self.events))

    adapter = object.__new__(mastery.MasteryAdapter)
    monkeypatch.setattr(adapter, "_snapshot", lambda *_: ({"pending_question": {
        "question_id": _id("binding", "question", "native")}}, {}))
    monkeypatch.setattr(mastery, "connect", lambda *a, **k: Socket())
    monkeypatch.setattr(mastery, "_save", lambda *_: None)
    op = {"status": "ready", "turn_id": "turn"}
    data = {"current_command": "cmd", "terminal": {"turn_id": "turn", "status": "completed"}}
    adapter._legacy_answer_receipt("binding", None, data, None, 1234, "cmd", op)
    assert op["status"] == expected
    assert (op.get("answer_receipt") == "rejected") is (expected == "requires_review")
