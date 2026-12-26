"""Probe real native MCP selection with local Ollama and a synthetic scoped broker.

Run only in the coordinated model slot. No retries or external providers.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor import mastery, mastery_gateway
from services.courses.engine.deeptutor.guard import SourceFragment
from services.courses.engine.deeptutor.mastery import MasteryAdapter
from services.courses.learning.tool_catalog import SUBMISSIONS, TEMPLATES


def cold_state(root, source):
    child = (
        "import json,sys; from pathlib import Path; from dataclasses import replace; "
        "from scripts.learning_lab.mastery_probe import synthetic_guard,MasteryAdapter; "
        "from services.courses.engine.deeptutor.guard import SourceFragment; "
        "p=json.load(sys.stdin); s=SourceFragment(**p['source']); "
        "g=replace(synthetic_guard(),sources=(s,),selected=(s.key,),lesson_tools=lambda *_: {}); "
        "print(json.dumps(MasteryAdapter(Path(p['root']),guard=g).read('f6-mcp')['state']))"
    )
    result = subprocess.run([sys.executable, "-B", "-c", child],
        input=json.dumps({"source": asdict(source), "root": str(root)}),
        capture_output=True, text=True, check=True, timeout=90)
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--natural", action="store_true", help="Ask without naming a representation")
    parser.add_argument("--cold-answer", action="store_true", help="Submit the matching speed card once and cold-read")
    parser.add_argument("--two-turn", action="store_true", help="Show a view, then request a card in a separate turn")
    parser.add_argument("--assessment", action="store_true", help="Simulate an authorized assessment display, then request an independent card")
    args = parser.parse_args()
    assessment = args.assessment
    original_infer = mastery_gateway._infer
    async def traced_infer(guard, binding, body):
        response = await original_infer(guard, binding, body)
        names = set()
        for line in response.content.splitlines():
            raw = line[5:].strip() if line.startswith(b"data:") else line
            if not raw or raw == b"[DONE]":
                continue
            try:
                for choice in json.loads(raw).get("choices", []):
                    message = choice.get("delta") or choice.get("message") or {}
                    names.update(c["function"]["name"] for c in message.get("tool_calls", [])
                                 if c.get("function", {}).get("name"))
            except (ValueError, KeyError, TypeError):
                pass
        usage = mastery_gateway._usage(response.content, body.get("stream", False)) if response.is_success else None
        print(json.dumps({"offered": [t["function"]["name"] for t in body.get("tools", [])],
                          "selected": sorted(names), "usage": usage}, ensure_ascii=False), flush=True)
        return response
    mastery_gateway._infer = traced_infer
    text = ("F1. Координата x в метрах, время t в секундах. "
            "t = [0, 2, 4, 6], x = [0, 6, 6, 2]. "
            "Между точками движение линейное. Путь равен сумме модулей изменений координаты.")
    sha = hashlib.sha256(text.encode()).hexdigest()
    source = SourceFragment("lab", "F1", "1", "motion", "explain", text, sha)
    calls, usage, reservations = [], [], {}
    lock = Lock()
    shown = [False]
    selected_assessment = [False]
    option = {"id": "a" * 32, "sourceId": "F1",
              "operation": "physics.ruler@1", "requestKey": "b" * 32,
              "criterion": "speed", "mode": "assessment" if args.assessment else "training",
              "actions": sorted(TEMPLATES["physics.ruler@1"].actions),
              "submission": sorted(SUBMISSIONS["physics.ruler@1"]),
              "helpAllowed": not assessment, "requiresConsent": False,
              "panels": [] if assessment else ["position", "distance"]}
    def lesson(binding, operation, args):
        assert binding == "f6-mcp"
        calls.append(operation)
        if operation == "options":
            return {"status": "available", "contextVersion": "c" * 32, "goal": "speed", "options": [option],
                    "nextOffset": None,
                    "activePresentations": [{"id": "ruler-presentation", "revision": 1}]
                    if shown[0] else []}
        if operation == "present":
            assert args["contextVersion"] == "c" * 32 and args["optionId"] == option["id"]
            assert args["requestKey"] == option["requestKey"] and args["operation"] == option["operation"]
            if args["optionId"] == option["id"] and args["operation"] == option["operation"]:
                selected_assessment[0] = assessment
            return {"status": "queued", "id": "ruler-presentation"}
        if operation == "assessment_question":
            assert args == {"goal": "speed"}
            return ({"status": "authorized", "id": "ruler-presentation", "revision": 1}
                    if selected_assessment[0] else {"status": "none"})
        if operation == "assessment_context":
            assert args == {"presentationId": "ruler-presentation"} and selected_assessment[0]
            return {"status": "authorized", "id": "ruler-presentation", "revision": 1,
                    "context": {"kind": "motion.linear", "data": {"kind": "motion.linear",
                        "units": ["s", "m"], "t": [0, 2, 4, 6], "x": [0, 6, 6, 2]},
                        "fields": [{"id": "speed", "title": "Средняя путевая скорость", "unit": "м/с"}]}}
        if operation == "question":
            assert args == {"presentationId": "ruler-presentation", "goal": "speed",
                            **({"revision": 1} if assessment else {})}
            return {"id": "ruler-presentation", "status": "queued"}
        if operation == "observe":
            return {"status": "shown" if shown[0] else "queued", "id": "ruler-presentation",
                    "requestKey": "control-key", "control": {"revision": 1, "open": True,
                    "controller": "teacher", "shownParts": ["clock", "cart"]} if shown[0] else {}}
        if operation == "control":
            return {"revision": args["revision"] + 1, "status": "queued"}
        raise ValueError(operation)
    base = synthetic_guard()
    def reserve(binding, request, amount):
        with lock:
            limit = 70_000 if assessment else 300_000
            used = sum(reservations.values())
            allowed = request not in reservations and len(reservations) < 8 and used + amount <= limit
            print(json.dumps({"budget": {"limit": limit, "committed_or_reserved": used,
                                        "requested": amount, "allowed": allowed}}), flush=True)
            if allowed:
                reservations[request] = amount
            return allowed
    def settle(binding, request, measured):
        with lock:
            usage.append(measured)
            if measured and type(measured.get("total_tokens")) is int:
                reservations[request] = measured["total_tokens"]
    guard = replace(base, sources=(source,), selected=(source.key,), lesson_tools=lesson,
                    reserve=reserve, settle=settle, tool_options=lambda: [{
                        "source": {"id": "F1", "revision": 1, "digest": sha},
                        "kind": "motion.linear", "units": ["s", "m"],
                        "actions": ["read-position", "seek", "step", "write-work"],
                        "limits": {"maxPoints": 100}}])
    with TemporaryDirectory(prefix="persea-mcp-probe-") as folder:
        adapter = MasteryAdapter(Path(folder), guard=guard)
        adapter.create("f6-mcp", {"title": "Физика 6 класс", "description": "Движение по прямой",
            "objectives": [{"id": "speed", "title": "Средняя путевая скорость",
                            "description": "Читать данные движения"}]})
        prompt = ("Хочу сам передвинуть указатель времени и посмотреть положение тела. "
                  "Дай мне это сделать на доступной опоре."
                  if args.natural else
                  "Начни занятие. Покажи доступную линейку движения F1 из разрешённых представлений. "
                  "Предложи карточку с полем короткого ответа о средней путевой скорости за 6 секунд. "
                  "Дождись моего ответа.")
        if args.two_turn or args.assessment:
            prompt = ("Хочу сам передвинуть указатель времени и посмотреть положение тела. "
                      "Покажи доступную линейку движения.")
        if args.assessment:
            prompt = ("Хочу самостоятельно проверить, умею ли находить среднюю путевую скорость. "
                      "Предъяви разрешённые данные движения и дай независимую карточку задания "
                      "с коротким полем ответа о средней путевой скорости за 6 секунд. "
                      "Дождись моего ответа.")
        result = adapter.turn("f6-mcp", command_id="start", content=prompt, diagnostic=assessment,
                              learner_context={"presentation": "Хочу наблюдать движение самостоятельно."})
        if args.two_turn and not args.assessment:
            assert result["status"] == "ready" and "present" in calls
            # The synthetic client confirms display only after the first turn.
            shown[0] = True
            result = adapter.turn("f6-mcp", command_id="card", content=(
                "Хочу решить задачу по показанной линейке. Дай карточку с полем ответа "
                "о средней путевой скорости за 6 секунд. Дождись моего ответа."),
                example_task=True, lesson_context={"presentationId": "ruler-presentation",
                    "resourceId": "ruler-presentation", "resourceVersion": "1",
                    "kind": "motion.linear", "data": {"t": [0, 2, 4, 6], "x": [0, 6, 6, 2]},
                    "address": {"time": 2}})
        q = result["state"].get("pending_question") or {}
        print(json.dumps({"status": result["status"], "broker_calls": calls, "usage": usage,
                          "has_card": bool(q), "presentation_linked": bool(q.get("presentation_id")),
                          "public_text": "".join(e["data"]["text"] for e in result["events"]
                                                 if e["type"] == "content")},
                         ensure_ascii=False), flush=True)
        assert result["status"] in {"ready", "waiting_input"} and "present" in calls
        if not args.natural:
            assert q.get("presentation_id")
        if args.cold_answer or args.two_turn or args.assessment:
            prompt = q.get("prompt", "").lower()
            if (not q.get("presentation_id") or q.get("question_type") != "short"
                or "скорост" not in prompt or "6" not in prompt or "средн" not in prompt
                or q.get("questions")):
                raise RuntimeError("Card does not match the known six-second average-speed exercise")
            if assessment:
                # Only a simulated client confirms actual display after the native
                # card was created. This is not evidence of browser delivery.
                shown[0] = True
            answer = {"question_id": q["question_id"], "text": "1,67 м/с"}
            submitted = adapter.turn("f6-mcp", command_id="answer", content="", mastery_answer=answer)
            assert len(submitted["state"]["attempts"]) == 1, submitted["status"]
            for key in list(mastery._LIVE):
                mastery._close(key)
            state = cold_state(adapter.root, source)
            assert state == submitted["state"] and len(state["attempts"]) == 1
            print(json.dumps({"cold_read": "matched", "attempts": len(state["attempts"]),
                              "answer_status": submitted["status"]}), flush=True)


if __name__ == "__main__":
    main()
