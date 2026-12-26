"""The automatic welcome must not expose teaching material before a choice."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from services.courses.engine.deeptutor.mastery import MasteryAdapter, MasteryRejected
from services.courses.engine.deeptutor.mastery_gateway import (
    _include_lesson_sources,
    _opening_context,
)


def test_opening_excludes_general_teaching_sources_only_for_this_turn():
    guard = SimpleNamespace(sources=["licensed teaching example"])
    assert not _include_lesson_sources(guard, SimpleNamespace(lesson_opening=True), False)
    assert not _include_lesson_sources(guard, SimpleNamespace(lesson_diagnostic=True), False)
    assert not _include_lesson_sources(guard, SimpleNamespace(), True)
    assert _include_lesson_sources(guard, SimpleNamespace(), False)
    body = {"messages": [{"role": "user", "content": "Начни занятие."}]}
    _opening_context(body)
    assert body["messages"][-1]["role"] == "user"
    assert "Do not teach the method" in body["messages"][-1]["content"]


@pytest.mark.parametrize("extra", [
    {"diagnostic": True}, {"text_answer": True}, {"mastery_answer": {}},
    {"user_reply": {}}, {"help_context": []}, {"example_task": True},
])
def test_opening_cannot_be_combined_with_a_learner_action(extra):
    adapter = MasteryAdapter(Path("."), guard=SimpleNamespace(purpose="study"))
    with pytest.raises(MasteryRejected, match="invalid_opening"):
        adapter.turn("binding", command_id="command", content="Start", opening=True, **extra)
