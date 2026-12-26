"""HTTP handoff with PostgreSQL, real Library grants and a portable runtime."""
# ruff: noqa: F811
import os
from copy import deepcopy
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.courses.contracts import Failure
from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.http.auth import hashed, resolve
from services.courses.learning import (
    lesson_presentations,
    mastery,
    mastery_guard,
    mastery_transfer,
    publication,
    voice_mastery,
    work,
)
from services.courses.learning.portable_mastery import PortableProvider
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401
from services.courses.tests.test_mastery_binding import Provider, post


class NativeFixture(Provider):
    """A deterministic native boundary; the target provider and authorization are real."""
    def __init__(self, diagnostic=False):
        super().__init__()
        self.diagnostic = diagnostic
        self.states = {}
        self.exports = {}
        self.job = None

    def create(self, binding, topic):
        result = super().create(binding, topic)
        for module, objective in zip(result["state"]["map"], topic["objectives"], strict=True):
            for key in ("source_refs", "required_visual_tasks"):
                module["knowledge_points"][0][key] = objective.get(key, [])
        self.modules = result["state"]["map"]
        self.states[binding] = result["state"]
        return result

    def turn(self, binding, **kwargs):
        result = super().turn(binding, **kwargs)
        state = result["state"]
        module = next(m for m in self.modules if m["client_ref"] ==
                      ("observe" if self.diagnostic else "journey"))
        point = module["knowledge_points"][0]["id"]
        state.update(active_module_id=module["id"], active_point_id=point,
                     schedule={"next": None, "reviews": [
                         {"id": "review-1", "point_id": point, "due_at": "2030-01-02T10:00:00Z",
                          "due": False}]}, text_prompt=None)
        if kwargs.get("mastery_answer"):
            job = self.job
            choices = lesson_presentations.native(binding, job["id"], job["lease"], "options", {"goal": "Проверка"})
            option = next(o for o in choices["options"] if o["mode"] == "assessment")
            issued = lesson_presentations.native(binding, job["id"], job["lease"], "present", {
                "contextVersion": choices["contextVersion"], "requestKey": option["requestKey"],
                "optionId": option["id"], "operation": option["operation"]})
            state["attempts"] = [{"question_id": "private-question"}]
            state["pending_question"] = {"question_id": "assessment-question", "presentation_id": issued["id"],
                                         "prompt": "Определи остановку и путь."}
        self.states[binding] = state
        return result

    def export_state(self, binding):
        if binding in self.exports:
            return deepcopy(self.exports[binding])
        state = self.states[binding]
        return deepcopy({"schema": "mastery-transfer.v1", "map": state["map"],
            "schedule": state["schedule"], "active_module_id": state["active_module_id"],
            "active_point_id": state["active_point_id"], "pending_question": state["pending_question"],
            "active_action": None, "text_prompt": None, "attempts": state.get("attempts", []), "capsule_ref": "fixture"})

    def import_state(self, binding, topic, state, *, command_id):
        self.exports[binding] = deepcopy(state)
        self.states[binding] = {k: deepcopy(v) for k, v in state.items() if k not in {"schema", "capsule_ref"}}
        return deepcopy(state)

    def read(self, binding):
        return PortableProvider._result({"schema": "mastery-transfer.v1", "capsule_ref": "fixture",
                                        **self.states[binding]}, 1, [])


@pytest.mark.parametrize("share_interval,consent_only", [(False, False), (True, False), (False, True)])
def test_http_handoff_preserves_open_work_and_fences_old_generation(
    library_lab, monkeypatch, share_interval, consent_only
):
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    client = TestClient(application(), base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/pilot-transfer-f6")
    assert login.status_code == 200, login.text
    client.headers["x-csrf-token"] = login.json()["csrf"]
    from scripts.learning_lab.programs import mastery_programs

    manifest = mastery_programs()["physics-intro"]
    enrolled = post(client, "/enrollments", {"editionId": library_lab,
        "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"]})
    assert enrolled.status_code == 200, enrolled.text
    eid = enrolled.json()["resourceId"]
    native = NativeFixture(diagnostic=not share_interval)
    assert mastery.tick(provider=native)
    path = f"/enrollments/{eid}/mastery"
    with connect() as db:
        actor = resolve(db, client.cookies.get("courses_session"))
        e, b = mastery.binding(db, actor, eid)
        grants = mastery_guard._collect(actor, publication.edition(db, actor, e["edition_id"])["manifest"])
        refs = [{k: v for k, v in g.items() if k != "text"} for g in grants]
        db.execute("""INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
            VALUES(%s,%s,%s,250000,true,true)""",
            (b["id"], mastery_transfer._guard_identity(actor, b, refs, True), Jsonb(refs)))
        exposed = mastery_guard._fragments(grants)[0].key
        db.execute("INSERT INTO learning_mastery_exposures(binding,fragment) VALUES(%s,%s)",
                   (b["id"], exposed))
        original_binding = b["id"]
        native.job = mastery.claim(db)
    assert mastery.run(native.job, provider=native)
    before = client.get("/v2/courses" + path).json()
    assert before["questionId"], before["status"]
    caps = sorted(lesson_presentations.DEVICE_CAPABILITIES)
    answer = {"generation": before["generation"], "actionId": before["actionId"],
        "questionId": before["questionId"], "purpose": "answer", "text": "Путь 6 м",
        "answers": {}, "baseRevision": 0, "toolCapabilities": caps}
    assert post(client, path + "/turn", answer, before["version"]).status_code == 200
    with connect() as db:
        native.job = mastery.claim(db)
    assert mastery.run(native.job, provider=native)
    before = client.get("/v2/courses" + path).json()
    assert before["canTransfer"] and before["assessmentCriteria"] and before["presentations"]
    from services.courses.learning import training_consent

    with connect() as db:
        consent = training_consent.view(db, actor, eid)
        assert consent and consent["status"] == "available"
        assert not before["canAskHelp"]
    p = before["presentations"][0]
    base = {"generation": before["generation"], "actionId": before["actionId"], "presentationId": p["id"],
            "presentationVersion": p["version"], "toolCapabilities": caps}
    assert post(client, path + "/presentations/control", {**base, "revision": p["revision"],
        "control": {"type": "take_control"}}, before["version"]).status_code == 200
    assert post(client, path + "/presentations/observe", {**base, "revision": p["revision"] + 1,
        "sequence": 0, "receipt": {"kind": "shown", "parts": p["requiredParts"], "address": p["address"]}},
        before["version"]).status_code == 200
    real_provider = mastery_transfer._provider

    def provider(actor, tid, binding, phase):
        return native if binding["provider"] == "deeptutor" else real_provider(actor, tid, binding, phase)

    monkeypatch.setattr(mastery_transfer, "_provider", provider)
    if consent_only:
        denied_rate = post(client, path + "/presentations/control", {
            **base, "toolCapabilities": sorted(lesson_presentations.CAPABILITIES),
            "revision": p["revision"] + 1, "control": {"type": "rate", "rate": 0.5}
        }, before["version"])
        assert denied_rate.status_code == 409
        rate = post(client, path + "/presentations/control", {
            **base, "revision": p["revision"] + 1, "control": {"type": "rate", "rate": 0.5}
        }, before["version"])
        assert rate.status_code == 200, rate.text
        current = client.get("/v2/courses" + path).json()
        assert current["presentations"][0]["control"]["rate"] == 0.5
        help_request = {"generation": current["generation"], "actionId": current["actionId"],
                        "questionId": current["questionId"], "purpose": "help",
                        "text": "Можно объяснение?", "answers": {}}
        assert not current["canAskHelp"]
        assert post(client, path + "/turn", help_request, current["version"]).status_code == 409
        with connect() as db:
            submission_count = db.execute("""SELECT count(*) FROM learning_submissions s
                JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone()[0]
        declined = post(client, path + "/training-consent", {
            "generation": current["generation"], "actionId": current["actionId"], "decision": "decline"
        }, current["version"])
        assert declined.status_code == 200, declined.text
        transfer_index = client.get("/v2/courses" + path + "/transfers").json()
        blocked = post(client, path + "/transfers", {"target": "portable"}, transfer_index["version"])
        assert blocked.status_code == 409, blocked.text
        accepted = post(client, path + "/training-consent", {
            "generation": current["generation"], "actionId": current["actionId"], "decision": "accept"
        }, current["version"])
        assert accepted.status_code == 200, accepted.text
        response = client.get("/v2/courses" + path)
        assert response.status_code == 200, response.text
        current = response.json()
        assert current["canAskHelp"] and current["trainingConsent"]["status"] == "accepted"
        assert current["presentations"][0]["id"] == p["id"]
        blocked = post(client, path + "/transfers", {"target": "portable"}, transfer_index["version"])
        assert blocked.status_code == 409, blocked.text
        assert client.get("/v2/courses" + path).json()["questionId"] == current["questionId"]
        with connect() as db:
            assert lesson_presentations.ready(db, actor, eid, current["version"], current["actionId"], caps)
            _, binding = mastery.binding(db, actor, eid)
            assert db.execute("""SELECT count(*) FROM learning_submissions s
                JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""",
                (eid,)).fetchone()[0] == submission_count
        assert post(client, path + "/turn", help_request, current["version"]).status_code == 200
        def help_result(*_args, **_kwargs):
            return {"status": "ready", "events": [{"type": "content", "data": {
                "text": "Проверьте границы остановки."}}]}

        monkeypatch.setattr(native, "help", help_result, raising=False)
        with connect() as db:
            job = mastery.claim(db)
        assert mastery.run(job, provider=native)
        current = client.get("/v2/courses" + path).json()
        with connect() as db:
            _, b = mastery.binding(db, actor, eid)
            fragment = next(iter(b["public_state"]["helpMessages"]))
        observed = post(client, path + "/observe", {"generation": current["generation"],
            "actionId": current["actionId"], "deliveryId": uid(), "sequence": 0,
            "channel": "web", "kind": "shown", "fragmentId": fragment}, current["version"])
        assert observed.status_code == 200, observed.text

        def finish(binding_id, **_kwargs):
            state = deepcopy(native.states[binding_id])
            state.update(pending_question=None, active_action=None, text_prompt=None,
                         attempts=[{"question_id": "assessment-question"}])
            native.states[binding_id] = state
            return {"status": "ready", "state": state, "events": [], "action_id": None}

        monkeypatch.setattr(native, "turn", finish)
        answered = post(client, path + "/turn", {"generation": current["generation"],
            "actionId": current["actionId"], "questionId": current["questionId"], "purpose": "answer",
            "text": "Путь 10 м, остановка 1–2 с", "answers": {}, "baseRevision": 0,
            "toolCapabilities": caps}, current["version"])
        assert answered.status_code == 200, answered.text
        with connect() as db:
            job = mastery.claim(db)
        assert mastery.run(job, provider=native)
        with connect() as db:
            saved = db.execute("""SELECT a.closed,a.context,a.assistance FROM learning_attempts a
                JOIN learning_submissions s ON s.attempt=a.id WHERE a.enrollment=%s
                AND a.context->>'previousMode'='assessment'""", (eid,)).fetchone()
            assert saved and saved[0] and saved[1].get("uncertainAssistance")
        current = client.get("/v2/courses" + path).json()
        queued = post(client, path + "/turn", {"generation": current["generation"],
            "actionId": current["actionId"], "purpose": "message", "text": "Продолжим.", "answers": {}},
            current["version"])
        assert queued.status_code == 200, queued.text
        with connect() as db:
            _, b = mastery.binding(db, actor, eid)
            with pytest.raises(Failure):
                mastery_transfer._quiescent(db, eid, b["id"])
            job = mastery.claim(db)
            assert job and job["status"] == "sent"
            with pytest.raises(Failure):
                mastery_transfer._quiescent(db, eid, b["id"])
            db.execute("UPDATE learning_mastery_commands SET status='unknown' WHERE id=%s", (job["id"],))
            with pytest.raises(Failure):
                mastery_transfer._quiescent(db, eid, b["id"])
            # Restore the simulated lost-ack state for the controlled provider.
            db.execute("UPDATE learning_mastery_commands SET status='sent' WHERE id=%s", (job["id"],))
        assert mastery.run(job, provider=native)
        index = client.get("/v2/courses" + path + "/transfers").json()
        prepared = post(client, path + "/transfers", {"target": "portable"}, index["version"])
        assert prepared.status_code == 200, prepared.text
        transfer = prepared.json()
        assert transfer["status"] == "prepared", transfer
        switched = post(client, path + "/transfers/" + transfer["id"] + "/move",
                        {"action": "commit"}, transfer["revision"])
        assert switched.status_code == 200, switched.text
        with connect() as db:
            assert db.execute("""SELECT a.closed,a.context,a.assistance FROM learning_attempts a
                JOIN learning_submissions s ON s.attempt=a.id WHERE a.enrollment=%s
                AND a.context->>'previousMode'='assessment'""", (eid,)).fetchone() == saved
        return
    if share_interval:
        current = client.get("/v2/courses" + path).json()["presentations"][0]
        data = p["public"]["data"]
        i = next(i for i in range(len(data["t"]) - 1) if data["x"][i] == data["x"][i + 1])
        interval = data["t"][i:i + 2]
        selected = post(client, path + "/presentations/control", {**base, "revision": current["revision"],
            "control": {"type": "select", "address": {"interval": interval}}}, before["version"])
        assert selected.status_code == 200, selected.text
        current = client.get("/v2/courses" + path).json()["presentations"][0]
        transfer = {**base, "revision": current["revision"], "sequence": current["nextSequence"],
                    "receipt": {"kind": "shown", "parts": ["ruler"],
                                "address": current["control"]["address"],
                                "selection": {"interval": interval}}}
        premature = post(client, path + "/draft", {
            "generation": before["generation"], "actionId": before["actionId"],
            "questionId": before["questionId"], "baseRevision": 0, "text": "", "answers": {},
            "transfer": {"presentationId": p["id"], "presentationVersion": p["version"],
                         "revision": current["revision"], "partId": "criterion:stop"},
        }, before["version"])
        assert premature.status_code == 409, premature.text
        observed = post(client, path + "/presentations/observe", transfer, before["version"])
        assert observed.status_code == 200, observed.text
        shared = post(client, path + "/draft", {
            "generation": before["generation"], "actionId": before["actionId"],
            "questionId": before["questionId"], "baseRevision": 0, "text": "", "answers": {},
            "transfer": {"presentationId": p["id"], "presentationVersion": p["version"],
                         "revision": current["revision"], "partId": "criterion:stop"},
        }, before["version"])
        assert shared.status_code == 200, shared.text
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "isolated-voice-" + "x" * 40)
    scope = {"generation": before["generation"], "actionId": before["actionId"],
             "questionId": before["questionId"], "purpose": "answer", "consent": True}
    with connect() as db:
        grant = voice_mastery.issue_mastery(db, actor, eid, before["version"], uid(), scope,
            hashed(client.cookies.get("courses_session")))
    lease = voice_mastery.receive({"type": "course.v2.open", "callId": grant["callId"], "ticket": grant["ticket"]})
    turn = {"callId": grant["callId"], "generation": lease["generation"], "scopeRev": lease["scopeRev"],
            "deliveryId": lease["deliveryId"], "turnId": uid()}
    assert voice_mastery.receive({**turn, "type": "course.v2.start", "seq": 1, "inputRev": 0})["status"] == "accepted"
    spoken = "Остановка началась в одну секунду и закончилась в 2 секунды."
    assert voice_mastery.receive({**turn, "type": "course.v2.final", "seq": 2, "inputRev": 1,
        "text": spoken, "author": "verified", "end": "complete"})["status"] == "review"
    with connect() as db:
        draft = voice_mastery.read_draft(db, actor, "mastery", eid)["draft"]
    assert draft["suggestedText"] == "1–2 с"
    saved = post(client, path + "/draft", {**{k: scope[k] for k in ("generation", "actionId", "questionId")},
        "baseRevision": int(share_interval), "text": "", "criterionAnswers": {
            c["id"]: draft["suggestedText"] if c["id"] == ("distance" if share_interval else "stop") else "10 м"
            for c in before["assessmentCriteria"] if not share_interval or c["id"] != "stop"},
        "source": "edited_transcript", "transcriptId": draft["id"],
        "sourcePartId": "criterion:" + ("distance" if share_interval else "stop")}, before["version"])
    assert saved.status_code == 200, saved.text
    if share_interval:
        from services.courses.learning import intents

        with connect() as db:
            data = {"removeGoals": [], "addVisualGoals": [], "replacements": {}, "reason": "Уточнить план"}
            current_version = work.owner(db, actor, eid)["version"]
            first = intents.propose_change(db, actor, eid, current_version, data)["resourceId"]
            second = intents.propose_change(db, actor, eid, current_version, data)["resourceId"]
            rows = {r["id"]: r for r in intents.changes(db, actor, eid)["changes"]}
            intents.decide_change(db, actor, eid, first, rows[first]["version"],
                                  {"decision": "accept", "digest": rows[first]["digest"]})
    index = client.get("/v2/courses" + path + "/transfers").json()
    assert index["canTransfer"] and not index["transfers"]
    if not share_interval:
        # A missing old component and an incomplete export must never activate
        # the staged generation. Cancellation preserves the original action.
        from services.courses.engine.deeptutor.mastery import MasteryRejected

        monkeypatch.setenv("MEMORY_URL", "http://127.0.0.1:1")
        original_export = native.export_state

        def missing(*_):
            raise MasteryRejected("native_component_missing")

        def incomplete(binding):
            state = original_export(binding)
            state.pop("schedule")
            return state

        for faulty_export in (missing, incomplete):
            with monkeypatch.context() as patch:
                patch.setattr(native, "export_state", faulty_export)
                attempt = post(client, path + "/transfers", {"target": "portable"},
                               index["version"]).json()
            assert attempt["status"] == "paused"
            with connect() as db:
                row = db.execute("SELECT snapshot IS NULL FROM learning_mastery_transfers WHERE id=%s",
                                 (attempt["id"],)).fetchone()
                assert row[0] == (faulty_export is missing)
            cancelled = post(client, path + "/transfers/" + attempt["id"] + "/move",
                             {"action": "cancel"}, attempt["revision"])
            assert cancelled.status_code == 200, cancelled.text
            index = client.get("/v2/courses" + path + "/transfers").json()
            assert client.get("/v2/courses" + path).json()["questionId"] == before["questionId"]
    key = uid()
    prepared = post(client, path + "/transfers", {"target": "portable"}, index["version"], key)
    assert prepared.status_code == 200, prepared.text
    transfer = prepared.json()
    assert transfer["status"] == "prepared", transfer
    # Transfer guards hydrate only previously exposed, currently authorized text.
    for binding in (original_binding,):
        guard = mastery_transfer.transfer_guard(actor, transfer["id"], binding, "export")
        retained = replace(guard, retained=(exposed,))
        retained.check(binding, "transfer_export")
        assert len(retained.active_sources) == 1 and retained.active_sources[0].text
        with monkeypatch.context() as patch:
            def revoked(*_):
                raise GuardDenied("source_unavailable")
            patch.setattr(mastery_guard, "_check_grants", revoked)
            with pytest.raises(GuardDenied):
                retained.check(binding, "transfer_export")
    assert post(client, path + "/transfers", {"target": "portable"}, index["version"], key).json() == transfer
    frozen = client.get("/v2/courses" + path).json()
    assert frozen["status"] == "frozen" and frozen["canTransfer"]
    assert not frozen["messages"] and not frozen["presentations"] and frozen["questionId"] is None
    assert client.get("/v2/courses" + path + "/transfers").json()["transfers"][0]["id"] == transfer["id"]
    assert post(client, path + "/turn", {"generation": before["generation"],
        "actionId": before["actionId"], "questionId": before["questionId"], "purpose": "answer",
        "text": "1,67 м/с", "answers": {}, "baseRevision": 0}, before["version"]).status_code == 409
    cancel = post(client, path + "/transfers/" + transfer["id"] + "/move", {"action": "cancel"},
                  transfer["revision"])
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancelled"
    assert client.get("/v2/courses" + path).json()["questionId"] == before["questionId"]
    index = client.get("/v2/courses" + path + "/transfers").json()
    transfer = post(client, path + "/transfers", {"target": "portable"}, index["version"]).json()
    assert transfer["status"] == "prepared", transfer
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "1")
    assert post(client, path + "/transfers/" + transfer["id"] + "/move", {"action": "commit"},
                transfer["revision"]).status_code == 409
    monkeypatch.delenv("COURSES_LEARNING_READONLY")
    move = post(client, path + "/transfers/" + transfer["id"] + "/move", {"action": "commit"}, transfer["revision"])
    assert move.status_code == 200, move.text
    assert move.json()["status"] == "switched", move.text
    if share_interval:
        with connect() as db:
            rows = {r["id"]: r for r in intents.changes(db, actor, eid)["changes"]}
            assert rows[first]["needsReconciliation"] and rows[second]["needsReconciliation"]
            with pytest.raises(Failure):
                intents.decide_change(db, actor, eid, first, rows[first]["version"],
                                      {"decision": "accept", "digest": rows[first]["digest"]})
            successor = intents.decide_change(db, actor, eid, first, rows[first]["version"],
                {"decision": "reconcile", "digest": rows[first]["digest"]})
            assert successor["resourceId"] != first
            fresh = {r["id"]: r for r in intents.changes(db, actor, eid)["changes"]}
            assert not fresh[successor["resourceId"]]["needsReconciliation"]
            intents.decide_change(db, actor, eid, second, fresh[second]["version"],
                                 {"decision": "keep", "digest": fresh[second]["digest"]})
    after_response = client.get("/v2/courses" + path)
    assert after_response.status_code == 200, after_response.text
    after = after_response.json()
    assert after["questionId"] == before["questionId"]
    assert after["generation"] == transfer["generation"] > before["generation"] + 1
    if not share_interval:
        # Simulate an older read that advanced the action version while
        # leaving the inherited presentation at its switch version.
        with connect() as db:
            _, current = mastery.binding(db, actor, eid, lock=True)
            db.execute("UPDATE learning_mastery_bindings SET action_version=action_version+1 WHERE id=%s",
                       (current["id"],))
        stale = client.get("/v2/courses" + path).json()
        assert stale["questionId"] == after["questionId"] and not stale["presentations"]
        assert post(client, path + "/turn", {"generation": stale["generation"],
            "actionId": stale["actionId"], "questionId": stale["questionId"], "purpose": "answer",
            "text": "Ответ", "answers": {}, "baseRevision": 0, "toolCapabilities": caps},
            stale["version"]).status_code == 409
        recovery = post(client, path + "/recover", {"generation": stale["generation"]}, stale["version"])
        assert recovery.status_code == 200, recovery.text
        assert mastery.tick()
        restored = client.get("/v2/courses" + path).json()
        assert restored["questionId"] == stale["questionId"]
        assert restored["presentations"][0]["id"] == after["presentations"][0]["id"]
        assert restored["presentations"][0]["control"]["controller"] == "teacher"
        after = restored
    assert post(client, path + "/turn", {"generation": before["generation"],
        "actionId": before["actionId"], "questionId": before["questionId"], "purpose": "answer",
        "text": "1,67 м/с", "answers": {}, "baseRevision": 0}, before["version"]).status_code == 409
    assert client.get("/v2/courses/plan").status_code == 200
    meeting = client.get("/v2/courses" + path + "/meeting").json()
    closed = post(client, path + "/meeting/close",
        {"generation": meeting["generation"], "meetingId": meeting["id"]}, meeting["revision"])
    assert closed.status_code == 200, closed.text
    meeting = client.get("/v2/courses" + path + "/meeting").json()
    resumed = post(client, path + "/meeting/resume",
        {"generation": meeting["generation"], "meetingId": meeting["id"]}, meeting["revision"])
    assert resumed.status_code == 200, resumed.text
    resumed_view = client.get("/v2/courses" + path).json()
    assert resumed_view["questionId"] == after["questionId"] and resumed_view["presentations"]
    assert resumed_view["presentations"][0]["revision"] > after["presentations"][0]["revision"]
    with pytest.raises(Failure) as rejected:
        voice_mastery.receive({**turn, "type": "course.v2.start", "seq": 3, "inputRev": 1})
    assert getattr(rejected.value, "status", None) in {403, 409}
    with connect() as db:
        live, binding = mastery.binding(db, actor, eid)
        attempt = work.active(db, live, live["state"]["attempt"])
        from services.courses.learning import training_consent

        assert not training_consent.allowed(db, actor, binding, attempt)
        issued = db.execute("SELECT scope FROM learning_mastery_voice_grants WHERE call_id=%s",
                            (grant["callId"],)).fetchone()[0]
        assert mastery_transfer.retained_voice(db, actor, eid, binding, attempt, issued)
        assert not mastery_transfer.retained_voice(db, actor, eid, binding, attempt,
                                                   {**issued, "questionId": uid()})
    assert post(client, path + "/presentations/control", {**base,
        "generation": after["generation"], "actionId": after["actionId"],
        "presentationId": after["presentations"][0]["id"],
        "presentationVersion": after["presentations"][0]["version"],
        "revision": after["presentations"][0]["revision"], "control": {"type": "take_control"}},
        after["version"]).status_code == 409
    after = resumed_view
    answer = {
        "generation": after["generation"], "actionId": after["actionId"], "questionId": after["questionId"],
        "purpose": "answer", "text": "", "answers": {}, "baseRevision": 1 + int(share_interval),
        "useDraft": True, "toolCapabilities": caps}
    if not share_interval:
        from services.courses.engine.deeptutor.mastery import MasteryRejected

        def refused(*_args, **_kwargs):
            raise MasteryRejected("portable_question_unlinked")

        with monkeypatch.context() as patch:
            patch.setattr(PortableProvider, "turn", refused)
            assert post(client, path + "/turn", answer, after["version"]).status_code == 200
            assert mastery.tick()
        with connect() as db:
            _, b = mastery.binding(db, actor, eid)
            assert b["status"] == "rejected"
            attempt = work.active(db, work.owner(db, actor, eid),
                                  work.owner(db, actor, eid)["state"]["attempt"])
            answer["baseRevision"] = attempt["work_revision"]
            assert not db.execute("""SELECT 1 FROM learning_submissions
                WHERE attempt=%s""", (attempt["id"],)).fetchone()
        after = client.get("/v2/courses" + path).json()
        # A legacy read advanced the action version without changing the
        # refused work. The subsequent reconciliation must retain its origin.
        with connect() as db:
            _, binding = mastery.binding(db, actor, eid, lock=True)
            db.execute("UPDATE learning_mastery_bindings SET action_version=action_version+1 WHERE id=%s",
                       (binding["id"],))
        after = client.get("/v2/courses" + path).json()
        recovery = post(client, path + "/recover", {"generation": after["generation"]}, after["version"])
        assert recovery.status_code == 200, recovery.text
        assert mastery.tick()
        recovered = client.get("/v2/courses" + path).json()
        assert recovered["version"] >= after["version"] and not recovered["canAskHelp"]
        assert recovered["trainingConsent"] is None
        with connect() as db:
            _, binding = mastery.binding(db, actor, eid)
            live = work.owner(db, actor, eid)
            attempt = work.active(db, live, live["state"]["attempt"])
            part = "criterion:stop"
            saved = work.one(db, "SELECT parts FROM learning_work WHERE attempt=%s AND revision=%s",
                             (attempt["id"], attempt["work_revision"]))["parts"]
            scope = db.execute("SELECT scope FROM learning_mastery_voice_grants WHERE call_id=%s",
                               (grant["callId"],)).fetchone()[0]
            fp = db.execute("SELECT fingerprint FROM learning_mastery_voice_confirmations WHERE draft_id=%s",
                            (draft["id"],)).fetchone()[0]
            data = {"source": "edited_transcript", "transcriptId": draft["id"],
                    "generation": binding["generation"], "purpose": "answer",
                    "actionId": recovered["actionId"], "questionId": recovered["questionId"],
                    "text": saved[part]}
            ref = (attempt["id"], attempt["work_revision"], part)
            validate = lambda value, ref: voice_mastery._retained_confirmation(
                db, actor, eid, recovered["version"], value, scope, ref, fp)
            assert validate(data, ref)
            assert not validate({**data, "text": "Изменено"}, ref)
            assert not validate({**data, "source": "voice_transcript"}, ref)
            assert not validate({**data, "questionId": uid()}, ref)
            assert not validate(data, (attempt["id"], attempt["work_revision"], "criterion:distance"))
        after = recovered
    submitted = post(client, path + "/turn", answer, after["version"])
    assert submitted.status_code == 200, submitted.text
    assert mastery.tick()
    with connect() as db:
        status = db.execute("""SELECT status FROM learning_mastery_commands
            WHERE binding=(SELECT id FROM learning_mastery_bindings
              WHERE enrollment=%s AND generation=%s)
            ORDER BY created DESC LIMIT 1""", (eid, after["generation"])).fetchone()[0]
        assert status == "confirmed", status
        record = db.execute("""SELECT s.id,w.parts,a.criteria,a.context FROM learning_submissions s
            JOIN learning_work w ON (w.attempt,w.revision)=(s.attempt,s.work_revision)
            JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s AND a.mode='assessment'""", (eid,)).fetchone()
        assert record and set(record[2]) == {c["id"] for c in after["assessmentCriteria"]}
        assert all("criterion:" + k in record[1] for k in record[2]), (record[1], record[2], after["assessmentCriteria"])
        assert record[3]["reviewStep"] == ("probe" if share_interval else "diagnostic")
        if share_interval:
            assert record[1]["criterion:stop"] == ""
        assert db.execute("SELECT transcript FROM learning_mastery_voice_drafts WHERE id=%s",
                          (draft["id"],)).fetchone()[0] == spoken
        assert db.execute("SELECT count(*) FROM learning_mastery_voice_confirmations WHERE draft_id=%s",
                          (draft["id"],)).fetchone()[0] == 1
    from services.courses.learning import meeting_review

    if share_interval:
        # Model the durable boundary after a verified personal reorder commit.
        # The switch must release its old consent and preserve a fresh review path.
        with connect() as db:
            from services.courses.learning import intents

            live, binding = mastery.binding(db, actor, eid, lock=True)
            order = list(manifest["goals"])
            change = intents.propose_change(db, actor, eid, live["version"], {
                "order": order, "removeGoals": [], "addVisualGoals": [],
                "replacements": {}, "reason": "Проверить порядок после переключения.",
            })["resourceId"]
            db.execute("""UPDATE learning_outcome_changes SET status='proposed',revision_phase='committed'
                          WHERE id=%s""", (change,))
            proposal = next(c for c in intents.changes(db, actor, eid)["changes"] if c["id"] == change)
            intents.decide_change(db, actor, eid, change, proposal["version"],
                                  {"decision": "accept", "digest": proposal["digest"]})
            assert intents.answer_boundary(db, live, binding["id"], [])
            work.event(db, live, "test-boundary", {"change": change})
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "1")
    with connect() as db:
        claimed = meeting_review.claim(db)
        assert claimed and claimed["status"] == "processing"
        _, live_binding = mastery.binding(db, actor, eid)
        with pytest.raises(Failure):
            mastery_transfer._quiescent(db, eid, live_binding["id"])
        db.rollback()  # Leave the review queued for the frozen-claim check.
    rollback = post(client, path + "/transfers",
        {"target": "deeptutor", "rollbackOf": transfer["id"]},
        client.get("/v2/courses" + path + "/transfers").json()["version"])
    assert rollback.status_code == 200, rollback.text
    back = rollback.json()
    assert back["status"] == "prepared", back
    with connect() as db:
        queued = db.execute("""SELECT j.id,j.status FROM learning_review_jobs j
            JOIN learning_review_boundaries b ON b.meeting=j.meeting WHERE b.enrollment=%s""", (eid,)).fetchall()
        assert queued and all(status == "queued" for _, status in queued)
    assert not meeting_review.tick()
    with connect() as db:
        assert db.execute("""SELECT j.id,j.status FROM learning_review_jobs j
            JOIN learning_review_boundaries b ON b.meeting=j.meeting WHERE b.enrollment=%s""", (eid,)).fetchall() == queued
    assert post(client, path + "/transfers/" + back["id"] + "/move",
                {"action": "commit"}, back["revision"]).json()["status"] == "switched"
    if share_interval:
        with connect() as db:
            live, _ = mastery.binding(db, actor, eid)
            assert not live["state"].get("changeBoundary")
            old = next(c for c in intents.changes(db, actor, eid)["changes"] if c["id"] == change)
            assert old["needsReconciliation"] and old["status"] == "proposed"
            renewed = intents.decide_change(db, actor, eid, change, old["version"],
                                            {"decision": "reconcile", "digest": old["digest"]})
            assert renewed["resourceId"] != change
    with connect() as db:
        e, b = mastery.binding(db, actor, eid)
        assert b["id"] != original_binding and b["provider"] == "deeptutor"
        assert b["snapshot"]["state"]["native_schedule"]["reviews"][0]["due_at"] == "2030-01-02T10:00:00Z"
        assert e["generation"] == back["generation"] > after["generation"]
        assert db.execute("SELECT count(*) FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s AND a.mode='assessment'", (eid,)).fetchone()[0] == 1
    monkeypatch.delenv("COURSES_LEARNING_READONLY")
    from services.courses.learning import lesson_meeting

    with connect() as db:
        meeting = lesson_meeting.view(db, actor, eid)
        lesson_meeting.close(db, actor, eid, meeting["revision"], uid(),
            {"generation": meeting["generation"], "meetingId": meeting["id"]})
    while meeting_review.tick():
        pass
    with connect() as db:
        jobs = db.execute("""SELECT s.id, count(DISTINCT j.id), count(DISTINCT o.id)
            FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt
            LEFT JOIN learning_review_jobs j ON j.submission=s.id
            LEFT JOIN learning_observations o ON o.submission=s.id
            WHERE a.enrollment=%s GROUP BY s.id""", (eid,)).fetchall()
        assert len(jobs) == 2 and all(n == 1 and observations > 0 for _, n, observations in jobs), jobs
        criteria = db.execute("""SELECT o.criterion FROM learning_observations o
            JOIN learning_submissions s ON s.id=o.submission JOIN learning_attempts a ON a.id=s.attempt
            WHERE a.enrollment=%s AND a.mode='assessment'""", (eid,)).fetchall()
        assert {r[0] for r in criteria} == set(record[2])
        if share_interval:
            stop = db.execute("""SELECT d.decision FROM learning_observations o
                JOIN decision_revisions d ON d.observation=o.id
                WHERE o.submission=%s AND o.criterion='stop'
                ORDER BY d.revision DESC LIMIT 1""", (record[0],)).fetchone()
            assert stop and stop[0]["level"] == "complete", stop
            from psycopg.rows import dict_row

            with db.cursor(row_factory=dict_row) as cur:
                saved = cur.execute("SELECT input FROM learning_review_jobs WHERE submission=%s",
                                    (record[0],)).fetchone()["input"]
                presented = lesson_presentations._get(db, p["id"])
                assert meeting_review._presentation_origin(db, {"id": eid, "version": 10**9}, saved, presented)
                assert not meeting_review._presentation_origin(db, {"id": eid, "version": 10**9}, saved,
                                                                {**presented, "binding": uid()})


def test_published_executor_survives_disabled_configuration_before_first_enrollment(library_lab, monkeypatch):
    import pytest

    from services.courses.contracts import Failure
    from services.courses.http.auth import authorize
    from services.courses.learning import session

    actor_info = lab_actors()["learner"]
    with connect() as db:
        author = authorize(db, "a", actor_info["tenant_id"], "author", 1)
        publication.register_mastery_executor(db, author, library_lab)
        actor = authorize(db, "a", actor_info["tenant_id"], actor_info["subject_id"], 1)
        monkeypatch.delenv("COURSES_DEEPTUTOR_EDITIONS", raising=False)
        monkeypatch.delenv("COURSES_MASTERY_HOME", raising=False)
        assert mastery.selected(library_lab, db, actor)
        with pytest.raises(Failure, match="capability_missing"):
            session.enrollment(db, actor, library_lab, lab_actors()["teacher"]["subject_id"], ["mastery.v1"])
