"""Source revocation across real Library, Courses and Memory stores."""
# ruff: noqa: F811
import cProfile
import hashlib
import os
import pstats
import time
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.common.python_app import create_app
from services.common.register import register
from services.courses.contracts import Failure
from services.courses.engine.deeptutor import mastery as native
from services.courses.http.auth import hashed, resolve
from services.courses.learning import (
    mastery,
    mastery_guard,
    voice_mastery,
)
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import Study, library_lab  # noqa: F401
from services.courses.tests.test_mastery_binding import post
from services.memory.register_contact import register_contact


def test_revocation_fences_second_session_memory_and_delayed_voice(library_lab, monkeypatch):
    class QuotingStudy(Study):
        def create(self, binding, topic):
            result = super().create(binding, topic)
            self.maps[binding] = result["state"]
            return result

        def turn(self, binding, **kwargs):
            result = super().turn(binding, **kwargs)
            source = next(s for s in self.guard.context()
                          if s["object_id"] == "study-physics-intro-observe")
            result["events"][0]["data"]["text"] = "Учебная цитата: " + source["text"]
            return result

    monkeypatch.setattr(native, "MasteryAdapter", QuotingStudy)
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "synthetic-" + "x" * 40)
    learner, teacher = (lab_actors()[k] for k in ("learner", "teacher"))
    manifest = programs.mastery_programs()["physics-intro"]
    app = application()
    app.state.learning = programs

    def login():
        client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
        client.headers["origin"] = os.environ["COURSES_ORIGIN"]
        response = client.post("/lab/login/learner")
        response.raise_for_status()
        client.headers["x-csrf-token"] = response.json()["csrf"]
        return client

    client = login()
    response = post(client, "/enrollments", {
        "editionId": library_lab, "teacherId": teacher["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
    })
    response.raise_for_status()
    eid = response.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    assert mastery.tick() and mastery.tick()
    view = client.get("/v2/courses" + path).json()
    assert view["messages"] and view["questionId"]
    with connect() as db:
        token = client.cookies.get("courses_session")
        actor = resolve(db, token)
        _, binding = mastery.binding(db, actor, eid)
        speech = next(s for s in voice_mastery.speeches(db, actor, "mastery", eid)
                      if "Учебная цитата" in s["text"])
        grant = voice_mastery.issue_mastery(db, actor, eid, view["version"], uid(), {
            "generation": view["generation"], "actionId": view["actionId"],
            "questionId": view["questionId"], "purpose": "answer", "consent": True,
        }, hashed(token))
    lease = voice_mastery.receive({"type": "course.v2.open", "callId": grant["callId"],
                                  "ticket": grant["ticket"]})
    if os.getenv("COURSES_PROFILE_VOICE") == "1":
        base = {"callId": grant["callId"], "generation": lease["generation"],
                "scopeRev": lease["scopeRev"], "requestId": uid(), "playbackId": uid(),
                "deliveryId": speech["deliveryId"], "contentRev": speech["contentRev"]}
        events = [{**base, "type": "course.v2.speak", "seq": 1},
                  {**base, "type": "course.v2.speak", "seq": 2},
                  {**base, "type": "course.v2.playback", "seq": 3, "segment": 0,
                   "playedSamples": 2400, "totalSamples": 2400, "sampleRate": 24000,
                   "spanStart": 0, "spanEnd": len(speech["text"]), "complete": True}]
        for event in events:
            profiler = cProfile.Profile()
            started = time.perf_counter()
            reply = profiler.runcall(voice_mastery.receive, event)
            elapsed = time.perf_counter() - started
            assert reply["status"] == "accepted"
            stats = pstats.Stats(profiler).stats
            names = ("receive", "_scope", "_validate_grant", "_session_actor",
                     "_reconcile_output", "_output", "visible", "_check_grants",
                     "execute", "fetchone", "fetchall")
            summary = {}
            for (_file, _line, name), (count, _total, own, cumulative, _callers) in stats.items():
                label = name if name in names else None
                if "execute" in name:
                    label = "sql.execute"
                elif name == "call" and _file.endswith("knowledge_library/client.py"):
                    label = "library.call"
                elif name == "request" and _file.endswith("httpx/_client.py"):
                    label = "httpx.request"
                if label:
                    entry = summary.setdefault(label, [0, 0.0, 0.0])
                    entry[0] += count
                    entry[1] += own
                    entry[2] += cumulative
            print("VOICE_PROFILE", event["type"], round(elapsed, 3),
                  {k: [v[0], round(v[1], 3), round(v[2], 3)] for k, v in summary.items()})
    response = post(client, path + "/draft", {
        "generation": view["generation"], "actionId": view["actionId"],
        "questionId": view["questionId"], "baseRevision": 0,
        "text": "Моя независимая запись", "answers": {},
    }, view["version"])
    response.raise_for_status()

    # Start the actual Memory application against the same disposable lab's
    # separate Memory database. Only an independent learner note is stored.
    secret = uuid4().hex
    with psycopg.connect(os.environ["MEMORY_DSN"]) as db:
        register(db, {"app_id": learner["app_id"], "config_revision": 1,
            "tenants": [learner["tenant_id"]],
            "config": {"memory_mode": "standard", "profile_integration": False,
                       "agent_actions": True, "semantic_search": False,
                       "allowed_memory_policies": ["standard", "off"]},
            "credential": {"sha256": hashlib.sha256(secret.encode()).hexdigest(),
                "principal": "courses", "permissions": ["session.open", "event.write",
                    "memory.context", "context.read", "memory.search"],
                "tenants": [learner["tenant_id"]]}})
        register_contact(db, {"app_id": learner["app_id"], "tenant": learner["tenant_id"],
            "principal": "courses", "user": learner["subject_id"], "persona": "tutor",
            "relation": "pair", "channel": "web", "audience": "private",
            "speakers": [{"role": "user", "id": learner["subject_id"]},
                         {"role": "agent", "id": "tutor"}]})
    with monkeypatch.context() as env:
        env.setenv("COMPANION_SERVICE", "memory")
        env.setenv("DATABASE_URL", os.environ["MEMORY_DSN"])
        memory_app = create_app()
    with TestClient(memory_app) as memory:
        def call(path, body, key):
            r = memory.post("/v1" + path, json=body, headers={
                "Authorization": "Bearer " + secret, "Idempotency-Key": key})
            r.raise_for_status()
            return r.json()

        scope = {"user": learner["subject_id"], "persona": "tutor",
                 "channel": "web", "audience": "private"}
        first = call("/sessions", {"select": scope, "client_session": "first"}, "first")
        source = call("/sessions/" + first["session_id"] + "/events", {
            "write_ref": first["write_ref"], "policy_epoch": first["stamp"]["policy_epoch"],
            "branch_rev": first["stamp"]["branch_rev"], "event": {"meta": {
                "event_id": "note", "turn_id": "note", "source_id": "note", "source_rev": 1,
                "speaker": learner["subject_id"], "role": "user", "origin": "conversation",
                "at": "2026-12-24T12:00:00Z", "modality": "text"},
                "data": {"kind": "message", "stage": "final_input",
                         "text": "Я играю на скрипке."}}}, "note")["source"]
        second = call("/sessions", {"select": scope, "client_session": "second"}, "second")
        ref = programs.ref("study-physics-intro-observe")
        search = {"collectionId": programs.COLLECTION, "query": ref["objectId"],
                  "role": "example", "format": "text", "purpose": "teach"}
        with library.client(os.environ, "courses", "learner") as reader:
            hits = reader.call("search", search)["items"]
            assert any(hit["ref"] == ref for hit in hits)
            original = reader.call("read", {"ref": ref, "role": "example",
                                            "format": "text", "purpose": "model"})["text"]
            assert "Учебная цитата: " + original in str(view["messages"])
        with library.client(os.environ, "editor") as editor:
            revoke = {"collectionId": programs.COLLECTION,
                "ref": programs.ref("study-physics-intro-observe"),
                "recipient": {"application": learner["app_id"], "tenant": learner["tenant_id"]},
                "rights": [], "expectedPolicyRevision": 2}
            editor.call("setGrant", revoke, key=uid())
        with library.client(os.environ, "courses", "learner") as reader:
            assert not reader.call("search", search)["items"]
        # A second browser session cannot see the protected projection or
        # reuse the earlier speech ticket after the Library decision changes.
        resumed = login()
        hidden = resumed.get("/v2/courses" + path).json()
        assert hidden["status"] == "requires_review" and not hidden["messages"]
        assert hidden["draft"]["text"] == "Моя независимая запись"
        with connect() as db:
            resumed_actor = resolve(db, resumed.cookies.get("courses_session"))
            assert not mastery_guard.visible(resumed_actor, eid)
            assert not mastery_guard.history_visible(resumed_actor, binding["id"])
            assert not voice_mastery.speeches(db, resumed_actor, "mastery", eid)
            assert db.execute("SELECT count(*) FROM memory_dispatch WHERE eid=%s", (eid,)).fetchone() == (0,)
        with pytest.raises(Failure):
            voice_mastery.receive({"type": "course.v2.speak", "callId": grant["callId"],
                "generation": lease["generation"], "scopeRev": lease["scopeRev"], "seq": 1,
                "requestId": uid(), "playbackId": uid(), "deliveryId": speech["deliveryId"],
                "contentRev": speech["contentRev"]})
        found = call("/sessions/" + second["session_id"] + "/recall", {
            "lookup": {"by_refs": [source]}, "purpose": "direct_answer"}, "independent")
        assert found["hits"] and "скрипке" in str(found["hits"])
        queried = call("/sessions/" + second["session_id"] + "/recall", {
            "lookup": {"query": "Учебная цитата"}, "purpose": "direct_answer"}, "quote")
        assert "Учебная цитата:" not in str(queried["hits"])
        # Historical records remain stored; the current projection is denied.
        with connect() as db:
            saved = db.execute("SELECT public_state FROM learning_mastery_bindings WHERE id=%s",
                               (binding["id"],)).fetchone()[0]
            assert "Учебная цитата:" in str(saved["messages"])
