"""Run a synthetic F6 lesson with the fixed local Ollama model.

From the repository root: .venv/bin/python -B scripts/learning_lab/mastery_probe.py
Set PYTHONPATH=. when running directly. No external provider is configured.
"""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from services.courses.engine.deeptutor.guard import LessonGuard
from services.courses.engine.deeptutor.mastery import MasteryAdapter


def synthetic_guard(purpose="study"):
    """In-memory authority for synthetic local probes only."""
    lock, reservations = Lock(), {}

    def reserve(binding, request, amount):
        with lock:
            key = (binding, request)
            if key in reservations:
                return False
            reservations[key] = amount
            return True

    def settle(binding, request, usage):
        # Unknown usage stays reserved for the lifetime of the probe.
        with lock:
            if usage and "total_tokens" in usage:
                reservations[(binding, request)] = usage["total_tokens"]

    tools = {"mastery_quiz", "mastery_grade", "mastery_assess", "mastery_status",
             "mastery_skip_question", "ask_user"}
    if purpose == "authoring":
        tools |= {"mastery_build", "mastery_revise"}
    return LessonGuard(("synthetic", "lab", "learner"), 1, (), frozenset(tools),
                       purpose, 1024, 1024 * 1024, lambda *_: True, reserve, settle)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", type=Path, help="Keep private synthetic journals in this directory")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="persea-mastery-") as tmp:
        adapter = MasteryAdapter(args.keep or Path(tmp), guard=synthetic_guard())
        binding = "synthetic-f6"
        topic = {"title": "Физика 6 класс", "description": "Движение и скорость",
                 "objectives": [{"id": "average_speed", "title": "Средняя путевая скорость",
                                 "description": "Вычислять среднюю путевую скорость по пути и времени"}]}
        adapter.create(binding, topic)
        first = adapter.turn(binding, command_id="begin", content=(
            "Начни короткое занятие по средней путевой скорости для шестого класса. "
            "Предложи мне одну задачу: за 6 секунд пройдено 10 метров. "
            "Попроси вычислить среднюю путевую скорость самостоятельно. "
            "Дождись моего ответа."
        ))
        q = first["state"]["pending_question"]
        action = first["state"]["active_action"]
        if q:
            result = adapter.turn(binding, command_id="reply", content="",
                                  mastery_answer={"question_id": q["question_id"], "text": "1,67 м/с"})
        elif action:
            result = adapter.turn(binding, command_id="reply", content="",
                                  user_reply={"action_id": action["action_id"], "text": "1,67 м/с"})
        else:
            result = adapter.turn(binding, command_id="reply", content=(
                "Я решил задачу. Моя средняя скорость 1,67 м/с. Проверь мой ответ "
                "и объясни, как проверить единицу измерения."
            ))
        assert first["status"] in {"ready", "waiting_input"} and result["status"] in {"ready", "waiting_input"}
        content = "\n".join(e["data"]["text"] for e in result["events"] if e["type"] == "content")
        assert content or q or action, result
        assert not any(code in content for code in (
            "teaching_strategy", "probe_first", "teach_first", "knowledge_point_id",
            "_mastery_", "mastery_status", "mastery_quiz",
        )), content
        print(json.dumps({"first_status": first["status"], "question": q, "action": action,
                          "first_content": [e["data"] for e in first["events"] if e["type"] == "content"],
                          "reply_status": result["status"], "attempts": result["state"]["attempts"],
                          "reply_content": [e["data"] for e in result["events"] if e["type"] == "content"]},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
