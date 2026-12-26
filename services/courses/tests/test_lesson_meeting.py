"""Closing a meeting preserves work and reconciles a dispatched answer once."""
# ruff: noqa: F811
import os

import pytest
from fastapi.testclient import TestClient

from scripts.learning_lab.web import application
from services.courses.contracts import Failure
from services.courses.http.auth import resolve
from services.courses.learning import lesson_meeting as meeting
from services.courses.learning import mastery, meeting_review, voice_mastery
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_binding import (  # noqa: F401
    Provider,
    lab,
    lab_database,
    post,
)
from services.courses.tests.test_voice_mastery import _lesson


def test_pending_change_does_not_open_work_on_resume(monkeypatch):
    monkeypatch.setattr(meeting.work, "begin", lambda *a, **k: pytest.fail("opened before change"))
    enrollment = {"stage": "mastery", "state": {"changeBoundary": {"id": "pending"}}}
    binding = {"public_state": {"questionId": "held"}, "status": "waiting_input"}
    meeting.ensure_attempt(None, None, enrollment, binding)
    assert "attempt" not in enrollment["state"]


def test_close_offline_then_reconcile_once(lab, monkeypatch):
    client, eid, path, state = _lesson(lab, monkeypatch)
    answer = {"generation": state["generation"], "actionId": state["actionId"],
              "questionId": state["questionId"], "purpose": "answer", "text": "1,67 м/с",
              "answers": {}, "baseRevision": 0}
    admission = post(client, path + "/voice-call", {"generation": state["generation"],
        "actionId": state["actionId"], "questionId": state["questionId"],
        "purpose": "answer", "consent": True}, state["version"])
    assert admission.status_code == 200
    key = uid()
    assert post(client, path + "/turn", answer, state["version"], key).status_code == 200
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        _e, b = mastery.binding(db, actor, eid)
        meeting_view = meeting.view(db, actor, eid)
        modules = b["snapshot"]["state"]["map"]
        data = {"generation": meeting_view["generation"], "meetingId": meeting_view["id"]}
        close_key = uid()
        closed = meeting.close(db, actor, eid, meeting_view["revision"], close_key, data)
        assert meeting.close(db, actor, eid, meeting_view["revision"], close_key, data) == closed
        assert meeting.view(db, actor, eid)["status"] == "closed"
        with pytest.raises(Failure):
            voice_mastery.issue_mastery(db, actor, eid, state["version"], uid(),
                {"generation": state["generation"], "actionId": state["actionId"],
                 "questionId": state["questionId"], "purpose": "answer", "consent": True},
                "unused")
        assert db.execute("SELECT closed FROM learning_mastery_voice_grants WHERE call_id=%s",
                          (admission.json()["callId"],)).fetchone()[0]
    provider = Provider()
    provider.modules = modules
    provider.fail = True
    assert mastery.tick(provider=provider)
    assert client.get("/v2/courses/operations/" + key).json()["state"] == "unknown"
    review_path = f"/v2/courses/enrollments/{eid}/meetings/{data['meetingId']}/review"
    pending = client.get(review_path)
    assert pending.status_code == 200, pending.text
    assert pending.json()["status"] == "unknown" and pending.json()["pending"] == ["unknown"]
    assert pending.json()["submissions"] == []
    assert not meeting_review.tick()

    def recover(binding, *, command_id):
        provider.calls.append(("recover", binding, command_id))
        result = provider.result({"question_id": "next-question", "prompt": "Что изменилось?"})
        result["state"]["attempts"] = [{"question_id": "private-question"}]
        return result

    provider.recover = recover
    with connect() as db:
        db.execute("""UPDATE learning_mastery_commands SET expires=now()
            WHERE binding=(SELECT id FROM learning_mastery_bindings WHERE enrollment=%s)
            AND status='unknown'""", (eid,))
    assert mastery.tick(provider=provider)
    assert client.get("/v2/courses/operations/" + key).json()["state"] == "confirmed"
    queued = client.get(review_path).json()
    assert queued["status"] == "queued" and len(queued["submissions"]) == 1
    submission = queued["submissions"][0]["submissionId"]
    with connect() as db:
        meeting_review.enqueue(db, submission)
        meeting_review.enqueue(db, submission)
        assert db.execute("SELECT count(*) FROM learning_review_jobs WHERE submission=%s",
                          (submission,)).fetchone()[0] == 1
    assert meeting_review.tick()
    assert not meeting_review.tick()
    reviewed = client.get(review_path).json()
    assert reviewed["status"] == "complete"
    assert all(c["status"] == "training" for c in reviewed["submissions"][0]["criteria"])
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        paused = meeting.view(db, actor, eid)
        assert paused["status"] == "closed"
        _, binding = mastery.binding(db, actor, eid)
        held = binding["public_state"]["heldQuestionId"]
        assert held
        resume_key = uid()
        resumed = meeting.resume(db, actor, eid, paused["revision"], resume_key,
            {"generation": paused["generation"], "meetingId": paused["id"]})
        assert meeting.resume(db, actor, eid, paused["revision"], resume_key,
            {"generation": paused["generation"], "meetingId": paused["id"]}) == resumed
        current = meeting.view(db, actor, eid)
        assert current["status"] == "open" and current["id"] != paused["id"]
        with pytest.raises(Failure):
            meeting.close(db, actor, eid, current["revision"], uid(),
                {"generation": paused["generation"], "meetingId": paused["id"]})
        assert db.execute("""SELECT count(*) FROM learning_submissions s JOIN learning_attempts a
            ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone()[0] == 1
        assert db.execute("""SELECT count(*) FROM learning_work w JOIN learning_attempts a
            ON a.id=w.attempt WHERE a.enrollment=%s""", (eid,)).fetchone()[0] == 1
    assert [c[0] for c in provider.calls] == ["turn", "recover"]
    restored = client.get("/v2/courses" + path).json()
    assert restored["questionId"] == held
    assert post(client, path + "/turn", answer, state["version"], uid()).status_code == 409


def test_second_channel_closes_with_accepted_draft_and_unknown_work(lab, monkeypatch):
    client, eid, path, state = _lesson(lab, monkeypatch)
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        _, binding = mastery.binding(db, actor, eid)
        native_state = binding["snapshot"]["state"]
        first_question = native_state["pending_question"]["question_id"]
        modules = native_state["map"]

    provider = Provider()
    provider.modules = modules

    def completed(question, next_question):
        result = provider.result({"question_id": next_question, "prompt": "Каков путь?"})
        result["state"]["attempts"] = [{"question_id": question}]
        return result

    provider.turn = lambda *_a, **_kw: completed(first_question, "second-question")
    first = {"generation": state["generation"], "actionId": state["actionId"],
             "questionId": state["questionId"], "purpose": "answer", "text": "10 м",
             "answers": {}, "baseRevision": 0}
    assert post(client, path + "/turn", first, state["version"]).status_code == 200
    assert mastery.tick(provider=provider)
    provider.turn = Provider.turn.__get__(provider, Provider)
    current = client.get("/v2/courses" + path).json()
    assert current["questionId"] != state["questionId"]

    # A voice final is a draft until explicitly submitted.
    scope = {"generation": current["generation"], "actionId": current["actionId"],
             "questionId": current["questionId"], "purpose": "answer", "consent": True}
    grant = post(client, path + "/voice-call", scope, current["version"]).json()
    headers = {"Authorization": "Bearer " + os.environ["COURSES_VOICE_SECRET"]}
    endpoint = "/internal/course-v2/turn-events"
    lease = client.post(endpoint, headers=headers, json={"type": "course.v2.open",
        "callId": grant["callId"], "ticket": grant["ticket"]}).json()
    event = {"callId": grant["callId"], "generation": lease["generation"],
             "scopeRev": lease["scopeRev"], "deliveryId": lease["deliveryId"], "turnId": uid()}
    assert client.post(endpoint, headers=headers, json={**event, "type": "course.v2.start",
        "seq": 1, "inputRev": 0}).json()["status"] == "accepted"
    assert client.post(endpoint, headers=headers, json={**event, "type": "course.v2.final",
        "seq": 2, "inputRev": 1, "text": "Черновик голосом",
        "author": "verified", "end": "complete"}).json()["status"] == "review"
    draft = client.get("/v2/courses" + path + "/voice-draft").json()["draft"]
    assert draft["text"] == "Черновик голосом"

    second = {"generation": current["generation"], "actionId": current["actionId"],
              "questionId": current["questionId"], "purpose": "answer", "text": "12 м",
              "answers": {}, "baseRevision": 0}
    key = uid()
    assert post(client, path + "/turn", second, current["version"], key).status_code == 200
    provider.fail = True
    assert mastery.tick(provider=provider)
    assert client.get("/v2/courses/operations/" + key).json()["state"] == "unknown"

    # A separate browser session can close the meeting while the provider is down.
    other = TestClient(application(), base_url=os.environ["COURSES_ORIGIN"])
    other.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = other.post("/lab/login/learner")
    other.headers["x-csrf-token"] = login.json()["csrf"]
    meeting_path = path + "/meeting"
    opened = other.get("/v2/courses" + meeting_path).json()
    close_body = {"generation": opened["generation"], "meetingId": opened["id"]}
    close_key = uid()
    close = post(other, meeting_path + "/close", close_body, opened["revision"], close_key)
    assert close.status_code == 200, close.text
    assert post(other, meeting_path + "/close", close_body, opened["revision"], close_key).json() == close.json()
    # Previously stored receipts used the earlier fingerprint.
    with connect() as db:
        db.execute("UPDATE learning_operations SET fingerprint=%s WHERE key=%s",
            (meeting.legacy_fingerprint("lessonMeetingClose", eid, opened["revision"], close_body), close_key))
    assert post(other, meeting_path + "/close", close_body, opened["revision"], close_key).json() == close.json()
    assert post(other, meeting_path + "/close", {**close_body, "meetingId": uid()},
                opened["revision"], close_key).status_code == 409
    review_path = f"/v2/courses/enrollments/{eid}/meetings/{opened['id']}/review"
    pending = other.get(review_path).json()
    assert pending["pending"] == ["unknown"]
    assert len(pending["submissions"]) == 1
    assert meeting_review.tick() and not meeting_review.tick()

    def recover(*_args, **_kwargs):
        return completed("second-question", "third-question")

    provider.recover = recover
    with connect() as db:
        db.execute("""UPDATE learning_mastery_commands SET expires=now()
            WHERE binding=(SELECT id FROM learning_mastery_bindings WHERE enrollment=%s)
            AND status='unknown'""", (eid,))
    assert mastery.tick(provider=provider)
    assert other.get("/v2/courses/operations/" + key).json()["state"] == "confirmed"
    assert meeting_review.tick() and not meeting_review.tick()
    finished = other.get(review_path).json()
    assert len(finished["submissions"]) == 2 and not finished["pending"]
    with connect() as db:
        assert db.execute("""SELECT count(*) FROM learning_submissions s
            JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM learning_review_jobs WHERE meeting=%s",
                          (opened["id"],)).fetchone()[0] == 2
        assert db.execute("SELECT transcript FROM learning_mastery_voice_drafts WHERE id=%s",
                          (draft["id"],)).fetchone()[0] == "Черновик голосом"
        assert db.execute("""SELECT count(*) FROM learning_mastery_commands
            WHERE binding=%s AND payload->>'transcriptId'=%s""",
            (binding["id"], draft["id"])).fetchone()[0] == 0
