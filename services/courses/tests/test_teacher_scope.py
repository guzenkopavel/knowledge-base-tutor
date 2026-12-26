"""Teacher-only projection stays separate from pair memory."""
from types import SimpleNamespace

import pytest

from services.courses.engine.deeptutor.mastery_gateway import _append_teacher_style
from services.courses.learning import profiles
from services.courses.learning.profiles import companion


def test_teacher_only_never_reads_pair_memory(monkeypatch):
    calls = []

    class Client:
        def __init__(self, *args, **kwargs):
            self.cfg = {}

        def _post(self, service, path, *args, **kwargs):
            calls.append(path)
            return {"persona_id": "teacher-b", "variant_id": None, "base_revision": 1,
                    "variant_revision": None, "card": {"tone": {"length": "compact"}}}

    monkeypatch.setattr(companion, "Companion", Client)
    monkeypatch.setattr(companion, "_user", lambda *a: pytest.fail("pair profile read"))
    actor = SimpleNamespace(owner=("app", "tenant", "learner"), revision=1, subject="learner")
    result = profiles.prepare(actor, "teacher-b", profiles.Settings(mode="proactive", personalization=False),
                              course="course", session="meeting", teacher_only=True)
    assert calls == ["/v1/personas/teacher-b/resolve"]
    assert result.teacher == {"length": "compact"}
    assert not result.memory and not result.user


def test_teacher_style_is_current_turn_data_only():
    body = {"messages": [{"role": "system", "content": "Original"}]}
    _append_teacher_style(body, SimpleNamespace(lesson_teacher_style={"length": "compact"}))
    assert body["messages"][0]["content"] == "Original"
    assert '"length":"compact"' in body["messages"][-1]["content"]
    untouched = {"messages": []}
    _append_teacher_style(untouched, SimpleNamespace())
    assert untouched == {"messages": []}
