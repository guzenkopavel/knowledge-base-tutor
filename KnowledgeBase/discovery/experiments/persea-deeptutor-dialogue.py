"""Isolated discovery probe for DeepTutor 37d9d984, with a scripted local model.

From the root, use PYTHONPATH=. .venv/bin/python -B <this-file>.
The A1 model gateway is replaced. REST, WebSocket and native state are real.
"""

import json
import secrets
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from services.courses.engine.deeptutor.wire import turn

runtime = import_module("services.courses.engine.deeptutor.runtime")
PROMPT = (
    "За 6 секунд пройдено 10 метров. Какова средняя путевая скорость? Укажи единицу."
)
HINT = "Раздели десять метров на все шесть секунд. Получится примерно 1,67 м/с."
KEY = "1,67 м/с"
REPLY = "1,67"
COURSE = {
    "name": "Физика",
    "goal": "Средняя путевая скорость",
    "modules": [
        {
            "name": "Движение",
            "objective": "Вычислить среднюю путевую скорость",
            "knowledge_points": [
                {"name": "Средняя путевая скорость", "type": "procedure"}
            ],
        }
    ],
}


@contextmanager
def scripted_gateway():
    key = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if (
                self.path != "/v1/chat/completions"
                or self.headers.get("Authorization") != "Bearer " + key
            ):
                self.send_error(403)
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            tools = {t["function"]["name"] for t in request.get("tools", [])}
            if tools and self.server.on_tool_request:
                self.server.on_tool_request(request, tools)
            msg = {
                "role": "assistant",
                "content": self.server.text if tools else self.server.plain_text,
            }
            finish = "stop"
            if self.server.planned and self.server.planned[0] in tools:
                name, args = self.server.planned
                self.server.planned = None
                call = {
                    "index": 0,
                    "id": "call_" + uuid.uuid4().hex,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(args, ensure_ascii=False),
                    },
                }
                msg = {"role": "assistant", "content": "", "tool_calls": [call]}
                finish = "tool_calls"
            result = {
                "id": "chatcmpl-" + uuid.uuid4().hex,
                "created": 1,
                "model": request["model"],
            }
            if request.get("stream"):
                result.update(object="chat.completion.chunk")
                raw = ""
                for delta, reason in [(msg, None), ({}, finish)]:
                    choice = {"index": 0, "delta": delta, "finish_reason": reason}
                    raw += (
                        "data: " + json.dumps(dict(**result, choices=[choice])) + "\n\n"
                    )
                raw += "data: [DONE]\n\n"
                mime = "text/event-stream"
            else:
                choice = {"index": 0, "message": msg, "finish_reason": finish}
                raw = json.dumps(
                    dict(**result, object="chat.completion", choices=[choice])
                )
                mime = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.end_headers()
            self.wfile.write(raw.encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.planned = None
        server.on_tool_request = None
        server.text = "Хорошо."
        server.plain_text = "Хорошо."
        Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        model = "deepseek/synthetic"
        try:
            yield (
                {
                    "id": "pilot",
                    "name": "pilot",
                    "binding": "openai",
                    "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                    "api_key": key,
                    "models": [{"id": "ds", "name": model, "model": model}],
                },
                server,
                [],
            )
        finally:
            server.shutdown()


def conversation(api, port, server, course):
    path = api.post("topics", json=course).raise_for_status().json()["path_id"]
    topic = api.get("topics/" + path).raise_for_status().json()

    def progress():
        return api.get("progress/" + path).raise_for_status().json()

    def ask(content, **kw):
        req = dict(
            type="start_turn",
            capability="mastery_path",
            workspace_mode="mastery_path",
            mastery_path_id=path,
            mastery_session_mode="study",
            language="en",
            client_submission_id=uuid.uuid4().hex,
            memory_references=[],
            content=content,
            tools=[],
            **kw,
        )
        # The previous turn can still own the session briefly after 'done'.
        # Only retry an explicit pre-start rejection, with the same submission id.
        deadline = time.monotonic() + 10
        while True:
            events = list(turn(port, req, timeout=20))
            e = events[0]
            if not (
                len(events) == 1
                and e["type"] == "protocol_error"
                and e.get("error_code") == "start_turn_rejected"
                and e.get("retryable")
                and not e.get("turn_id")
                and time.monotonic() < deadline
            ):
                break
            time.sleep(0.15)
        assert events[-1]["type"] == "done" and server.planned is None, (
            [e["type"] for e in events],
            events[-1].get("error_code"),
            server.planned,
        )
        return events

    return ask, progress, topic["map"]["modules"][0]["knowledge_points"]


def group(api, port, server):
    # Short labels exercise independent parts only. They cannot validate a written argument.
    rows = [
        ("Сохранность", "Для кого сохранить черновик?", "Анна"),
        ("Видимость", "Превью скрыто?", "да"),
        ("Авторство", "Кто автор?", "Анна"),
        ("Обоснование", "Почему не отправлять?", "нет согласия"),
    ]
    course = {
        "name": "Mobile AppSec",
        "goal": "Требования к работе с общим планшетом",
        "modules": [
            {
                "name": "A-17",
                "objective": "Сохранить черновик без раскрытия данных",
                "knowledge_points": [
                    {"name": name, "type": "procedure"} for name, _, _ in rows
                ],
            }
        ],
    }
    ask, progress, points = conversation(api, port, server, course)
    questions = [
        {
            "knowledge_point_id": point["id"],
            "question_type": "short",
            "question": prompt,
            "expected_answer": answer,
        }
        for point, (_, prompt, answer) in zip(points, rows, strict=True)
    ]
    server.planned = ("mastery_quiz", {"questions": questions})
    events = ask("Дай задание на проверку требований к конфиденциальности.")
    sid = next(e["session_id"] for e in events if e.get("session_id"))
    pending = progress()["pending_question"]
    qid = pending["question_id"]
    ids = [q["question_id"] for q in pending["questions"]]
    server.planned = (
        "mastery_quiz",
        {"pending_action": "resume", "resume_question_id": qid},
    )
    ask("Повтори условие", session_id=sid)
    current = progress()["pending_question"]
    assert current["question_id"] == qid and ids == [
        q["question_id"] for q in current["questions"]
    ]
    for start, end in [(0, 1), (1, 4)]:
        answers = {ids[i]: rows[i][2] for i in range(start, end)}
        text = "\n".join(answers.values())
        ask(
            text,
            session_id=sid,
            mastery_answer={"question_id": qid, "text": text, "answers": answers},
        )
        state = progress()
        attempts = state["quiz_attempts"]
        assert len(attempts) == end and {a["question_id"] for a in attempts} == set(
            ids[:end]
        )
        assert bool(state.get("pending_question")) == (end < 4)
    print("A-17 | resume kept all ids | 1 + 3 → 4 attempts, closed")


def exercise(api, port, server, *, explicit, help_in_chat=False):
    ask, progress, points = conversation(api, port, server, COURSE)
    server.planned = (
        "mastery_quiz",
        {
            "knowledge_point_id": points[0]["id"],
            "question_type": "short",
            "question": PROMPT,
            "expected_answer": KEY,
            "explanation": "Скорость равна отношению пути ко времени.",
        },
    )
    events = ask("Предложи задачу на скорость.")
    session = next(e for e in events if e["type"] == "session")
    sid = session["session_id"]
    qid = progress()["pending_question"]["question_id"]
    assert KEY not in json.dumps(events, ensure_ascii=False)
    assert any(
        e["type"] == "tool_result" and PROMPT in json.dumps(e, ensure_ascii=False)
        for e in events
    )
    # New connection after the completed turn. No learner-facing output was played.
    replay = list(
        turn(
            port,
            {
                "type": "subscribe_turn",
                "turn_id": session["turn_id"],
                "after_seq": session["seq"],
            },
            timeout=20,
        )
    )
    assert replay[-1]["type"] == "done" and any(
        e["type"] == "tool_result" for e in replay
    )
    if help_in_chat:
        # A normal chat response discloses the answer. No separate help event.
        server.text = HINT
        events = ask("С чего начать расчёт?", session_id=sid)
        server.text = "Хорошо."
        text = "".join(
            str(e.get("content", "")) for e in events if e["type"] == "content"
        )
        assert HINT in text and all(e["type"] != "tool_call" for e in events)
    else:
        ask("Уточни, что означает ось времени?", session_id=sid)
        ask(REPLY, session_id=sid)
    state = progress()
    assert (
        state["pending_question"]["question_id"] == qid and not state["quiz_attempts"]
    )
    if explicit:
        # The model issues no tool call. A card submission can grade before the chat starts.
        events = ask(
            REPLY, session_id=sid, mastery_answer={"question_id": qid, "text": REPLY}
        )
        kinds = [e["type"] for e in events]
        assert (
            kinds.index("tool_result") < kinds.index("stage_start")
            and "tool_call" not in kinds
        )
    else:
        # Same free text, this time the model elects to grade. No mastery_answer field.
        server.planned = ("mastery_grade", {"question_id": qid, "answer": REPLY})
        events = ask(REPLY, session_id=sid)
        assert any(
            e["type"] == "tool_call" and e["content"] == "mastery_grade" for e in events
        )
    (attempt,) = progress()["quiz_attempts"]
    assert (
        attempt["question_id"] == qid
        and attempt["result"] == "correct"
        and attempt["independent"]
    )
    if help_in_chat:
        assert attempt["assistance_used"] is False
        print(
            "card after plain-text solution | assistance_used=False, independent=True"
        )
    else:
        print(
            "card" if explicit else "chat + mastery_grade",
            "| replay and clarification OK | 1,67 → correct, independent",
        )


if __name__ == "__main__":
    with (
        TemporaryDirectory() as tmp,
        patch.object(runtime, "gateway", scripted_gateway),
        runtime.runtime(Path(tmp)) as (api, port, server, _),
    ):
        for explicit in (False, True):
            exercise(api, port, server, explicit=explicit)
        exercise(api, port, server, explicit=True, help_in_chat=True)
        group(api, port, server)
