"""One local native A-17 selection. The display broker is a controlled fixture.

Run only in the coordinated Ollama slot. This does not prove browser delivery
or grant credit. The native card is created by the teacher, not by the fixture.
"""
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor import mastery
from services.courses.engine.deeptutor.guard import SourceFragment
from services.courses.learning.tool_catalog import SUBMISSIONS, TEMPLATES
from services.courses.learning.tool_sources import ASSESSMENT_REVIEWED


def main():
    _, data = ASSESSMENT_REVIEWED["A-17"]
    text = "\n".join(f'{e["time"]} {e["label"]}' for e in data["events"])
    source = SourceFragment("lab", "A-17", "1", "case", "explain", text,
                            hashlib.sha256(text.encode()).hexdigest())
    calls, reservations = [], {}
    selected = False
    lock = Lock()
    option = {"id": "a" * 32, "sourceId": "A-17", "operation": "appsec.timeline@1",
              "requestKey": "b" * 32, "criterion": "visibility", "mode": "assessment",
              "actions": sorted(TEMPLATES["appsec.timeline@1"].actions),
              "submission": sorted(SUBMISSIONS["appsec.timeline@1"]),
              "helpAllowed": False, "requiresConsent": False, "panels": []}

    def broker(binding, operation, args):
        nonlocal selected
        assert binding == "appsec-mcp"
        calls.append(operation)
        if operation == "options":
            return {"status": "available", "contextVersion": "c" * 32, "goal": "privacy",
                    "options": [option], "nextOffset": None, "activePresentations": []}
        if operation == "present":
            assert args["optionId"] == option["id"] and args["operation"] == option["operation"]
            assert args["contextVersion"] == "c" * 32 and args["requestKey"] == option["requestKey"]
            selected = True
            return {"status": "queued", "id": "presentation"}
        if operation == "assessment_context":
            assert selected and args == {"presentationId": "presentation"}
            return {"status": "authorized", "id": "presentation", "revision": 1,
                    "context": {"kind": "case.events", "data": data, "fields": [
                        {"id": "retention", "title": "Проверить сохранность работы", "unit": None},
                        {"id": "visibility", "title": "Проверить видимость записи", "unit": None},
                        {"id": "authorship", "title": "Определить автора отправки", "unit": None},
                        {"id": "justification", "title": "Обосновать решение", "unit": None}]}}
        if operation == "assessment_question":
            return ({"status": "authorized", "id": "presentation", "revision": 1}
                    if selected and args == {"goal": "privacy"} else {"status": "none"})
        if operation == "question":
            assert args == {"presentationId": "presentation", "goal": "privacy", "revision": 1}
            return {"status": "queued", "id": "presentation"}
        raise ValueError(operation)

    def reserve(binding, request, amount):
        with lock:
            used = sum(reservations.values())
            allowed = request not in reservations and len(reservations) < 8 and used + amount <= 100_000
            print(json.dumps({"reserved_or_spent": used, "requested": amount, "allowed": allowed}), flush=True)
            if allowed:
                reservations[request] = amount
            return allowed

    def settle(binding, request, usage):
        if usage and type(usage.get("total_tokens")) is int:
            with lock:
                reservations[request] = usage["total_tokens"]
        print(json.dumps({"usage": usage}), flush=True)

    guard = replace(synthetic_guard(), sources=(source,), selected=(source.key,),
                    lesson_tools=broker, reserve=reserve, settle=settle)
    with TemporaryDirectory(prefix="persea-appsec-probe-") as folder:
        adapter = mastery.MasteryAdapter(Path(folder), guard=guard)
        try:
            adapter.create("appsec-mcp", {"title": "Mobile AppSec", "description": "Общий планшет",
                "objectives": [{"id": "privacy", "title": "Проверка видимости",
                                "description": "Проверить сохранность, видимость и авторство решения"}]})
            result = adapter.turn("appsec-mcp", command_id="diagnostic", diagnostic=True,
                content="Хочу самостоятельно проверить решение по смене на общем планшете. "
                        "Дай задание с полем для ответа по доступной истории и дождись ответа.")
            question = result["state"].get("pending_question") or {}
            print(json.dumps({"status": result["status"], "broker_calls": calls,
                "presentation_linked": bool(question.get("presentation_id")),
                "question": question.get("prompt"), "spent_or_reserved": sum(reservations.values()),
                "browser_delivery_verified": False}, ensure_ascii=False), flush=True)
            if not question.get("presentation_id"):
                raise SystemExit(1)
        finally:
            for key in list(mastery._LIVE):
                mastery._close(key)


if __name__ == "__main__":
    main()
