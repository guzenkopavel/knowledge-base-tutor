"""Exercise a separate help turn beside a held native question, using local Ollama."""
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor.guard import SourceFragment
from services.courses.engine.deeptutor.mastery import MasteryAdapter


def main():
    with TemporaryDirectory(prefix="persea-help-") as folder:
        text = ("Средняя путевая скорость равна всему пройденному пути, делённому на всё время. "
                "Тележка прошла 10 метров за 6 секунд. Единица скорости — метр в секунду.")
        source = SourceFragment("physics", "motion", "1", "speed", "explain", text,
                                hashlib.sha256(text.encode()).hexdigest())
        guard = replace(synthetic_guard(), sources=(source,), selected=(source.key,))
        a = MasteryAdapter(Path(folder), guard=guard)
        binding = "help-physics"
        a.create(binding, {"title": "Средняя скорость", "description": "Физика 6 класс",
            "objectives": [{"id": "speed", "title": "Средняя скорость",
                            "description": "Вычислять среднюю скорость по пути и времени"}]})
        first = a.turn(binding, command_id="start", content=(
            "Начни занятие по средней путевой скорости. Я хочу сам решить задачу "
            "про тележку, которая прошла 10 метров за 6 секунд. Задай мне один "
            "понятный вопрос по этой задаче и дождись моего ответа."),
            learner_context={"goal": "Самостоятельно решить задачу про тележку",
                             "presentation": "Сначала хочу сам решить задачу."})
        q, action = first["state"]["pending_question"], first["state"]["active_action"]
        prompt = first["state"].get("text_prompt")
        for i in range(2):
            if q or action or prompt or first["status"] != "ready":
                break
            first = a.turn(binding, command_id="clarify-" + str(i), content=(
                "Я пока не выбрал единицу ответа. Помоги уточнить, в каких единицах "
                "мне удобнее отвечать, и дождись моего выбора."))
            q, action = first["state"]["pending_question"], first["state"]["active_action"]
            prompt = first["state"].get("text_prompt")
        assert q or action or prompt, first
        aid, qid = (action or prompt or {}).get("action_id"), (q or {}).get("question_id")
        help_result = a.help(binding, command_id="help", content="Дай небольшую подсказку, с чего начать решение.",
                             action_id=aid, question_id=qid)
        assert help_result["status"] == "ready", help_result
        assert a.recover_help(binding, command_id="help") == help_result
        assert a.help(binding, command_id="help", content="Дай небольшую подсказку, с чего начать решение.",
                      action_id=aid, question_id=qid) == help_result
        held = a.read(binding)["state"]
        assert (held["active_action"] or held.get("text_prompt") or {}).get("action_id") == aid
        assert (held["pending_question"] or {}).get("question_id") == qid
        args = ({"user_reply": {"action_id": aid, "text": "1,67 м/с"}} if action else
                {"mastery_answer": {"question_id": qid, "text": "1,67 м/с"}} if q else {})
        answered = a.turn(binding, command_id="answer", content="1,67 м/с" if prompt else "", help_context=["help"], **args)
        assert answered["status"] in {"ready", "waiting_input"}, answered
        print(json.dumps({"held_action": bool(action), "held_question": bool(q),
                          "help": help_result, "answer_status": answered["status"]},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
