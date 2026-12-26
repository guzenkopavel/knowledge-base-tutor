from types import SimpleNamespace

from services.courses.engine.deeptutor.mastery import _learner_context
from services.courses.engine.deeptutor.mastery_gateway import _append_learner_context


def test_observation_preference_survives_resume_without_becoming_an_answer():
    preference = {"presentation": "Сначала хочу сам понаблюдать за тележкой."}
    context = _learner_context({"learner_context": preference})
    # The same pinned context is supplied again on an explicit resumed turn.
    for text in ("Начни занятие.", "Продолжи занятие."):
        body = {"messages": [{"role": "user", "content": text}]}
        _append_learner_context(body, SimpleNamespace(lesson_learner_context=context))
        assert body["messages"][0]["content"] == text
        current = body["messages"][-1]["content"]
        assert preference["presentation"] in current
        assert "Do not issue a quiz" in current
        assert "readiness confirmation is not an answer" in current
        assert "later explicit request" in current


def test_absent_preference_does_not_invent_one():
    body = {"messages": [{"role": "user", "content": "Продолжи занятие."}]}
    _append_learner_context(body, SimpleNamespace(lesson_learner_context={}))
    assert len(body["messages"]) == 1
