"""A corrected explanation is private and leaves assessment evidence unchanged."""
# ruff: noqa: F811

import pytest
from psycopg.types.json import Jsonb

from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.http.auth import authorize, resolve
from services.courses.learning import explanation_review as explanations


def test_same_action_help_is_reportable_without_exposing_question():
    state = {
        "actionId": "action", "prompt": "Когда остановка?",
        "helpMessages": {"help": {"text": "Сравните соседние координаты.", "command": "issued"},
                         "forged": {"text": "Другой текст.", "command": "issued"}},
        "transcript": [
            {"id": "action", "role": "teacher", "actionId": "action", "text": "Когда остановка?"},
            {"id": "prompt-copy", "role": "teacher", "actionId": "action", "text": "Когда остановка?"},
            {"id": "help", "role": "teacher", "actionId": "action", "text": "Сравните соседние координаты."},
            {"id": "forged", "role": "teacher", "actionId": "action", "text": "Подмена."},
        ],
    }
    assert explanations._targets({"public_state": state}) == {"help": "Сравните соседние координаты."}


def test_native_feedback_with_embedded_prompt_is_reportable_without_prompt():
    prompt = "В каких единицах измеряется путь?"
    feedback = "Разберём предыдущий ответ. " + prompt + " Продолжим разбор."
    state = {"actionId": "action", "prompt": prompt,
             "messages": [{"id": "feedback", "text": feedback}],
             "messageTurns": {"feedback": "turn"}, "transcriptTurns": {"turn": "feedback"},
             "transcript": [
                 {"id": "feedback", "role": "teacher", "actionId": "action", "text": feedback},
                 {"id": "action", "role": "teacher", "actionId": "action", "text": prompt}]}
    native = {"text_prompt": {"action_id": "native", "prompt": prompt, "turn_text": feedback}}
    binding = {"public_state": state, "snapshot": {"state": native}}
    targets = explanations._targets(binding)
    assert targets == {"feedback": "Разберём предыдущий ответ.  Продолжим разбор."}
    assert prompt not in targets["feedback"]
    state["transcriptTurns"] = {"turn": "action"}
    assert explanations._targets(binding) == {}
from services.courses.learning import mastery, voice_mastery
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_binding import lab, lab_database  # noqa: F401
from services.courses.tests.test_voice_mastery import _lesson


def test_private_correction_withdraws_delivery_without_changing_decisions(lab, monkeypatch):
    client, eid, _path, view = _lesson(lab, monkeypatch)
    monkeypatch.setattr(explanations.mastery_guard, "history_visible", lambda *args: True)
    with connect() as db:
        owner = resolve(db, client.cookies.get("courses_session"))
        actors = lab_actors()
        teacher = authorize(db, *owner.scope, actors["teacher"]["subject_id"], 1)
        other = authorize(db, *owner.scope, actors["alternate"]["subject_id"], 1)
        peer = authorize(db, *owner.scope, actors["peer"]["subject_id"], 1)
        _, binding = mastery.binding(db, owner, eid)
        state = binding["public_state"] | {"transcript": [
            {"id": "old-explanation", "role": "teacher", "actionId": "old-action",
             "text": "Ошибочное объяснение."},
        ]}
        db.execute("UPDATE learning_mastery_bindings SET public_state=%s WHERE id=%s",
                   (Jsonb(state), binding["id"]))
        # Seed one immutable assessment record in this disposable test database.
        attempt, operation, submission, observation = (uid() for _ in range(4))
        db.execute("""INSERT INTO learning_attempts(id,enrollment,step,variant,variant_revision,
            family,mode,subject_type,evaluation_ref,criteria,context,closed)
            VALUES(%s,%s,'step','variant',1,'family','assessment','text','evaluation',%s,%s,true)""",
            (attempt, eid, Jsonb({"distance": 1}), Jsonb({})))
        db.execute("""INSERT INTO learning_work(attempt,revision,parts,attachments,input,confirmed,edits)
            VALUES(%s,1,%s,%s,'text',true,ARRAY[]::text[])""",
            (attempt, Jsonb({"distance": "10 м"}), Jsonb({})))
        db.execute("""INSERT INTO learning_operations(id,app_id,tenant_id,subject_id,key,fingerprint,receipt)
            VALUES(%s,%s,%s,%s,%s,'synthetic',%s)""",
            (operation, *owner.owner, operation, Jsonb({})))
        db.execute("""INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions)
            VALUES(%s,%s,1,%s,%s)""", (submission, attempt, operation, Jsonb({})))
        db.execute("""INSERT INTO learning_observations(id,submission,criterion,revision,observation)
            VALUES(%s,%s,'distance',1,%s)""", (observation, submission, Jsonb({"level": "complete"})))
        db.execute("""INSERT INTO decision_revisions(observation,revision,decision,status,reason)
            VALUES(%s,1,%s,'confirmed','synthetic')""", (observation, Jsonb({"level": "complete"})))
        db.execute("""INSERT INTO learning_credits(observation,revision,enrollment,criterion)
            VALUES(%s,1,%s,'distance')""", (observation, eid))

        def evidence():
            return (db.execute("SELECT * FROM decision_revisions WHERE observation=%s", (observation,)).fetchall(),
                    db.execute("SELECT * FROM learning_credits WHERE observation=%s", (observation,)).fetchall())

        before = evidence()
        assert len(before[0]) == len(before[1]) == 1
        assert explanations.read(db, owner, eid)["targets"][0]["id"] == "old-explanation"
        data = {"messageId": "old-explanation", "category": "fact", "reason": "Ошибка в примере"}
        result = explanations.report(db, owner, eid, view["version"], data)
        ident = result["resourceId"]
        assert explanations.reviews(db, teacher)["reports"][0]["id"] == ident
        assert not explanations.reviews(db, other)["reports"]
        with pytest.raises(Failure), db.transaction():
            explanations.read(db, peer, eid)
        correction = {"resolution": "correct", "correction": "Исправленное объяснение.",
                      "reason": "Исправлена единица измерения."}
        with pytest.raises(Failure), db.transaction():
            explanations.resolve(db, other, ident, 1, correction)
        explanations.resolve(db, teacher, ident, 1, correction)
        with pytest.raises(Failure), db.transaction():
            explanations.resolve(db, teacher, ident, 1, correction)
        own = explanations.read(db, owner, eid)
        assert own["reports"][0]["correction"] == correction["correction"]
        assert not own["targets"]
        assert "Ошибочное объяснение" not in str(mastery.public(db, owner, eid)["messages"])
        assert "Ошибочное объяснение" not in str(voice_mastery.speeches(db, owner, "mastery", eid))
        assert correction["correction"] not in str(explanations.reviews(db, teacher))
        assert evidence() == before
