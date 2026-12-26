from copy import deepcopy

from services.courses.learning.mastery import (
    _display_signature,
    _display_verified,
    _merge_teacher_fragments,
    _public_message,
    project,
)


def test_unlinked_teacher_display_claim_is_projected_without_changing_history():
    message = {"id": "message", "role": "teacher", "actionId": "action",
               "text": "Я показал график. Как меняется координата?"}
    original = deepcopy(message)
    result = _public_message(message, "ru")
    assert result["text"] == "[Показ материала не подтверждён.] Как меняется координата?"
    assert message == original
    question = {**message, "text": "Я показал график?"}
    assert _public_message(question, "ru")["text"] == question["text"]
    learner = {**message, "role": "learner"}
    assert _public_message(learner, "ru") == learner
    assert _public_message({**message, "text": "I've shown the chart."}, "en")["text"] == (
        "[The display of this material has not been confirmed.]"
    )


def test_checked_display_claim_is_bound_to_message_text_binding_and_version():
    message = {"id": "message", "role": "teacher", "actionId": "action",
               "text": "Я показал график. Что меняется?"}
    checks = {"message": {"version": 4, "digest": _display_signature("binding", 4, message)}}
    assert _display_verified("binding", 5, message, checks)
    assert _public_message(message, "ru", verified=True) == message
    assert not _display_verified("other", 5, message, checks)
    assert not _display_verified("binding", 3, message, checks)
    assert not _display_verified("binding", 5, {**message, "text": message["text"] + " Ещё."}, checks)
    assert not _display_verified("binding", 5, {**message, "actionId": "other"}, checks)


def test_native_checked_fragment_marker_is_internal_to_projection():
    result = {"state": {}, "events": [
        {"type": "content", "event_id": "first", "data": {
            "text": "Я показал график.", "turn_id": "turn", "display_checked": True}},
        {"type": "content", "event_id": "second", "data": {"text": "Что меняется?"}},
    ]}
    projected = project("00000000-0000-0000-0000-000000000001", result)
    assert projected["displayCheckedFragments"] == [projected["messages"][0]["id"]]
    assert "display_checked" not in projected["messages"][0]


def test_separately_checked_results_do_not_authorize_a_merged_claim():
    transcript = [{"id": "first", "role": "teacher", "actionId": "a", "text": "Я показал "}]
    old = {"messages": [{"id": "first"}], "transcriptTurns": {"turn": "first"}}
    new = {"actionId": "a", "messages": [{"id": "second", "text": "график."}],
           "messageTurns": {"second": "turn"}}
    checked = {"first"}
    _merge_teacher_fragments(transcript, old, new, checked, {"second"})
    assert not checked
    assert _public_message(transcript[0], "ru")["text"] == "[Показ материала не подтверждён.]"


def test_fragments_checked_together_keep_the_marker():
    transcript, checked = [], set()
    new = {"actionId": "a", "messages": [{"id": "first", "text": "Я показал "},
                                        {"id": "second", "text": "график."}],
           "messageTurns": {"first": "turn", "second": "turn"}}
    _merge_teacher_fragments(transcript, {}, new, checked, {"first", "second"})
    assert checked == {"first"}
    assert transcript[0]["text"] == "Я показал график."
