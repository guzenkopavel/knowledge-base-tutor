"""Exercise a native F6 card and one submission with local Ollama.

Run only in the shared model slot. A failed or unknown turn is never retried.
"""
import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor import mastery
from services.courses.engine.deeptutor.guard import SourceFragment
from services.courses.engine.deeptutor.mastery import MasteryAdapter


def main():
    os.environ["COURSES_MASTERY_DIAGNOSTICS"] = "1"
    text = ("F1. Координата тележки x в метрах в моменты t в секундах. "
            "t = [0, 2, 4, 6], x = [0, 6, 6, 2]. Между точками движение линейное. "
            "Путь равен сумме модулей изменений координаты. "
            "Средняя путевая скорость равна пути, делённому на время.")
    source = SourceFragment("lab", "F1", "1", "motion", "explain", text,
                            hashlib.sha256(text.encode()).hexdigest())
    guard = replace(synthetic_guard(), sources=(source,), selected=(source.key,),
                    tool_options=lambda: [{"source": {"id": "F1", "revision": 1, "digest": source.sha256},
                        "kind": "motion.linear", "units": ["s", "m"],
                        "actions": ["read-position", "seek", "select-interval", "write-work"],
                        "limits": {"maxPoints": 100}}])
    with TemporaryDirectory(prefix="persea-card-") as folder:
        adapter = MasteryAdapter(Path(folder), guard=guard)
        adapter.create("f6", {"title": "Физика 6 класс", "description": "Движение по прямой",
            "objectives": [{"title": "Средняя путевая скорость", "description": "Читать данные движения"}]})
        first = adapter.turn("f6", command_id="start", content=(
            "Начни короткое занятие по средней путевой скорости. Используй разрешённые данные F1. "
            "Предложи вычислить среднюю путевую скорость за весь интервал от 0 до 6 с. "
            "Создай карточку одного проверяемого задания с данными и полем для короткого ответа. "
            "Дождись моего ответа."),
            learner_context={"presentation": "Хочу сам решить задачу по предоставленным данным."})
        q = first["state"]["pending_question"]
        print(json.dumps({"start_status": first["status"], "has_card": bool(q),
                          "has_active_reply": bool(first["state"]["active_action"]),
                          "public_text": "".join(e["data"]["text"] for e in first["events"]
                                                 if e["type"] == "content") if not q else None,
                          "question": q.get("prompt") if q else None}, ensure_ascii=False), flush=True)
        assert first["status"] == "ready" and q, "native_card_not_proven"
        result = adapter.turn("f6", command_id="answer", content="",
                              mastery_answer={"question_id": q["question_id"], "text": "1,67 м/с"})
        print(json.dumps({"answer_status": result["status"], "attempts": len(result["state"]["attempts"])},
                         ensure_ascii=False), flush=True)
        assert result["status"] in {"ready", "waiting_input"} and len(result["state"]["attempts"]) == 1
        key = str(Path(folder).resolve() / mastery._digest("f6"))
        if key in mastery._LIVE:
            mastery._close(key)
        assert key not in mastery._LIVE
        reopened = MasteryAdapter(Path(folder), guard=guard)
        recovered = reopened.recover("f6", command_id="answer")
        assert recovered["status"] == "ready" and recovered["state"]["attempts"] == result["state"]["attempts"]
        print(json.dumps({"cold_recovery": recovered["status"], "attempts": len(recovered["state"]["attempts"])}),
              flush=True)


if __name__ == "__main__":
    main()
