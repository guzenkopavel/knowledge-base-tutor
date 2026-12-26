"""Versioned capture, playback and recovery against an isolated Courses database."""
# Pytest resolves the imported lab fixtures by name in test arguments.
# ruff: noqa: F811
import os

import pytest

from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.http.auth import hashed, resolve
from services.courses.learning import mastery
from services.courses.learning import voice_mastery as voice
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_binding import (  # noqa: F401
    Provider,
    lab,
    lab_database,
    post,
)


def _lesson(lab, monkeypatch):
    client, edition, manifest = lab
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "synthetic-voice-secret-" + "x" * 40)
    result = post(client, "/enrollments", {"editionId": edition,
        "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"]})
    assert result.status_code == 200, result.text
    eid = result.json()["resourceId"]
    provider = Provider()
    assert mastery.tick(provider=provider)
    assert mastery.tick(provider=provider)
    path = f"/enrollments/{eid}/mastery"
    state = client.get("/v2/courses" + path).json()
    return client, eid, path, state


def test_mastery_speech_replay_uses_semantic_spans():
    text = "Скорость 1,67 м/с. Затем проверь 2.5 км/ч!\nЧто изменилось? 🧑‍🎓"
    chunks = list(voice._chunks("fragment", text, sentences=True))
    assert [chunk[3].strip() for chunk in chunks] == [
        "Скорость 1,67 м/с.", "Затем проверь 2.5 км/ч!", "Что изменилось?", "🧑‍🎓"]
    assert "".join(chunk[3] for chunk in chunks) == text
    assert all(text[start:end] == part for _, start, end, part in chunks)
    long = "слово " * 400
    chunks = list(voice._chunks("fragment", long, sentences=True))
    assert "".join(chunk[3] for chunk in chunks) == long
    assert all(len(chunk[3]) <= 1000 for chunk in chunks)


def test_voice_capture_is_draft_only_and_versioned(lab, monkeypatch):
    client, eid, path, state = _lesson(lab, monkeypatch)
    body = {"generation": state["generation"], "actionId": state["actionId"],
            "questionId": state["questionId"], "purpose": "answer", "consent": True}
    admission = post(client, path + "/voice-call", body, state["version"])
    assert admission.status_code == 200, admission.text
    grant = admission.json()
    headers = {"Authorization": "Bearer " + os.environ["COURSES_VOICE_SECRET"]}
    url = "/internal/course-v2/turn-events"
    opened = client.post(url, headers=headers, json={"type": "course.v2.open",
        "callId": grant["callId"], "ticket": grant["ticket"]})
    assert opened.status_code == 200, opened.text
    lease = opened.json()
    base = {"callId": grant["callId"], "generation": lease["generation"], "scopeRev": lease["scopeRev"],
            "deliveryId": lease["deliveryId"], "turnId": uid()}
    def send(kind, seq, rev, **extra):
        return client.post(url, headers=headers, json={**base, "type": "course.v2." + kind,
            "seq": seq, "inputRev": rev, **extra})
    assert send("start", 1, 0).json()["status"] == "accepted"
    assert send("partial", 2, 1, text="Десять").json()["status"] == "accepted"
    final = send("final", 3, 2, text="Десять метров", author="verified", end="uncertain")
    assert final.json()["status"] == "review"
    assert send("final", 3, 2, text="Десять метров", author="verified", end="uncertain").json()["status"] == "duplicate"
    draft = client.get("/v2/courses" + path + "/voice-draft").json()["draft"]
    assert draft["text"] == "Десять метров" and draft["uncertain"] and draft["purpose"] == "answer"
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        attempt = db.execute("SELECT count(*) FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s", (eid,)).fetchone()[0]
        assert attempt == 0
        submission = {**body, "text": draft["text"], "source": "voice_transcript", "transcriptId": draft["id"]}
        with pytest.raises(Failure):
            voice.confirm(db, actor, "mastery", eid, state["version"], submission)
        assert voice.confirm(db, actor, "mastery", eid, state["version"],
                             {**submission, "source": "edited_transcript"})["transcriptId"] == draft["id"]
    from services.courses.learning import mastery_guard

    monkeypatch.setattr(mastery_guard, "visible", lambda *_: False)
    with connect() as db:
        assert voice.read_draft(db, actor, "mastery", eid) == {"draft": None}
    assert send("start", 4, 0).status_code == 403


def test_course_voice_switch_does_not_enable_new_calls_during_rollback(monkeypatch):
    monkeypatch.setenv("COURSES_VOICE_SECRET", "isolated-voice-secret")
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "0")
    with pytest.raises(Failure) as disabled:
        voice._enabled()
    assert disabled.value.status == 503
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "1")
    with pytest.raises(Failure) as readonly:
        voice._enabled()
    assert readonly.value.status == 409
    monkeypatch.delenv("COURSES_LEARNING_READONLY")
    voice._enabled()


def test_voice_help_for_text_prompt_respects_training_consent(lab, monkeypatch):
    from psycopg.types.json import Jsonb

    client, eid, _, state = _lesson(lab, monkeypatch)
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        _, binding = mastery.binding(db, actor, eid, lock=True)
        snapshot = binding["snapshot"]
        snapshot["state"]["active_action"] = None
        snapshot["state"]["text_prompt"] = {"action_id": state["actionId"], "prompt": "Что видно?"}
        public = {**binding["public_state"], "questionId": None}
        db.execute("UPDATE learning_mastery_bindings SET snapshot=%s,public_state=%s WHERE id=%s",
                   (Jsonb(snapshot), Jsonb(public), binding["id"]))
        scope = {"generation": state["generation"], "actionId": state["actionId"],
                 "questionId": None, "purpose": "help", "consent": True}
        assert voice._scope(db, actor, "mastery", eid, state["version"], scope)["purpose"] == "help"
        with pytest.raises(Failure):
            voice._scope(db, actor, "mastery", eid, state["version"], {**scope, "actionId": "other"})
        db.execute("UPDATE learning_attempts SET mode='assessment' WHERE enrollment=%s AND NOT closed", (eid,))
        with pytest.raises(Failure):
            voice._scope(db, actor, "mastery", eid, state["version"], scope)


def test_invalid_native_map_seals_voice_and_existing_grant(lab, monkeypatch):
    from psycopg.types.json import Jsonb

    client, eid, _, state = _lesson(lab, monkeypatch)
    token = client.cookies.get("courses_session")
    with connect() as db:
        actor = resolve(db, token)
        _, binding = mastery.binding(db, actor, eid, lock=True)
        speech = voice.speeches(db, actor, "mastery", eid)[0]
        grant = voice.issue_mastery(db, actor, eid, state["version"], uid(), {
            "generation": state["generation"], "actionId": state["actionId"],
            "questionId": state["questionId"], "purpose": "answer", "consent": True}, hashed(token))
        snapshot = binding["snapshot"]
        snapshot["state"]["map"] = []
        db.execute("UPDATE learning_mastery_bindings SET snapshot=%s WHERE id=%s",
                   (Jsonb(snapshot), binding["id"]))
        assert voice.speeches(db, actor, "mastery", eid) == []
        assert voice.projection(db, actor, "mastery", eid, delivery_id=speech["deliveryId"])["status"] == "stale"
    with pytest.raises(Failure):
        voice.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})


def test_cursor_rejects_unissued_and_stops_before_phrase(lab, monkeypatch):
    client, eid, _path, _state = _lesson(lab, monkeypatch)
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        speeches = voice.speeches(db, actor, "mastery", eid)
        assert speeches
        assert voice.projection(db, actor, "mastery", eid, delivery_id="forged")["status"] == "stale"
        assert all(len(s["text"]) <= 1000 for s in speeches)


def test_revoked_scope_stops_voice_open_and_late_speech(lab, monkeypatch):
    from services.courses.learning import mastery_guard

    client, eid, _path, state = _lesson(lab, monkeypatch)
    with connect() as db:
        token = client.cookies.get("courses_session")
        actor = resolve(db, token)
        speech = voice.speeches(db, actor, "mastery", eid)[0]
        grant = voice.issue_mastery(db, actor, eid, state["version"], uid(), {
            "generation": state["generation"], "actionId": state["actionId"],
            "questionId": state["questionId"], "purpose": "answer", "consent": True}, hashed(token))
    monkeypatch.setattr(mastery_guard, "visible", lambda *_: False)
    with connect() as db:
        assert voice.speeches(db, actor, "mastery", eid) == []
    with pytest.raises(Failure):
        voice.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
    monkeypatch.setattr(mastery_guard, "visible", lambda *_: True)
    lease = voice.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
    monkeypatch.setattr(mastery_guard, "visible", lambda *_: False)
    with pytest.raises(Failure):
        voice.receive({"type": "course.v2.speak", "callId": grant["callId"],
            "generation": lease["generation"], "scopeRev": lease["scopeRev"], "seq": 1,
            "requestId": uid(), "playbackId": uid(), "deliveryId": speech["deliveryId"],
            "contentRev": speech["contentRev"]})


def test_intent_selection_revokes_open_voice(lab, monkeypatch):
    from psycopg.types.json import Jsonb
    client, _, _ = lab
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "synthetic-voice-secret-" + "x" * 40)
    ident, preview = uid(), uid()
    with connect() as db:
        token = client.cookies.get("courses_session")
        actor = resolve(db, token)
        db.execute("INSERT INTO learning_intents(id,app_id,tenant_id,subject_id,version) VALUES(%s,%s,%s,%s,1)",
                   (ident, *actor.owner))
        db.execute("""INSERT INTO learning_intent_versions(intent,version,input,fingerprint,status,messages)
            VALUES(%s,1,'{}','test','ready',%s)""",
            (ident, Jsonb([{"role": "teacher", "text": "Уточните цель.", "version": 1}])))
        grant = voice.issue_intent(db, actor, ident, 1, uid(), {"consent": True}, hashed(token))
        speech = voice.speeches(db, actor, "intent", ident)[0]
    lease = voice.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
    with connect() as db:
        db.execute("""INSERT INTO learning_previews(id,app_id,tenant_id,subject_id,digest,report,manifest)
            VALUES(%s,%s,%s,%s,'test','{}','{}')""", (preview, *actor.owner))
        db.execute("INSERT INTO learning_intent_previews(preview,intent,version) VALUES(%s,%s,1)", (preview, ident))
        db.execute("""INSERT INTO learning_intent_selections(id,intent,version,preview,digest,teacher,capabilities,status)
            VALUES(%s,%s,1,%s,'test','teacher','[]','queued')""", (uid(), ident, preview))
        assert voice.speeches(db, actor, "intent", ident) == []
        assert voice.read_draft(db, actor, "intent", ident) == {"draft": None}
        with pytest.raises(Failure):
            voice.issue_intent(db, actor, ident, 1, uid(), {"consent": True}, hashed(token))
    base = {"callId": grant["callId"], "generation": lease["generation"], "scopeRev": lease["scopeRev"]}
    with pytest.raises(Failure):
        voice.receive({**base, "type": "course.v2.start", "seq": 1, "inputRev": 0,
                       "deliveryId": lease["deliveryId"], "turnId": uid()})
    with pytest.raises(Failure):
        voice.receive({**base, "type": "course.v2.speak", "seq": 1, "requestId": uid(),
                       "playbackId": uid(), "deliveryId": speech["deliveryId"],
                       "contentRev": speech["contentRev"]})


def test_assistance_stops_before_phrase_and_lost_receipt_is_unknown(lab, monkeypatch):
    from psycopg.types.json import Jsonb

    from services.courses.learning import work
    client, eid, _path, state = _lesson(lab, monkeypatch)
    fragment = uid()
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        _e, binding = mastery.binding(db, actor, eid, lock=True)
        with pytest.raises(Failure):
            voice.issue_mastery(db, actor, eid, state["version"], uid(), {
                "generation": state["generation"], "actionId": state["actionId"],
                "purpose": "message", "consent": True}, hashed(client.cookies.get("courses_session")))
        public = binding["public_state"]
        public["transcript"] = [{"id": fragment, "role": "teacher", "actionId": state["actionId"],
                                  "text": "Разделите путь на время. Затем проверьте единицы."}]
        db.execute("UPDATE learning_mastery_bindings SET public_state=%s WHERE id=%s",
                   (Jsonb(public), binding["id"]))
        speech = next(s for s in voice.speeches(db, actor, "mastery", eid) if "Разделите" in s["text"])
        grant = voice.issue_mastery(db, actor, eid, state["version"], uid(), {
            "generation": state["generation"], "actionId": state["actionId"], "questionId": state["questionId"],
            "purpose": "answer", "consent": True}, hashed(client.cookies.get("courses_session")))
    lease = voice.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
    base = {"callId": grant["callId"], "generation": lease["generation"], "scopeRev": lease["scopeRev"],
            "requestId": uid(), "playbackId": uid(), "deliveryId": speech["deliveryId"],
            "contentRev": speech["contentRev"]}
    assert voice.receive({**base, "type": "course.v2.speak", "seq": 1})["status"] == "accepted"
    from services.courses.learning import mastery_guard

    checks = []
    with monkeypatch.context() as patch:
        patch.setattr(mastery_guard, "visible", lambda *_: checks.append(True) or True)
        patch.setattr(voice, "_speech_items", lambda *_a, **_k: pytest.fail("rebuilt speech for packet"))
        assert voice.receive({**base, "type": "course.v2.speak", "seq": 2})["status"] == "accepted"
        assert len(checks) == 1
        patch.setattr(mastery_guard, "visible", lambda *_: False)
        with pytest.raises(Failure):
            voice.receive({**base, "type": "course.v2.speak", "seq": 3})
    assert voice.receive({**base, "type": "course.v2.playback", "seq": 3, "segment": 0,
        "playedSamples": 1200, "totalSamples": 2400, "sampleRate": 24000,
        "spanStart": 0, "spanEnd": 0, "complete": False})["status"] == "accepted"
    assert voice.receive({**base, "type": "course.v2.interrupted", "seq": 4})["status"] == "accepted"
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        enrollment, _ = mastery.binding(db, actor, eid, lock=True)
        attempt = work.active(db, enrollment, enrollment["state"]["attempt"])
        voice.reconcile_assistance(db, actor, eid, attempt)
        assert not attempt["context"].get("uncertainAssistance")
    # A grant with no terminal receipt may have played. Preserve uncertainty.
    pending = {**base, "requestId": uid(), "playbackId": uid()}
    assert voice.receive({**pending, "type": "course.v2.speak", "seq": 1})["status"] == "accepted"
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        enrollment, _ = mastery.binding(db, actor, eid, lock=True)
        attempt = work.active(db, enrollment, enrollment["state"]["attempt"])
        voice.reconcile_assistance(db, actor, eid, attempt)
        assert set(attempt["context"]["uncertainAssistance"]) == set(attempt["criteria"])
        voice.issue_mastery(db, actor, eid, state["version"], uid(), {
            "generation": state["generation"], "actionId": state["actionId"], "questionId": state["questionId"],
            "purpose": "answer", "consent": True}, hashed(client.cookies.get("courses_session")))
        revoked = db.execute("""SELECT terminal,termination,span_end FROM learning_mastery_voice_outputs
            WHERE call_id=%s AND request_id=%s""", (grant["callId"], base["requestId"])).fetchone()
        assert revoked[0] and revoked[1] == "interrupted" and revoked[2] == 0
        assert db.execute("""SELECT count(*) FROM learning_mastery_voice_outputs
            WHERE call_id=%s AND termination='revoked' AND terminal""", (grant["callId"],)).fetchone()[0] == 1
    # A late cursor can record only the already-issued output. It cannot
    # restart speech or advance another request after the grant was closed.
    late = {**pending, "type": "course.v2.playback", "seq": 2, "segment": 0,
        "playedSamples": 2400, "totalSamples": 2400, "sampleRate": 24000,
        "spanStart": 0, "spanEnd": 2, "complete": False}
    assert voice.receive(late) == {"status": "accepted"}
    assert voice.receive(late) == {"status": "duplicate"}
    assert voice.receive({**late, "playbackId": uid()}) == {"status": "stale"}
    assert voice.receive({**pending, "type": "course.v2.interrupted", "seq": 3}) == {"status": "accepted"}
    with pytest.raises(Failure):
        voice.receive({**pending, "type": "course.v2.speak", "seq": 4})
    with connect() as db:
        assert db.execute("""SELECT span_end,terminal,termination FROM learning_mastery_voice_outputs
            WHERE call_id=%s AND request_id=%s""", (grant["callId"], pending["requestId"])).fetchone() == (2, True, "interrupted")


def test_played_hints_survive_same_card_version_change(lab, monkeypatch):
    from psycopg.types.json import Jsonb

    from services.courses.learning import work

    client, eid, _path, state = _lesson(lab, monkeypatch)
    token = client.cookies.get("courses_session")
    first_base = None
    for index, text in enumerate(("Разделите путь на время.", "Проверьте единицы измерения.")):
        version = state["version"] + index
        fragment = uid()
        with connect() as db:
            actor = resolve(db, token)
            _e, bound = mastery.binding(db, actor, eid, lock=True)
            public = bound["public_state"]
            public["transcript"] = [*public.get("transcript", []), {
                "id": fragment, "role": "teacher", "actionId": state["actionId"], "text": text}]
            db.execute("UPDATE learning_mastery_bindings SET public_state=%s,action_version=%s WHERE id=%s",
                       (Jsonb(public), version, bound["id"]))
            speech = next(s for s in voice.speeches(db, actor, "mastery", eid) if s["text"] == text)
            grant = voice.issue_mastery(db, actor, eid, version, uid(), {
                "generation": state["generation"], "actionId": state["actionId"],
                "questionId": state["questionId"], "purpose": "answer", "consent": True}, hashed(token))
        lease = voice.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
        base = {"callId": grant["callId"], "generation": lease["generation"], "scopeRev": lease["scopeRev"],
                "requestId": uid(), "playbackId": uid(), "deliveryId": speech["deliveryId"],
                "contentRev": speech["contentRev"]}
        if first_base:
            with pytest.raises(Failure):
                voice.receive({**first_base, "type": "course.v2.speak", "seq": 4})
        assert voice.receive({**base, "type": "course.v2.speak", "seq": 1})["status"] == "accepted"
        assert voice.receive({**base, "type": "course.v2.playback", "seq": 2, "segment": 0,
            "playedSamples": 2400, "totalSamples": 2400, "sampleRate": 24000,
            "spanStart": 0, "spanEnd": len(text), "complete": True})["status"] == "accepted"
        first_base = first_base or base
    with connect() as db:
        actor = resolve(db, token)
        seen = voice.receipts(db, actor, "mastery", eid)
        assert len([r for r in seen if r["heard"]]) == 2
        enrollment, _ = mastery.binding(db, actor, eid, lock=True)
        attempt = work.active(db, enrollment, enrollment["state"]["attempt"])
        voice.reconcile_assistance(db, actor, eid, attempt)
        assert set(attempt["context"]["uncertainAssistance"]) == set(attempt["criteria"])


def test_real_voice_and_courses(lab, monkeypatch):
    if os.getenv("COURSES_VOICE_LIVE") != "1":
        pytest.skip("Requires local Whisper sidecar and macOS speech")
    import json
    import socket
    import subprocess
    import threading
    import time

    import uvicorn

    from scripts.learning_lab.web import application

    client, eid, path, state = _lesson(lab, monkeypatch)
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        speech = voice.speeches(db, actor, "mastery", eid)[0]
    admission = post(client, path + "/voice-call", {"generation": state["generation"],
        "actionId": state["actionId"], "questionId": state["questionId"],
        "purpose": "answer", "consent": True}, state["version"])
    assert admission.status_code == 200, admission.text
    grant = admission.json()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(application(), log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(.02)
        assert server.started
        env = {**os.environ, "COURSE_SERVER": f"http://127.0.0.1:{port}",
               "COURSE_PROBE_GRANT": json.dumps(grant), "COURSE_PROBE_SPEECH": json.dumps(speech)}
        run = subprocess.run(["node_modules/.bin/tsx", "scripts/course-voice/mastery-live-probe.ts"],
                             env=env, text=True, capture_output=True, timeout=90, check=False)
        assert run.returncode == 0, run.stdout + run.stderr
        print(run.stdout)
        draft = client.get("/v2/courses" + path + "/voice-draft").json()["draft"]
        assert draft and "repeat" in draft["text"].lower()
        with connect() as db:
            assert db.execute("""SELECT count(*) FROM learning_mastery_voice_outputs
                WHERE call_id=%s AND terminal""", (grant["callId"],)).fetchone()[0] == 1
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
