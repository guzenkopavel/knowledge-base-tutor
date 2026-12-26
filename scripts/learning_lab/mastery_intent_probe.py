"""Run a private pre-enrollment conversation with local Ollama.

PYTHONPATH=. .venv/bin/python -B scripts/learning_lab/mastery_intent_probe.py
"""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor.mastery import MasteryAdapter
from services.courses.learning.intent_contracts import IntentInput
from services.courses.learning.intents import context
from services.courses.learning.presentation import safe_intent_text


def main():
    base = synthetic_guard()
    calls = []
    reserve = base.reserve

    def observe(binding, request, amount):
        calls.append(amount)
        return reserve(binding, request, amount)

    guard = replace(base, purpose="intent", tools=frozenset(), reserve=observe)
    request = {"course": "mobile-appsec", "origin": {
        "kind": "request", "goal": "Подготовить требования для общего планшета при смене сотрудников",
        "platform": "mobile", "deadline": "2027-01-29",
        "windows": [{"start": "2027-01-04T18:00:00+03:00", "minutes": 120}],
        "reading": ["en"], "listening": ["ru"], "answer": "ru"},
        "languages": {"reading": ["en"], "explanation": "ru", "answer": "ru", "audio": ["ru"]}}
    def content(message):
        IntentInput.model_validate(request)
        return json.dumps({"request": request, "courseContext": {
            "title": "Безопасность мобильного приложения",
            "goals": ["Сохранность черновика", "Видимость данных", "Авторство действия"]},
            "message": message, "confirm": False, "explicit": False, "source": "text"},
            ensure_ascii=False, sort_keys=True)
    with TemporaryDirectory(prefix="persea-intent-probe-") as folder:
        adapter = MasteryAdapter(Path(folder), guard=guard)
        first = adapter.intent("draft", session_ref="conversation", command_id="z",
                               content=content("Хочу подготовиться к защите А-17."))
        assert first["status"] == "ready", first
        first_count = len(calls)
        request["origin"]["windows"] = [{"start": "2027-01-04T18:00:00+03:00", "minutes": 30},
                                         {"start": "2027-01-07T18:00:00+03:00", "minutes": 30}]
        correction = content("Исправление: два раза по полчаса в неделю. Остальные условия прежние.")
        second = adapter.intent("draft", session_ref="conversation", command_id="a",
                                content=correction)
        assert second["status"] == "ready", second
        sent_count = len(calls)
        reopened = MasteryAdapter(Path(folder), guard=guard)
        recovered = reopened.recover_intent("draft", session_ref="conversation", command_id="a")
        repeat = reopened.intent("draft", session_ref="conversation", command_id="a",
            content=correction)
        assert second == recovered == repeat
        assert [m["command_id"] for m in second["state"]["messages"]] == ["z", "a"]
        assert first_count >= 1 and sent_count > first_count and len(calls) == sent_count
        assert [m["text"] for m in second["state"]["messages"]] == [
            first["events"][0]["text"], second["events"][0]["text"]]
        public = [safe_intent_text(m["text"]) for m in second["state"]["messages"]]
        assert all("[[answer:" not in t for t in public)
        assert all("2 часа" not in t and "два часа" not in t.lower() for t in public)
        confirmed = context(request)
        assert confirmed["weeklyMinutes"] == 60 and confirmed["sessionsPerWeek"] == 2
        assert confirmed["languages"]["reading"] == ["en"] and confirmed["languages"]["explanation"] == "ru"
        print(json.dumps({"public_text": public, "confirmed": confirmed,
                          "reopened": True,
                          "model_requests": len(calls), "first_requests": first_count},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
