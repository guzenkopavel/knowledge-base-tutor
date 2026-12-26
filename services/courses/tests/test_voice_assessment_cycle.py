"""Assessment presentation, speech receipts and dictated work on isolated PG/Library.

The teacher's tool choices and microphone events are scripted. Courses, source
authorization, persistence and the voice ingress are real. Web playback is a
separate browser check.
"""
# ruff: noqa: F811
import pytest
from psycopg.types.json import Jsonb

from scripts.learning_lab import programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.http.auth import authorize, hashed
from services.courses.learning import (
    lesson_meeting,
    mastery,
    mastery_guard,
    session,
    work,
)
from services.courses.learning import lesson_presentations as presentations
from services.courses.learning import voice_mastery as voice
from services.courses.storage import connect, uid
from services.courses.tests.test_lesson_presentations import declare
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_linked_assessment_voice_draft_and_explicit_submit(library_lab, monkeypatch, tmp_path):
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "isolated-voice-" + "x" * 40)
    names = lab_actors()
    learner, teacher = names["learner"], names["teacher"]
    manifest = programs.mastery_programs()["physics-intro"]
    with connect() as db:
        actor = authorize(db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1)
        e = session.enrollment(db, actor, library_lab, teacher["subject_id"],
                               [*manifest["requiredCapabilities"], "mastery.v1"])
        _, binding = mastery.binding(db, actor, e["id"])
        create = mastery.claim(db)
    grants = mastery_guard._collect(actor, manifest)

    class Teacher:
        job = None
        state = None

        def create(self, _binding, topic):
            points = {o["id"]: o["id"] + "-point" for o in topic["objectives"]}
            self.state = {"map": [{"id": o["id"] + "-module", "client_ref": o["id"],
                "knowledge_points": [{"id": points[o["id"]], "client_ref": o["id"],
                    "prerequisite_ids": [points[k] for k in o.get("prerequisite_ids", [])],
                    "source_refs": o.get("source_refs", []),
                    "required_visual_tasks": o.get("required_visual_tasks", [])}]}
                for o in topic["objectives"]], "active_module_id": "journey-module", "attempts": []}
            return {"status": "ready", "state": self.state, "events": []}

        def turn(self, _binding, **kwargs):
            answer = kwargs.get("mastery_answer")
            if answer and answer.get("question_id") == "assessment-question":
                self.state["attempts"].append({"question_id": "assessment-question"})
                self.state["pending_question"] = None
            elif answer:
                choices = presentations.native(binding["id"], self.job["id"], self.job["lease"],
                                               "options", {"goal": "Проверить покой и путь"})
                option = next(o for o in choices["options"] if o["mode"] == "assessment")
                issued = presentations.native(binding["id"], self.job["id"], self.job["lease"], "present", {
                    "contextVersion": choices["contextVersion"], "requestKey": option["requestKey"],
                    "optionId": option["id"], "operation": option["operation"]})
                self.state["attempts"] = [{"question_id": "training-question"}]
                self.state["pending_question"] = {"question_id": "assessment-question",
                    "presentation_id": issued["id"], "prompt": "Укажи границы остановки."}
            else:
                self.state["pending_question"] = {"question_id": "training-question",
                                                 "prompt": "Что означает остановка?"}
            return {"status": "waiting_input", "state": self.state, "events": []}

    with connect() as db:
        db.execute("""INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
            VALUES(%s,'fixture',%s,1000,false,true)""",
            (binding["id"], Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants])))
    teacher_port = Teacher()
    assert mastery.run(create, provider=teacher_port)
    with connect() as db:
        start = mastery.claim(db)
    teacher_port.job = start
    assert mastery.run(start, provider=teacher_port)
    with connect() as db:
        _, b = mastery.binding(db, actor, e["id"])
        public = b["public_state"]
        mastery.turn(db, actor, e["id"], b["action_version"], "answer-training", {
            "generation": b["generation"], "purpose": "answer", "text": "Координата постоянна",
            "answers": {}, "actionId": public["actionId"], "questionId": public["questionId"],
            "baseRevision": 0, "toolCapabilities": sorted(presentations.CAPABILITIES)})
        assessment = mastery.claim(db)
        declare(db, assessment["id"])
    teacher_port.job = assessment
    assert mastery.run(assessment, provider=teacher_port)
    with connect() as db:
        _, b = mastery.binding(db, actor, e["id"])
        p = b["public_state"]
        views = presentations.view(db, actor, e["id"])
        assert len(views) == 1
        view = views[0]
        base = {"generation": b["generation"], "actionId": p["actionId"],
            "presentationId": view["id"], "presentationVersion": view["version"],
            "toolCapabilities": sorted(presentations.CAPABILITIES)}
        presentations.control(db, actor, e["id"], b["action_version"],
                              {**base, "revision": 1, "control": {"type": "take_control"}}, "take")
        presentations.observe(db, actor, e["id"], b["action_version"], {**base, "revision": 2,
            "sequence": 0, "receipt": {"kind": "shown", "parts": view["requiredParts"],
                                        "address": view["address"]}})
        # Provide an actual teacher sentence to the public speech projection.
        p["transcript"] = [{"id": uid(), "role": "teacher", "actionId": p["actionId"],
                            "text": "Укажи границы остановки. Объясни свой выбор."}]
        db.execute("UPDATE learning_mastery_bindings SET public_state=%s WHERE id=%s", (Jsonb(p), b["id"]))
        token = hashed(uid())
        db.execute("INSERT INTO sessions VALUES(%s,%s,%s,%s,%s,now()+interval '30 minutes')",
                   (token, *actor.owner, actor.revision))
        speech = next(s for s in voice.speeches(db, actor, "mastery", e["id"]) if "границы" in s["text"])
        scope = {"generation": b["generation"], "actionId": p["actionId"], "questionId": p["questionId"],
                 "purpose": "answer", "consent": True}
        grant = voice.issue_mastery(db, actor, e["id"], b["action_version"], uid(), scope, token)
    lease = voice.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
    event = {"callId": grant["callId"], "generation": lease["generation"], "scopeRev": lease["scopeRev"],
             "requestId": uid(), "playbackId": uid(), "deliveryId": speech["deliveryId"],
             "contentRev": speech["contentRev"]}
    assert voice.receive({**event, "type": "course.v2.speak", "seq": 1})["status"] == "accepted"
    assert voice.receive({**event, "type": "course.v2.playback", "seq": 2, "segment": 0,
        "playedSamples": 2400, "totalSamples": 2400, "sampleRate": 24000, "spanStart": 0,
        "spanEnd": len(speech["text"]), "complete": False})["status"] == "accepted"
    assert voice.receive({**event, "type": "course.v2.interrupted", "seq": 3})["status"] == "accepted"
    turn = {"callId": grant["callId"], "generation": lease["generation"], "scopeRev": lease["scopeRev"],
            "deliveryId": lease["deliveryId"], "turnId": uid()}
    assert voice.receive({**turn, "type": "course.v2.start", "seq": 1, "inputRev": 0})["status"] == "accepted"
    spoken = "Остановка началась в одну секунду и закончилась в 2 секунды."
    result = voice.receive({**turn, "type": "course.v2.final", "seq": 2, "inputRev": 1,
                            "text": spoken, "author": "verified", "end": "complete"})
    assert result["status"] == "review"
    with connect() as db:
        draft = voice.read_draft(db, actor, "mastery", e["id"])["draft"]
        assert draft and draft["text"] == spoken
        assert draft["suggestedText"] == "1–2 с" and draft["suggestedPartId"] == "stop"
        replacement = voice.issue_mastery(db, actor, e["id"], b["action_version"], uid(), scope, token)
        assert replacement["callId"] != grant["callId"]
        assert voice.read_draft(db, actor, "mastery", e["id"])["draft"]["id"] == draft["id"]
        assert db.execute("""SELECT count(*) FROM learning_submissions s JOIN learning_attempts a
                            ON a.id=s.attempt WHERE a.enrollment=%s""", (e["id"],)).fetchone()[0] == 1
        data = {**scope, "text": draft["suggestedText"], "source": "edited_transcript", "transcriptId": draft["id"]}
        mastery.turn(db, actor, e["id"], b["action_version"], "submit-voice", {**data,
            "baseRevision": 0, "answers": {}, "criterionParts": {"stop": "answer"},
            "toolCapabilities": sorted(presentations.CAPABILITIES)})
        assert db.execute("SELECT count(*) FROM learning_mastery_voice_confirmations WHERE draft_id=%s",
                          (draft["id"],)).fetchone()[0] == 1
        job = mastery.claim(db)
    with pytest.raises(Failure):
        voice.receive({**event, "type": "course.v2.speak", "seq": 4})
    assert mastery.run(job, provider=teacher_port)
    with connect() as db:
        assert db.execute("""SELECT count(*) FROM learning_submissions s JOIN learning_attempts a
                            ON a.id=s.attempt WHERE a.enrollment=%s""", (e["id"],)).fetchone()[0] == 2
        submission, conditions, payload = db.execute("""SELECT s.id,s.conditions,c.payload
            FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt
            JOIN learning_mastery_commands c ON c.id=s.operation
            WHERE a.enrollment=%s AND a.mode='assessment'""", (e["id"],)).fetchone()
        assert conditions["mode"] == "assessment" and conditions["binding"] == binding["id"]
        assert payload["source"] == "edited_transcript" and payload["transcriptId"] == draft["id"]
        assert db.execute("SELECT transcript FROM learning_mastery_voice_drafts WHERE id=%s",
                          (draft["id"],)).fetchone()[0] == spoken
        assert db.execute("SELECT count(*) FROM learning_observations WHERE submission=%s",
                          (submission,)).fetchone()[0] == 0
        current = work.owner(db, actor, e["id"])
        lesson_meeting.close(db, actor, e["id"], current["version"], uid(),
            {"generation": current["generation"], "meetingId": current["state"]["meeting"]})
        assert db.execute("SELECT count(*) FROM learning_review_jobs WHERE submission=%s",
                          (submission,)).fetchone()[0] == 1
