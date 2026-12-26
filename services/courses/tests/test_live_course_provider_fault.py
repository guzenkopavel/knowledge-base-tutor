"""Opt-in HTTP/PG Courses worker test with one dropped real model response."""
import json
import os
import time
from copy import deepcopy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from scripts.learning_lab import library, pilot_f1, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.provider_fault import provider_fault
from scripts.learning_lab.web import application
from services.courses import local_model
from services.courses.engine.deeptutor import mastery as native
from services.courses.http.auth import authorize
from services.courses.learning import (
    lesson_presentations,
    mastery,
    publication,
    tool_sources,
)
from services.courses.learning.library import Library
from services.courses.learning.methods import Support
from services.courses.storage import connect, digest, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401
from services.courses.tests.test_mastery_binding import post


def _model_barrier():
    location = os.getenv("COURSES_LIVE_FAULT_BARRIER")
    if not location:
        return
    base = Path(location)
    base.with_suffix(".ready").touch(exist_ok=False)
    deadline = time.monotonic() + 900
    while not base.with_suffix(".go").exists():
        assert time.monotonic() < deadline, "Model slot was not released"
        time.sleep(1)


def _transport_edition():
    """Two independent sources for one default goal, only in the disposable lab."""
    manifest = deepcopy(pilot_f1.edition())
    manifest.update(course="physics-transport-fault", edition="physics-transport-fault-1",
                    title="Проверка восстановления ответа")
    for step in manifest["steps"].values():
        step["module"] = manifest["course"]
    manifest["steps"]["probe"]["variant"] = programs.Ref("test-fault-f1-assess").wire()
    prompt = manifest["placements"]["probe-prompt"]
    prompt.update(goal="observe", knowledge=programs.ref("K1"),
                  resource=programs.ref("test-fault-f1-assess"))
    return manifest


def _publish_transport_edition(monkeypatch):

    alias = "test-fault-f1-assess"
    # Extend the reviewed fixture catalog with one new identity. Existing plans,
    # source contents and access decisions remain unchanged.
    monkeypatch.setitem(tool_sources.ASSESSMENT_REVIEWED, alias,
                        tool_sources.REVIEWED[("learning-demo", "F1-ruler", 1)])
    monkeypatch.setitem(tool_sources.ASSESSMENT_PLANS, alias,
                        ("observe", "physics.ruler@1", {"stop", "distance"}))
    monkeypatch.setitem(tool_sources.ASSESSMENT_FAMILIES, alias, "F1")
    pilot_f1.install(os.environ)
    manifest = _transport_edition()
    from services.courses.learning.lesson_assessment import review_step

    _, step = review_step(manifest, "probe-prompt")
    placement = manifest["placements"]["probe-prompt"]
    assert step and set(step["criteria"]) <= tool_sources.ASSESSMENT_PLANS[alias][2]
    assert placement["goal"] == tool_sources.ASSESSMENT_PLANS[alias][0]
    assert placement["purpose"] == "assess" and placement["mandatory"] and not placement["assists"]
    reason = "Проверено для изолированной проверки восстановления"
    with library.client(os.environ, "editor") as editor:
        original = next(d for d in programs.materials() if d["objectId"] == "F1-ruler")
        import hashlib

        assert hashlib.sha256(original["asset"]["text"].encode()).hexdigest() == (
            tool_sources.ASSESSMENT_REVIEWED[alias][0]
        )
        doc = {**original, "objectId": alias, "title": "Проба F1 для проверки восстановления",
               "rights": ["discover", "store", "display", "review", "assess", "evaluate"]}
        editor.call("importRevision", doc, key=digest(["importRevision", doc]))
        p = manifest["placements"]["probe-prompt"]
        def review(data):
            return editor.call("review", data, key=digest(["review", data]))
        for pointer in (p["resource"], p["knowledge"]):
            review({"action": "approve", "ref": pointer, "purpose": "assess", "reason": reason})
        link = {"from": p["resource"], "to": p["knowledge"], "scope": "В пределах проверки",
                "role": p["role"], "basis": reason, "provenance": p["resource"],
                "observedAction": doc["observedAction"]}
        proposal = review({"action": "propose", "link": link, "purpose": "assess", "reason": reason})
        review({"action": "approve", "ref": p["resource"], "linkId": proposal["linkId"],
                "purpose": "assess", "reason": reason})

    def supports(m):
        result = pilot_f1.supports(m)
        result["probe-prompt"] = Support(frozenset({"practice", "assess"}), views=frozenset({"ruler"}))
        return result

    with library.client(os.environ, "courses", "learner") as reader:
        preview = publication.prepare(manifest, Library(reader, supports),
            families=programs.families() | {pilot_f1.TEACH: "start-motion", alias: "F1"},
            capabilities=manifest["requiredCapabilities"])
    assert preview.ready, preview.gaps
    who = lab_actors()["author"]
    with connect() as db:
        actor = authorize(db, who["app_id"], who["tenant_id"], who["subject_id"], 1)
        return publication.publish(db, actor, preview, expected=0, fingerprint=preview.fingerprint,
                                   mastery_executor=True)


@pytest.mark.skipif(os.getenv("COURSES_LIVE_COURSE_FAULT") != "1",
                    reason="Requires a coordinated local model slot")
def test_course_worker_reconciles_lost_real_response(library_lab, monkeypatch):  # noqa: F811
    monkeypatch.setenv("COURSES_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    login.raise_for_status()
    client.headers["x-csrf-token"] = login.json()["csrf"]
    manifest = programs.mastery_programs()["physics-intro"]
    try:
        with provider_fault() as (url, fault):
            monkeypatch.setattr(local_model, "URL", url)
            enrolled = post(client, "/enrollments", {
                "editionId": library_lab, "teacherId": lab_actors()["teacher"]["subject_id"],
                "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
            })
            enrolled.raise_for_status()
            eid = enrolled.json()["resourceId"]
            path = "/v2/courses/enrollments/" + eid + "/mastery"
            assert mastery.tick()  # Native create, no inference.
            before = fault["forwarded"]
            fault["armed"] = True
            assert mastery.tick()  # Start turn, response cut after upstream success.
            assert fault["cut"] == 1 and fault["forwarded"] == before + 1
            view = client.get(path).json()
            assert view["status"] in {"unknown", "requires_review", "rejected"}, view["status"]
            with connect() as db:
                assert db.execute("""SELECT count(*) FROM learning_submissions s
                    JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone() == (0,)
                statuses = db.execute("""SELECT c.status FROM learning_mastery_commands c
                    JOIN learning_mastery_bindings b ON b.id=c.binding
                    WHERE b.enrollment=%s AND c.kind='turn'""", (eid,)).fetchall()
            assert len(statuses) == 1
            if statuses[0][0] == "unknown":
                # Wait for the ordinary read-only reconciliation lease.
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and not mastery.tick():
                    time.sleep(1)
            assert fault["forwarded"] == before + 1
            assert fault["blocked"] == 0
            with connect() as db:
                assert db.execute("""SELECT count(*) FROM learning_mastery_commands c
                    JOIN learning_mastery_bindings b ON b.id=c.binding
                    WHERE b.enrollment=%s AND c.kind='turn'""", (eid,)).fetchone() == (1,)
    finally:
        for key in list(native._LIVE):
            native._close(key)


@pytest.mark.skipif(os.getenv("COURSES_LIVE_COURSE_FAULT") != "1",
                    reason="Requires a coordinated local model slot")
def test_course_voice_answer_lost_response_is_not_resubmitted(library_lab, monkeypatch):  # noqa: F811
    monkeypatch.setenv("COURSES_LLM_PROVIDER", "ollama")
    learner = lab_actors()["learner"]
    monkeypatch.setenv("COURSES_PILOT_F1_OWNER", json.dumps(
        [learner["app_id"], learner["tenant_id"], learner["subject_id"]]))
    monkeypatch.delenv("COURSES_PILOT_F1_OWNERS", raising=False)
    pilot_f1.install(os.environ)
    edition = pilot_f1.publish(os.environ)
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "synthetic-voice-" + "x" * 40)
    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    login.raise_for_status()
    client.headers["x-csrf-token"] = login.json()["csrf"]
    manifest = pilot_f1.edition()
    try:
        with provider_fault() as (url, fault):
            monkeypatch.setattr(local_model, "URL", url)
            enrolled = post(client, "/enrollments", {
                "editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
                "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
            })
            enrolled.raise_for_status()
            eid = enrolled.json()["resourceId"]
            path = "/enrollments/" + eid + "/mastery"
            view = lambda: client.get("/v2/courses" + path).json()
            assert mastery.tick()  # Provision the native path before reserving the model.
            _model_barrier()
            assert mastery.tick()
            state = view()
            if not state["questionId"] and state["canStartDiagnostic"]:
                diagnostic = post(client, path + "/turn", {
                    "generation": state["generation"], "actionId": state["actionId"],
                    "purpose": "diagnostic", "text": "",
                    "toolCapabilities": sorted(lesson_presentations.CAPABILITIES),
                }, state["version"])
                diagnostic.raise_for_status()
                assert mastery.tick()
                state = view()
            for presentation in state.get("presentations", []):
                if presentation.get("status") != "shown":
                    receipt = post(client, path + "/presentations/observe", {
                        "generation": state["generation"], "actionId": state["actionId"],
                        "presentationId": presentation["id"],
                        "presentationVersion": presentation["version"],
                        "toolCapabilities": sorted(lesson_presentations.CAPABILITIES),
                        "revision": presentation["revision"], "sequence": presentation["nextSequence"],
                        "receipt": {"kind": "shown", "parts": presentation["requiredParts"],
                                    "address": presentation["address"]},
                    }, state["version"])
                    receipt.raise_for_status()
            state = view()
            assert state["questionId"], ("The tutor did not issue a question", state["status"],
                                         state.get("lastAction"), len(state.get("presentations", [])))
            assert not state.get("questionDeferred"), "Required presentation was not shown"
            base = {"generation": state["generation"], "actionId": state["actionId"],
                    "questionId": state["questionId"], "purpose": "answer"}
            admitted = post(client, path + "/voice-call", {**base, "consent": True}, state["version"])
            admitted.raise_for_status()
            grant = admitted.json()
            headers = {"Authorization": "Bearer " + os.environ["COURSES_VOICE_SECRET"]}
            voice_url = "/internal/course-v2/turn-events"
            opened = client.post(voice_url, headers=headers, json={
                "type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
            opened.raise_for_status()
            lease = opened.json()
            event = {"callId": grant["callId"], "generation": lease["generation"],
                     "scopeRev": lease["scopeRev"], "deliveryId": lease["deliveryId"], "turnId": uid()}
            def voice(kind, seq, rev, **extra):
                response = client.post(voice_url, headers=headers, json={
                    **event, "type": "course.v2." + kind, "seq": seq, "inputRev": rev, **extra})
                response.raise_for_status()
                return response.json()
            assert voice("start", 1, 0)["status"] == "accepted"
            assert voice("final", 2, 1, text="Положение не меняется.", author="verified",
                         end="complete")["status"] in {"accepted", "review"}
            draft = client.get("/v2/courses" + path + "/voice-draft").json()["draft"]
            assert draft and draft["text"] == "Положение не меняется."
            before = fault["forwarded"]
            fault["armed"] = True
            key = uid()
            answer = post(client, path + "/turn", {**base, "text": draft["text"],
                "source": "edited_transcript", "transcriptId": draft["id"], "baseRevision": 0},
                state["version"], key)
            answer.raise_for_status()
            assert mastery.tick()
            assert fault["cut"] == 1 and fault["forwarded"] == before + 1
            # A duplicate HTTP request and worker reconciliation cannot resend
            # the learner's answer to the model.
            assert post(client, path + "/turn", {**base, "text": draft["text"],
                "source": "edited_transcript", "transcriptId": draft["id"], "baseRevision": 0},
                state["version"], key).json()["operationId"] == answer.json()["operationId"]
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and not mastery.tick():
                time.sleep(1)
            assert fault["forwarded"] == before + 1 and fault["blocked"] == 0
            with connect() as db:
                assert db.execute("""SELECT count(*) FROM learning_mastery_commands c
                    JOIN learning_mastery_bindings b ON b.id=c.binding
                    WHERE b.enrollment=%s AND c.id=%s""",
                    (eid, answer.json()["operationId"])).fetchone() == (1,)
    finally:
        for key in list(native._LIVE):
            native._close(key)


@pytest.mark.skipif(os.getenv("COURSES_LIVE_COURSE_FAULT") != "1",
                    reason="Requires a coordinated local model slot")
def test_course_fault_after_accepted_work_and_voice_draft(library_lab, monkeypatch):  # noqa: F811
    """Lose the adapter reply after native completion, then reconcile without resending."""
    from scripts.learning_lab import bootstrap as lab_bootstrap
    from scripts.learning_lab import database as lab_database
    from services.courses.learning import meeting_review

    def stage(name):
        print("AC125 stage:", name, flush=True)

    def no_second_database(*_args, **_kwargs):
        raise AssertionError("The scenario must use the library_lab database")

    # The fixture has already provisioned the sole database. Publishing the
    # pilot edition and creating HTTP clients must not start another lab.
    monkeypatch.setattr(lab_database, "start", no_second_database)
    monkeypatch.setattr(lab_bootstrap, "start", no_second_database)

    monkeypatch.setenv("COURSES_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("COURSES_DEEPTUTOR_ENABLED", "1")
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "0")
    monkeypatch.setenv("COURSES_LEARNING_ENROLL", "1")
    monkeypatch.setenv("COURSES_LESSON_TOOLS", "1")
    # The gateway emits bounded reason codes and field indices to stdout.
    # It never emits prompts, answers, provider keys or source text.
    monkeypatch.setenv("COURSES_MASTERY_DIAGNOSTICS", "1")
    learner = lab_actors()["learner"]
    monkeypatch.setenv("COURSES_PILOT_F1_OWNER", json.dumps(
        [learner["app_id"], learner["tenant_id"], learner["subject_id"]]))
    monkeypatch.delenv("COURSES_PILOT_F1_OWNERS", raising=False)
    edition = _publish_transport_edition(monkeypatch)
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "synthetic-voice-" + "x" * 40)
    app = application()
    app.state.learning = programs

    def browser():
        client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
        client.headers["origin"] = os.environ["COURSES_ORIGIN"]
        login = client.post("/lab/login/learner")
        login.raise_for_status()
        client.headers["x-csrf-token"] = login.json()["csrf"]
        return client

    client = browser()
    manifest = _transport_edition()
    original_adapter = mastery.adapter
    fault = {"armed": False, "cut": 0, "answer_calls": 0}

    class LostAcknowledgement:
        def __init__(self, provider):
            self.provider = provider

        def __getattr__(self, name):
            return getattr(self.provider, name)

        def turn(self, *args, **kwargs):
            result = self.provider.turn(*args, **kwargs)
            if kwargs.get("mastery_answer") is not None:
                fault["answer_calls"] += 1
                if fault["armed"] and result.get("status") in {"ready", "waiting_input"}:
                    state = result.get("state") or {}
                    qid = kwargs["mastery_answer"]["question_id"]
                    if any(a.get("question_id") == qid and a.get("voided") is not True
                           for a in state.get("attempts", [])):
                        fault["cut"] += 1
                        raise ConnectionError("injected loss of completed native acknowledgement")
            return result

    def adapter_with_lost_ack(*args, **kwargs):
        return LostAcknowledgement(original_adapter(*args, **kwargs))

    monkeypatch.setattr(mastery, "adapter", adapter_with_lost_ack)
    try:
        enrolled = post(client, "/enrollments", {
            "editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        })
        enrolled.raise_for_status()
        eid = enrolled.json()["resourceId"]
        path = "/enrollments/" + eid + "/mastery"

        def view():
            response = client.get("/v2/courses" + path)
            response.raise_for_status()
            return response.json()

        def diagnostic(state):
            # Record only structure and outcome codes, never prompts, answers,
            # provider keys, or source text.
            with connect() as db:
                snapshot = db.execute("""SELECT snapshot->'state' FROM learning_mastery_bindings
                    WHERE enrollment=%s ORDER BY generation DESC LIMIT 1""", (eid,)).fetchone()[0] or {}
                commands = db.execute("""SELECT c.kind,c.payload->>'purpose',c.status
                    FROM learning_mastery_commands c JOIN learning_mastery_bindings b ON b.id=c.binding
                    WHERE b.enrollment=%s ORDER BY c.created,c.id""", (eid,)).fetchall()
            return {
                "status": state.get("status"), "lastAction": state.get("lastAction"),
                "canStartDiagnostic": state.get("canStartDiagnostic"),
                "diagnosticNotice": bool(state.get("diagnosticNotice")),
                "question": bool(state.get("questionId")),
                "deferred": bool(state.get("questionDeferred")),
                "presentations": [p.get("status") for p in state.get("presentations", [])],
                "nativeMap": len(snapshot.get("map") or []),
                "nativeActiveModule": bool(snapshot.get("active_module_id")),
                "nativeAction": bool(snapshot.get("active_action")),
                "nativeQuestion": bool(snapshot.get("pending_question")),
                "nativeTextPrompt": bool(snapshot.get("text_prompt")), "commands": commands,
            }

        def show(state):
            for presentation in state.get("presentations", []):
                if presentation.get("status") == "shown":
                    continue
                receipt = post(client, path + "/presentations/observe", {
                    "generation": state["generation"], "actionId": state["actionId"],
                    "presentationId": presentation["id"],
                    "presentationVersion": presentation["version"],
                    "toolCapabilities": sorted(lesson_presentations.CAPABILITIES),
                    "revision": presentation["revision"], "sequence": presentation["nextSequence"],
                    "receipt": {"kind": "shown", "parts": presentation["requiredParts"],
                                "address": presentation["address"]},
                }, state["version"])
                receipt.raise_for_status()
            return view()

        assert mastery.tick()  # Create native path.
        stage("native_path_created")
        _model_barrier()
        assert mastery.tick()  # Automatic welcome, which intentionally issues no task.
        stage("welcome_completed")
        welcome = view()
        assert not welcome["questionId"], ("Unexpected opening question", diagnostic(welcome))
        meeting_path = path + "/meeting"
        initial_meeting = client.get("/v2/courses" + meeting_path).json()["id"]
        def selected(state):
            ids = [p["public"]["source"]["id"].rsplit(":", 1)[-1] for p in state["presentations"]
                   if p["status"] == "shown"]
            assert len(ids) == 1 and ids[0] in {"start-ruler", "test-fault-f1-assess"}, ids
            return ids[0]

        answers = {"start-ruler": {"stop": "1–2 с", "distance": "3 м"},
                   "test-fault-f1-assess": {"stop": "2–4 с", "distance": "10 м"}}

        # The model chooses either authorized source. Both share the default
        # goal; the other remains fresh without a review or meeting boundary.
        def available_question(preference):
            state = view()
            if not state["questionId"] and state["canStartDiagnostic"]:
                request = post(client, path + "/turn", {
                    "generation": state["generation"], "actionId": state["actionId"],
                    "purpose": "diagnostic", "text": preference,
                    "toolCapabilities": sorted(lesson_presentations.CAPABILITIES),
                }, state["version"])
                request.raise_for_status()
                assert mastery.tick()
                state = view()
            state = show(state)
            if not state["questionId"] or state.get("questionDeferred"):
                pytest.fail("No delivered question: " + json.dumps(diagnostic(state), sort_keys=True))
            assert {c["id"] for c in state["assessmentCriteria"]} == {"stop", "distance"}
            return state

        first = available_question("Сначала самостоятельная проверка наблюдения покоя.")
        first_source = selected(first)
        stage("first_question_shown")
        first_answer = {"generation": first["generation"], "actionId": first["actionId"],
                        "questionId": first["questionId"], "purpose": "answer",
                        "text": "", "criterionAnswers": answers[first_source],
                        "baseRevision": 0,
                        "toolCapabilities": sorted(lesson_presentations.CAPABILITIES)}
        first_response = post(client, path + "/turn", first_answer, first["version"])
        first_response.raise_for_status()
        assert mastery.tick()
        assert client.get("/v2/courses/operations/" + first_response.json()["key"]).json()["state"] == "confirmed"
        stage("first_answer_confirmed")
        with connect() as db:
            count = db.execute("""SELECT count(*) FROM learning_submissions s
                JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone()[0]
            assert count == 1
        assert client.get("/v2/courses" + meeting_path).json()["id"] == initial_meeting

        second = available_question("Теперь самостоятельная проверка другого примера покоя и пути.")
        second_source = selected(second)
        assert second_source != first_source, "A previously delivered source must not be reused"
        stage("second_question_shown")
        assert second["questionId"] != first["questionId"]
        assert {c["id"] for c in second["assessmentCriteria"]} == {"stop", "distance"}
        scope = {"generation": second["generation"], "actionId": second["actionId"],
                 "questionId": second["questionId"], "purpose": "answer", "consent": True}
        admitted = post(client, path + "/voice-call", scope, second["version"])
        admitted.raise_for_status()
        grant = admitted.json()
        headers = {"Authorization": "Bearer " + os.environ["COURSES_VOICE_SECRET"]}
        endpoint = "/internal/course-v2/turn-events"
        opened = client.post(endpoint, headers=headers, json={
            "type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
        opened.raise_for_status()
        lease = opened.json()
        event = {"callId": grant["callId"], "generation": lease["generation"],
                 "scopeRev": lease["scopeRev"], "deliveryId": lease["deliveryId"], "turnId": uid()}
        start = client.post(endpoint, headers=headers, json={
            **event, "type": "course.v2.start", "seq": 1, "inputRev": 0})
        assert start.json()["status"] == "accepted"
        final = client.post(endpoint, headers=headers, json={
            **event, "type": "course.v2.final", "seq": 2, "inputRev": 1,
            "text": "Путь 8 метров.", "author": "verified", "end": "uncertain"})
        assert final.json()["status"] in {"accepted", "review"}
        draft = client.get("/v2/courses" + path + "/voice-draft").json()["draft"]
        assert draft and draft["text"] == "Путь 8 метров." and draft["uncertain"]
        stage("independent_voice_draft_saved")

        assert fault["answer_calls"] == 1
        fault["armed"] = True
        # The voice draft is deliberately left unsubmitted. This separate typed
        # answer has no transcript provenance and uses neither its text nor ID.
        body = {**scope, "text": "", "baseRevision": 0,
                "criterionAnswers": answers[second_source],
                "toolCapabilities": sorted(lesson_presentations.CAPABILITIES)}
        body.pop("consent")
        key = uid()
        answer = post(client, path + "/turn", body, second["version"], key)
        answer.raise_for_status()
        assert mastery.tick()  # Native completed, but its acknowledgement was lost.
        assert fault["cut"] == 1 and fault["answer_calls"] == 2
        stage("native_acknowledgement_lost")
        operation = "/v2/courses/operations/" + answer.json()["key"]
        assert client.get(operation).json()["state"] in {"unknown", "review", "rejected"}

        other = browser()
        meeting = other.get("/v2/courses" + meeting_path).json()
        assert meeting["id"] == initial_meeting
        close_body = {"generation": meeting["generation"], "meetingId": meeting["id"]}
        close_key = uid()
        closed = post(other, meeting_path + "/close", close_body, meeting["revision"], close_key)
        closed.raise_for_status()
        assert post(other, meeting_path + "/close", close_body, meeting["revision"], close_key).json() == closed.json()
        assert other.get("/v2/courses" + meeting_path).json()["status"] == "closed"
        stage("meeting_closed_in_second_client")
        assert post(client, path + "/turn", body, second["version"], key).json()["operationId"] == answer.json()["operationId"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not mastery.tick():
            time.sleep(1)
        assert fault["answer_calls"] == 2
        assert client.get(operation).json()["state"] == "confirmed"
        stage("original_operation_reconciled")
        with connect() as db:
            assert db.execute("""SELECT count(*) FROM learning_submissions s
                JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone()[0] == 2
            assert db.execute("""SELECT transcript FROM learning_mastery_voice_drafts
                WHERE id=%s""", (draft["id"],)).fetchone()[0] == draft["text"]
            assert db.execute("""SELECT count(*) FROM learning_mastery_commands c
                JOIN learning_mastery_bindings b ON b.id=c.binding
                WHERE b.enrollment=%s AND c.id=%s""",
                (eid, answer.json()["operationId"])).fetchone()[0] == 1
            assert db.execute("""SELECT count(*) FROM learning_mastery_commands c
                JOIN learning_mastery_bindings b ON b.id=c.binding
                WHERE b.enrollment=%s AND c.payload->>'transcriptId'=%s""",
                (eid, draft["id"])).fetchone()[0] == 0
        for _ in range(4):
            if not meeting_review.tick():
                break
        else:
            raise AssertionError("Review queue did not settle")
        assert not meeting_review.tick()
        with connect() as db:
            reviewed = db.execute("""SELECT s.id, count(DISTINCT j.id), count(DISTINCT o.id)
                FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt
                LEFT JOIN learning_review_jobs j ON j.submission=s.id
                LEFT JOIN learning_observations o ON o.submission=s.id
                WHERE a.enrollment=%s GROUP BY s.id""", (eid,)).fetchall()
            assert len(reviewed) == 2 and all(jobs == 1 and observations > 0
                                             for _, jobs, observations in reviewed), reviewed
            submitted = db.execute("""SELECT s.id,s.work_revision,w.parts
                FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt
                JOIN learning_work w ON (w.attempt,w.revision)=(a.id,s.work_revision)
                WHERE s.operation=%s AND a.enrollment=%s""",
                (answer.json()["operationId"], eid)).fetchall()
            assert len(submitted) == 1
            sid, _, parts = submitted[0]
            assert parts.get("criterion:stop") == answers[second_source]["stop"]
            assert parts.get("criterion:distance") == answers[second_source]["distance"]
            assert draft["text"] not in parts.values()
            decisions = db.execute("""SELECT o.criterion,count(DISTINCT o.id),count(DISTINCT d.revision)
                FROM learning_observations o JOIN decision_revisions d ON d.observation=o.id
                WHERE o.submission=%s GROUP BY o.criterion""", (sid,)).fetchall()
            assert {c for c, _, _ in decisions} == {"stop", "distance"}
            assert all(n == 1 and revisions == 1 for _, n, revisions in decisions)
    finally:
        for key in list(native._LIVE):
            native._close(key)
