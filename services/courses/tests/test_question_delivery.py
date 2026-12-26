"""Question text can contain help even when its ID belongs to the question."""

from services.courses.learning import assistance


def test_only_delivered_stop_method_is_help(monkeypatch):
    calls = []
    monkeypatch.setattr(assistance, "possible", lambda *args: {"stop", "distance"})
    monkeypatch.setattr(assistance.work, "assist", lambda db, a, criteria, source: calls.append(("shown", criteria, source)))
    monkeypatch.setattr(assistance.work, "uncertain_assist", lambda db, a, criteria: calls.append(("uncertain", criteria)))
    attempt = {"subject_type": "motion.v1", "criteria": {"stop": 1, "distance": 1}}
    text = "Время покоя означает горизонтальные участки графика. Назови остановку и путь."
    left = text.index("Назови")
    assistance.question_delivery(None, None, "e", attempt, "q", text, left, len(text))
    assert not calls
    assistance.question_delivery(None, None, "e", attempt, "q", text, 0, 10)
    assert calls.pop() == ("uncertain", {"stop"})
    assistance.question_delivery(None, None, "e", attempt, "q", text, None, None, complete=True)
    assert calls.pop() == ("shown", {"stop"}, "q")
    assistance.question_delivery(None, None, "e", attempt, "q", "Назови время остановки по графику.", None, None, complete=True)
    assert not calls


def test_unsafe_teacher_message_is_notice_without_code():
    from services.courses.learning.mastery import _public_message

    message = {"id": "m", "role": "teacher", "text": "```html\n<script>bad()</script>\n```"}
    projected = _public_message(message, "ru")
    assert projected["text"] == "Техническое содержимое сообщения скрыто."
    assert message["text"].startswith("```")
