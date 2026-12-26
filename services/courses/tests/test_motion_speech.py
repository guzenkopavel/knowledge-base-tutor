"""Spoken interval suggestions never replace or score the original response."""
import pytest

from services.courses.learning.motion import interval
from services.courses.learning.motion_speech import (
    distance_candidate,
    interval_candidate,
)


@pytest.mark.parametrize(("text", "candidate", "bounds"), [
    ("Остановка началась в одну секунду и закончилась в 2 секунды.", "1–2 с", (1, 2, True)),
    ("С двух до четырёх секунд", "2–4 с", (2, 4, True)),
    ("С 1,5 до 2,75 секунды.", "1,5–2,75 с", None),
    ("С десяти до двадцати трёх секунд", "10–23 с", (10, 23, True)),
])
def test_spoken_interval_is_only_a_review_suggestion(text, candidate, bounds):
    original = text
    assert interval_candidate(text) == candidate
    assert text == original
    if bounds:
        assert interval(candidate) == bounds


@pytest.mark.parametrize("text", [
    "Остановка не началась в одну секунду и закончилась в 2 секунды.",
    "Остановка началась в одну секунду и закончилась в 2 минуты.",
    "С четырёх до двух секунд", "С 1 до 2", "С 1 до 2 секунд или с 3 до 4 секунд",
    "Остановка началась в одну секунду и закончилась в 2 секунды?", "Я не уверен, с 1 до 2 секунд",
])
def test_ambiguous_speech_has_no_suggestion(text):
    assert interval_candidate(text) is None


@pytest.mark.parametrize(("text", "expected"), [
    ("Десять метров.", "10 м"),
    ("Весь путь составил 10 метров.", "10 м"),
    ("Путь составил десять метров.", "10 м"),
    ("Путь равен двадцати трём метрам", None),
    ("Путь двадцать три метра.", "23 м"),
    ("1,5 метра", "1,5 м"),
])
def test_spoken_distance_requires_explicit_unit(text, expected):
    assert distance_candidate(text) == expected


@pytest.mark.parametrize("text", [
    "Десять", "Десять километров", "Десять метров или двадцать метров",
    "Десять метров десять метров", "Не десять метров", "Десять метров?",
    "Двадцать двадцать метров", "Десять метров в секунду",
    "Перемещение составило 10 метров.", "Весь путь не составил 10 метров.",
    "Весь путь составил 10 километров.", "Ну, весь путь составил 10 метров.",
    "Весь путь составил 10 метров, а не 12.",
])
def test_ambiguous_or_other_unit_is_not_a_distance_suggestion(text):
    assert distance_candidate(text) is None


@pytest.mark.parametrize(("text", "criteria", "suggestion"), [
    ("Десять метров.", {"stop": 1, "distance": 1}, ("10 м", "distance")),
    ("Десять метров.", {"distance": 1, "displacement": 1}, (None, None)),
    ("Путь десять метров.", {"distance": 1, "displacement": 1}, ("10 м", "distance")),
    ("Весь путь составил 10 метров.", {"distance": 1, "displacement": 1}, ("10 м", "distance")),
    ("Десять", {"distance": 1}, (None, None)),
])
def test_voice_distance_suggestion_is_scoped_to_the_issued_field(monkeypatch, text, criteria, suggestion):
    from services.courses.learning import mastery_guard, voice_mastery

    scope = {"generation": 1, "version": 2, "purpose": "answer",
             "actionId": "a", "questionId": "q"}
    stored = {"id": "draft", "call_id": "call", "turn_id": "turn", "input_rev": 1,
              "transcript": text, "uncertain": False, "scope": scope}
    replies = iter([stored, {"subject_type": "motion.v1", "criteria": criteria}])
    monkeypatch.setattr(voice_mastery, "_one", lambda *_: next(replies))
    monkeypatch.setattr(mastery_guard, "visible", lambda *_: True)
    monkeypatch.setattr(voice_mastery.mastery, "binding", lambda *_: (
        {"state": {"attempt": "attempt"}},
        {"action_version": 2, "generation": 1, "public_state": {"actionId": "a", "questionId": "q"}},
    ))
    draft = voice_mastery.read_draft(None, None, "mastery", "enrollment")["draft"]
    assert draft["text"] == text
    assert (draft.get("suggestedText"), draft.get("suggestedPartId")) == suggestion
