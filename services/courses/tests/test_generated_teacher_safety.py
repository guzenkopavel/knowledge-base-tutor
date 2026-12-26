"""Generated technical content must not enter the public speech projection."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor import mastery_gateway as gateway
from services.courses.learning import mastery, voice_mastery
from services.courses.learning.presentation import safe_teacher_text


@pytest.mark.parametrize("technical", [
    "```html\n<script>alert(1)</script>\n```",
    "<html><body>example</body></html>",
    "&lt;script&gt;alert(1)&lt;/script&gt;",
    "import os\nprint(os.environ)",
    '{"api_key": "private"}',
    "API_TOKEN=private",
    "SELECT secret FROM accounts",
])
def test_generated_code_never_reaches_speech(technical, monkeypatch):
    calls = []

    class Upstream(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            calls.append(1)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": {"role": "assistant", "content": technical}}],
                "usage": {"total_tokens": 10}}).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream:
        thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        thread.start()
        monkeypatch.setattr(gateway.local_model, "URL", f"http://127.0.0.1:{upstream.server_port}/chat")
        try:
            with gateway.mastery_gateway() as (profile, server, _):
                server.lesson_guard, server.lesson_binding = synthetic_guard(), "binding"
                server.lesson_operation, server.lesson_mode = "command", "study"
                with httpx.Client(trust_env=False) as client:
                    response = client.post(profile["base_url"] + "/chat/completions",
                        headers={"Authorization": "Bearer " + profile["api_key"]},
                        json={"model": gateway.local_model.MODEL, "messages": [{"role": "user", "content": "Урок"}]})
                text = response.json()["choices"][0]["message"]["content"]
        finally:
            upstream.shutdown()
    assert calls == [1]
    message = mastery._public_message({"id": "m", "role": "teacher", "text": text}, "ru")
    assert technical not in message["text"]
    assert safe_teacher_text(text) == ""
    approved = "Сравните положение тела в начале и конце участка."
    public = {"version": 1, "generation": 1, "status": "ready", "actionId": None, "prompt": "",
              "messages": [message, {"id": "approved", "role": "teacher", "text": approved}]}
    monkeypatch.setattr(voice_mastery, "_valid_binding", lambda _: True)
    monkeypatch.setattr(mastery, "binding", lambda *_: ({"stage": "mastery", "state": {}}, {}))
    monkeypatch.setattr(mastery, "public", lambda *_: public)
    spoken = voice_mastery._speech_items(None, None, "mastery", "target", authorized=True)
    assert [item["text"] for item in spoken] == ["Техническое содержимое сообщения скрыто.", approved]
    assert calls == [1]


def test_ordinary_subject_text_remains_available():
    for text in ("Импорт данных требует проверки прав.", "Координата x = 3 м.",
                 "Какая информация доступна другому сотруднику?"):
        assert safe_teacher_text(text) == text
