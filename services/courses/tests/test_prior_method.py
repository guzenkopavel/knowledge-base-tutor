from services.courses.engine.deeptutor.question_scope import stop_method_spans
from services.courses.learning import assistance
from services.courses.learning.presentation import safe_teacher_text


def test_leading_question_and_internal_label():
    text = ("Проверим, что вы знаете (probe). Что означает горизонтальный участок графика координаты, "
            "и как можно определить покой по графику?")
    public = safe_teacher_text(text)
    assert "(probe)" not in public
    assert len(stop_method_spans(public)) == 1
    assert not stop_method_spans("Определите интервалы покоя по графику координаты.")
    assert not stop_method_spans("На графике есть горизонтальный участок. Назовите цвет линии.")
    assert stop_method_spans("What does a horizontal segment mean for a stop?")


def test_previous_turn_requires_delivery_or_remains_uncertain(monkeypatch):
    calls = []
    monkeypatch.setattr(assistance, "possible", lambda *_: {"stop", "distance"})
    monkeypatch.setattr(assistance.work, "assist", lambda db, a, c, f: calls.append(("shown", c, f)))
    monkeypatch.setattr(assistance.work, "uncertain_assist", lambda db, a, c: calls.append(("uncertain", c)))
    attempt = {"mode": "assessment", "subject_type": "motion.v1", "criteria": {"stop": 1, "distance": 1}}
    text = "Что означает горизонтальный участок графика координаты, и как определить покой?"
    messages = [{"id": "old", "role": "teacher", "actionId": "old", "text": text},
                {"id": "learner", "role": "learner", "text": "Запрос"},
                {"id": "q", "role": "teacher", "actionId": "q", "text": "Назовите интервал покоя."}]
    assistance.prior_method(None, None, "e", attempt, messages, "q", {})
    assert calls.pop() == ("uncertain", {"stop"})
    assistance.prior_method(None, None, "e", attempt, messages, "q", {"old": [(None, None)]})
    assert calls.pop() == ("shown", {"stop"}, "old")
    assistance.prior_method(None, None, "e", attempt, messages, "q", {"old": [(0, 5)]})
    assert calls.pop() == ("uncertain", {"stop"})
    messages.insert(2, {"id": "neutral", "role": "teacher", "actionId": "neutral", "text": "Продолжим."})
    assistance.prior_method(None, None, "e", attempt, messages, "q", {})
    assert not calls
    # A prior lesson or feedback must not taint a later fresh assessment.
    messages = [{"id": "first", "role": "teacher", "actionId": "first", "text": "Учимся."},
                {"id": "reply", "role": "learner", "text": "Понял."}, *messages[:2], messages[-1]]
    assistance.prior_method(None, None, "e", attempt, messages, "q", {"old": [(None, None)]})
    assert not calls
