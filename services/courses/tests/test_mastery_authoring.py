"""Library-backed authoring and study boundaries on a disposable lab instance."""

import os
import socket
import subprocess
import sys
import time
from typing import ClassVar
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from scripts.learning_lab import library, programs
from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.database import dispose_test_database, settings
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.http.auth import authorize
from services.courses.learning import authoring_jobs, mastery, publication
from services.courses.learning.library import Library
from services.courses.storage import connect, uid


def test_legacy_source_identity_requires_exact_authorized_relationship():
    from services.courses.learning import mastery_guard

    grant = {"placement": {"goal": "read", "resource": {"objectId": "source"}},
             "fragment_id": "whole:new", "role": "explain", "sha256": "abc",
             "goals": ["read"], "collection_id": "c", "object_id": "source", "revision": "1"}
    pinned = {k: grant[k] for k in ("placement", "fragment_id", "role", "sha256", "goals")}
    pinned["fragment_id"] = "whole"
    assert mastery_guard.reconcile_bindings([grant], {"source_bindings": [pinned]})[0]["fragment_id"] == "whole"
    for change in ({"sha256": "changed"}, {"role": "practice"}, {"goals": ["other"]},
                   {"placement": {"goal": "other"}}):
        current = {**grant, **change}
        assert mastery_guard.reconcile_bindings([current], {"source_bindings": [pinned]})[0]["fragment_id"] == "whole:new"


@pytest.fixture
def library_lab():
    if os.getenv("LEARNING_LAB_TEST") != "1":
        pytest.skip("Requires independent Docker lab")
    original = os.environ.copy()
    instance = f"mastery-author-{os.getpid()}-{uuid4().hex[:6]}"
    token = uuid4().hex
    server = None
    try:
        env = bootstrap(instance, disposable_token=token)
        library.provision(env)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        os.environ.update(LIBRARY_URL=f"http://127.0.0.1:{port}",
                          COURSES_LEARNING="1", COURSES_DEEPTUTOR_AUTHORING="1",
                          COURSES_MASTERY_HOME=str(settings(instance)[0] / "mastery"))
        server = subprocess.Popen([sys.executable, "-m", "uvicorn",
            "services.knowledge_library.http:create_app", "--factory", "--host", "127.0.0.1",
            "--port", str(port), "--no-access-log"], stdout=subprocess.DEVNULL)
        for _ in range(120):
            assert server.poll() is None
            try:
                httpx.get(os.environ["LIBRARY_URL"], trust_env=False)
                break
            except httpx.ConnectError:
                time.sleep(.25)
        else:
            raise TimeoutError()
        m = programs.mastery_programs()["physics-intro"]
        ids = {p[k]["objectId"] for p in m["placements"].values() for k in ("resource", "knowledge")}
        ids |= {"topic-K", "source-K"}
        docs = [d for d in programs.materials() if d["objectId"] in ids]
        with library.client(os.environ, "editor") as editor:
            library.install(editor, [m], docs)
        with library.client(os.environ, "courses", "learner") as reader:
            prepared = publication.prepare(m, Library(reader, programs.supports),
                families=programs.families(), capabilities=m["requiredCapabilities"])
        assert prepared.ready, prepared.gaps
        with connect() as db:
            actor = authorize(db, "a", lab_actors()["author"]["tenant_id"], "author", 1)
            eid = publication.publish(db, actor, prepared, expected=0, fingerprint=prepared.fingerprint)
        yield eid
    finally:
        if server:
            server.terminate()
            server.wait(timeout=20)
        os.environ.clear()
        os.environ.update(original)
        dispose_test_database(instance, token)


class Native:
    calls: ClassVar[list] = []
    fail = None

    def __init__(self, root, guard):
        self.guard = guard

    def draft(self, binding, *, command_id, name, goal, must_cover, teaching_language="ru"):
        assert teaching_language == "ru"
        rid = self.guard.begin(binding, command_id, {"name": name})
        self.guard.finish(binding, rid, {"total_tokens": 12})
        self.calls.append(name)
        modules = [] if name == self.fail else [
            {"name": name, "objective": "Объяснить " + name,
             "knowledge_points": [{"name": name}],
             "source_refs": [s.key for s in self.guard.active_sources]}]
        return {"status": "ready", "draft": {"modules": modules,
                "coverage": {"reported": True, "covered": len(must_cover),
                             "documents": len(must_cover), "missing": []}},
                "audit": {"exact": True, "source_keys": [s.key for s in self.guard.active_sources]}}

    def prepare(self, binding, topic):
        points = []
        for o in topic["objectives"]:
            points.append({"id": o["id"], "client_ref": o["id"],
                           "source_refs": o["source_refs"],
                           "required_visual_tasks": o["required_visual_tasks"],
                           "prerequisite_ids": o["prerequisite_ids"]})
        return {"status": "ready", "authoring": {"status": "complete"},
                "state": {"map": [{"knowledge_points": points}]}}


def test_appsec_interrupted_authoring_and_required_check(library_lab, monkeypatch):
    """Real HTTP Library and Courses; the private native provider is simulated."""
    from services.courses.engine.deeptutor import mastery as native

    class Interrupted(Native):
        receipts: ClassVar[dict] = {}
        interrupted = False

        def draft(self, binding, **kwargs):
            result = super().draft(binding, **kwargs)
            self.receipts[binding, kwargs["command_id"]] = result
            if not self.interrupted:
                type(self).interrupted = True
                raise TimeoutError("receipt lost after native completion")
            return result

        def read_draft(self, binding, command):
            return self.receipts.get((binding, command), {"status": "absent"})

    monkeypatch.setattr(native, "MasteryAdapter", Interrupted)
    Native.calls = []
    Native.fail = None
    m = programs.mastery_programs()["mobile-appsec"]
    # In this AC-57 variant, proposal and transfer assess the other criteria.
    # Only homework independently verifies authorship.
    for step in ("proposal", "transfer"):
        m["steps"][step]["criteria"].remove("authorship")
    # A failed independent check pauses the route until it can be repeated.
    m["steps"]["homework"]["transitions"]["difficulty"] = "@pause"
    assert [key for key, step in m["steps"].items()
            if step["method"]["id"] == "M6" and "authorship" in step["criteria"]] == ["homework"]
    ids = {p[k]["objectId"] for p in m["placements"].values() for k in ("resource", "knowledge")}
    ids |= {"topic-A", "source-A", "topic-H", "source-H"}
    docs = [d for d in programs.materials() if d["objectId"] in ids]
    with library.client(os.environ, "editor") as editor:
        library.install(editor, [m], docs)
    # An unavailable optional format does not remove the required author check.
    m["placements"]["optional-audio"] = {
        "goal": "retain", "knowledge": programs.ref("A1"), "resource": programs.ref("unprepared-audio"),
        "language": "ru", "role": "example", "format": "audio", "purpose": "teach",
        "mandatory": False, "alternatives": [], "assists": [],
    }
    m["steps"]["example"]["placements"].append("optional-audio")
    with library.client(os.environ, "courses", "learner") as reader:
        prepared = publication.prepare(m, Library(reader, programs.supports),
            families=programs.families(), capabilities=m["requiredCapabilities"])
    assert prepared.ready, prepared.gaps
    with connect() as db:
        author = authorize(db, "a", lab_actors()["author"]["tenant_id"], "author", 1)
        edition = publication.publish(db, author, prepared, expected=0, fingerprint=prepared.fingerprint)

    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    client.headers["x-csrf-token"] = login.json()["csrf"]

    def post(path, body, version=0):
        return client.post("/v2/courses" + path, json=body,
                           headers={"if-match": f'"{version}"', "idempotency-key": uid()})

    def preview():
        r = post("/previews", {"course": "mobile-appsec", "origin": {"kind": "template", "editionId": edition}})
        assert r.status_code == 200, r.text
        return r.json()["resourceId"]

    def report(pid):
        return client.get("/v2/courses/previews/" + pid).json()

    pid = preview()
    assert authoring_jobs.tick()
    assert not report(pid)["publishable"] and len(Native.calls) == 1
    # Simulate an expired worker lease only in this disposable test database.
    with connect() as db:
        db.execute("""UPDATE learning_authoring_jobs SET expires=now()
                      WHERE preview=%s AND status='unknown'""", (pid,))
    assert authoring_jobs.tick()
    ready = report(pid)
    assert ready["publishable"], ready
    assert len(Native.calls) == len(set(Native.calls)) == len(m["goals"])
    assert any(b["id"] == "format-optional-audio" and not b["required"] and b["status"] == "incomplete"
               for b in ready["readiness"]["blocks"])
    enroll = {"editionId": pid, "teacherId": lab_actors()["teacher"]["subject_id"],
              "capabilities": [*m["requiredCapabilities"], "mastery.v1"]}
    enrolled = post("/enrollments", enroll)
    assert enrolled.status_code == 200
    from services.courses.learning import assistance

    with connect() as db:
        learner = lab_actors()["learner"]
        actor = authorize(db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1)
        worksheet = programs._content()["worksheet"].text
        spans = assistance.spans(db, actor, enrolled.json()["resourceId"], worksheet)
        assert spans["visibility"][0] == worksheet.index("превью в списке последних")
        assert spans["retention"] and spans["authorship"] is None

    actor = lab_actors()["learner"]
    grant = {"collectionId": programs.COLLECTION, "ref": programs.ref("homework"),
             "recipient": {"application": actor["app_id"], "tenant": actor["tenant_id"]},
             "rights": [], "expectedPolicyRevision": 2}
    with library.client(os.environ, "editor") as editor:
        editor.call("setGrant", grant, key=uid())
        try:
            broken = preview()
            base = report(broken)
            assert not base["publishable"], base
            assert any("homework" in gap for gap in base["gaps"]), base["gaps"]
            with library.client(os.environ, "courses", "learner") as reader:
                reviews = Library(reader, programs.supports).review(m)
                assert "homework-prompt" not in reviews or not reviews["homework-prompt"].available
                assert all(reviews[k].available for k in ("diagnostic-prompt", "proposal-prompt", "transfer-prompt"))
            assert authoring_jobs.tick()
            after = report(broken)
            assert not after["publishable"], after
            assert after["gaps"] == base["gaps"]
            enroll["editionId"] = broken
            assert post("/enrollments", enroll).status_code == 409
            with connect() as db:
                compiled = db.execute("SELECT compiled FROM learning_previews WHERE id=%s", (broken,)).fetchone()[0]
                assert compiled is None
        finally:
            editor.call("setGrant", {**grant, "rights": list(programs.RIGHTS), "expectedPolicyRevision": 3}, key=uid())


def test_http_readiness_retry_and_publish(library_lab, monkeypatch):
    from services.courses.engine.deeptutor import mastery as native
    monkeypatch.setattr(native, "MasteryAdapter", Native)
    Native.calls = []
    Native.fail = "Определить полный путь"
    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/author")
    assert login.status_code == 200, login.text
    client.headers["x-csrf-token"] = login.json()["csrf"]
    def post(path, body, version=0, key=None):
        return client.post("/v2/courses" + path, json=body,
                           headers={"if-match": f'"{version}"', "idempotency-key": key or uid()})
    response = post("/previews", {"course": "physics-intro",
                                  "origin": {"kind": "template", "editionId": library_lab}})
    assert response.status_code == 200, response.text
    preview = response.json()["resourceId"]
    assert authoring_jobs.tick()
    report = client.get("/v2/courses/previews/" + preview).json()
    assert not report["publishable"], report
    blocks = report["readiness"]["blocks"]
    failed = next(b for b in blocks if b["title"] == Native.fail)
    assert failed["status"] == "incomplete" and failed["retryable"], blocks
    ready = {b["id"] for b in blocks if b["status"] == "ready"}
    assert ready
    Native.fail = None
    class BrokenGraph(Native):
        def prepare(self, binding, topic):
            return {"status": "ready", "authoring": {"status": "incomplete"}}

    monkeypatch.setattr(native, "MasteryAdapter", BrokenGraph)
    before = len(Native.calls)
    key = uid()
    response = post(f"/previews/{preview}/retry", {"blockId": failed["id"]}, report["version"], key)
    assert response.status_code == 200, response.text
    assert post(f"/previews/{preview}/retry", {"blockId": failed["id"]}, report["version"], key).json() == response.json()
    assert authoring_jobs.tick()
    assert Native.calls[before:] == [failed["title"]]
    report = client.get("/v2/courses/previews/" + preview).json()
    assert ready <= {b["id"] for b in report["readiness"]["blocks"] if b["status"] == "ready"}
    assert not report["publishable"], report
    monkeypatch.setattr(native, "MasteryAdapter", Native)
    response = post(f"/previews/{preview}/retry", {"blockId": failed["id"]}, report["version"])
    assert response.status_code == 200, response.text
    assert authoring_jobs.tick()
    assert Native.calls[before:] == [failed["title"]]
    report = client.get("/v2/courses/previews/" + preview).json()
    assert report["publishable"], report
    response = post("/publications", {"draftId": preview, "digest": report["digest"]}, report["version"])
    assert response.status_code == 200, response.text
    with connect() as db:
        assert db.execute("SELECT outline FROM learning_mastery_editions WHERE edition=%s",
                          (response.json()["resourceId"],)).fetchone()
    edition = response.json()["resourceId"]
    monkeypatch.setenv("COURSES_DEEPTUTOR_AUTHORING", "0")
    monkeypatch.delenv("COURSES_MASTERY_HOME")
    login = client.post("/lab/login/learner")
    client.headers["x-csrf-token"] = login.json()["csrf"]
    data = {"editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*programs.mastery_programs()["physics-intro"]["requiredCapabilities"], "mastery.v1"]}
    response = post("/enrollments", data)
    assert response.status_code == 409, response.text
    monkeypatch.setenv("COURSES_MASTERY_HOME", "/tmp/unused-mastery-test")
    data["capabilities"].remove("mastery.v1")
    response = post("/enrollments", data)
    assert response.status_code == 409, response.text
    data["capabilities"].append("mastery.v1")
    response = post("/enrollments", data)
    assert response.status_code == 200, response.text
    with connect() as db:
        assert db.execute("SELECT executor FROM learning_enrollments WHERE id=%s",
                          (response.json()["resourceId"],)).fetchone()[0] == "deeptutor"


class Study:
    contexts: ClassVar[list] = []
    def __init__(self, root, guard):
        self.guard = guard
        self.state = None

    def create(self, binding, topic):
        self.guard.check(binding, "create")
        objectives = topic["objectives"]
        self.state = {"map": [
            {"id": o["id"], "client_ref": o["id"], "name": o["title"],
             "knowledge_points": [{"id": o["id"], "client_ref": o["id"],
                 "source_refs": o["source_refs"], "required_visual_tasks": o.get("required_visual_tasks", []),
                 "prerequisite_ids": o.get("prerequisite_ids", [])}]}
            for o in objectives], "active_module_id": None, "pending_question": None,
            "active_action": None, "attempts": [], "path_revision": 1}
        return {"status": "ready", "state": self.state, "events": []}

    def turn(self, binding, *, command_id, content, **kwargs):
        rid = self.guard.begin(binding, command_id, {"text": content})
        self.guard.finish(binding, rid, {"total_tokens": 10})
        self.contexts.append(self.guard.context())
        first = self.maps[binding]["map"][0]["client_ref"]
        state = {"map": [], "active_module_id": first, "path_revision": 1,
                 "pending_question": {"question_id": "q", "prompt": "Вопрос", "questions": []},
                 "active_action": None, "attempts": []}
        # Keep the map provided at create in the test's per-binding instance.
        state["map"] = self.maps[binding]["map"]
        return {"status": "waiting_input", "state": state,
                "events": [{"event_id": "event", "cursor": 1, "type": "content",
                            "data": {"text": "Объяснение преподавателя", "turn_id": "turn"}}]}

    maps: ClassVar[dict] = {}


def test_scoped_study_revocation_and_clean_generation(library_lab, monkeypatch):
    from services.courses.engine.deeptutor import mastery as native

    class StatefulStudy(Study):
        def create(self, binding, topic):
            result = super().create(binding, topic)
            self.maps[binding] = result["state"]
            return result

    monkeypatch.setattr(native, "MasteryAdapter", StatefulStudy)
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    client.headers["x-csrf-token"] = login.json()["csrf"]
    def post(path, body, version=0):
        return client.post("/v2/courses" + path, json=body,
                           headers={"if-match": f'"{version}"', "idempotency-key": uid()})
    m = programs.mastery_programs()["physics-intro"]
    response = post("/enrollments", {"editionId": library_lab,
        "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*m["requiredCapabilities"], "mastery.v1"]})
    assert response.status_code == 200, response.text
    eid = response.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    assert mastery.tick() and mastery.tick()
    view = client.get("/v2/courses" + path).json()
    assert view["status"] == "waiting_input" and view["messages"]
    # Exercise the durable nested-call budget and a stolen lease on this binding.
    from services.courses.learning import mastery_guard
    binding = None
    command, lease, root = uid(), uid(), uid()
    with connect() as db:
        binding = db.execute("SELECT id FROM learning_mastery_bindings WHERE enrollment=%s", (eid,)).fetchone()[0]
        db.execute("INSERT INTO learning_mastery_turns(id,binding,token_limit) VALUES(%s,%s,3000)", (root, binding))
        db.execute("""INSERT INTO learning_mastery_commands(id,binding,kind,payload,root_turn,status,lease,expires)
                      VALUES(%s,%s,'turn','{}',%s,'sent',%s,now()+interval '1 minute')""",
                   (command, binding, root, lease))
    old_guard = mastery_guard.for_binding(binding, command, lease)
    reservation = old_guard.begin(binding, "first", {"text": "a"})
    with pytest.raises(GuardDenied, match="budget_pending"):
        old_guard.begin(binding, "nested", {"text": "b"})
    new_lease = uid()
    with connect() as db:
        db.execute("UPDATE learning_mastery_commands SET lease=%s,status='unknown' WHERE id=%s",
                   (new_lease, command))
    new_guard = mastery_guard.for_binding(binding, command, new_lease)
    with pytest.raises(GuardDenied, match="budget_pending"):
        new_guard.begin(binding, "nested", {"text": "b"})
    with pytest.raises(GuardDenied):
        old_guard.finish(binding, reservation, {"total_tokens": 10})
    nested = new_guard.begin(binding, "nested", {"text": "b"})
    new_guard.finish(binding, nested, {"total_tokens": 10})
    with pytest.raises(GuardDenied, match="budget_exhausted"):
        new_guard.begin(binding, "over-budget", {"text": "x" * 4000})
    with connect() as db:
        db.execute("UPDATE learning_mastery_commands SET status='confirmed',lease=NULL WHERE id=%s", (command,))
        assert mastery._root_turn(db, binding, uid(), "reply") == root
        assert mastery._root_turn(db, binding, uid(), "message") != root
    draft = post(path + "/draft", {"generation": view["generation"], "actionId": view["actionId"],
                 "questionId": view["questionId"], "baseRevision": 0, "text": "Мой черновик",
                 "answers": {}}, view["version"])
    assert draft.status_code == 200, draft.text
    actor = lab_actors()["learner"]
    ref = programs.ref("study-physics-intro-observe")
    with library.client(os.environ, "editor") as editor:
        grant = {"collectionId": programs.COLLECTION, "ref": ref,
                 "recipient": {"application": actor["app_id"], "tenant": actor["tenant_id"]},
                 "rights": [], "expectedPolicyRevision": 2}
        editor.call("setGrant", grant, key=uid())
        try:
            hidden = client.get("/v2/courses" + path).json()
            assert hidden["status"] == "requires_review" and not hidden["messages"], hidden
            assert hidden["draft"]["text"] == "Мой черновик"
            assert hidden["recoverable"]
            response = post(path + "/recover", {"generation": hidden["generation"]}, hidden["version"])
            assert response.status_code == 200, response.text
            clean = client.get("/v2/courses" + path).json()
            assert clean["generation"] == hidden["generation"] + 1
            assert clean["recoveryDraft"]["text"] == "Мой черновик"
            assert mastery.tick() and mastery.tick()
            clean = client.get("/v2/courses" + path).json()
            assert clean["status"] == "waiting_input", clean
            assert len(clean["blockedGoals"]) == 2
            assert {s["object_id"] for s in Study.contexts[-1]} == {"study-physics-intro-measure"}
        finally:
            editor.call("setGrant", {**grant, "rights": list(programs.RIGHTS),
                        "expectedPolicyRevision": 3}, key=uid())


def test_draft_rejects_substituted_source():
    topic = {"objectives": [{"source_refs": ["approved"]}]}
    response = {"status": "ready", "audit": {"exact": True, "source_keys": ["approved"]},
        "draft": {"coverage": {"reported": True, "covered": 1, "documents": 1, "missing": []},
                  "modules": [{"name": "Цель", "objective": "Действие",
                               "knowledge_points": [{"name": "Действие"}], "source_refs": ["other"]}]}}
    assert authoring_jobs._proposal(topic, response) is None
    response["draft"]["modules"][0]["source_refs"] = ["approved"]
    assert authoring_jobs._proposal(topic, response) == "Действие"
    response["audit"]["exact"] = False
    assert authoring_jobs._proposal(topic, response) is None


def test_derived_goal_requires_every_original_source():
    from services.courses.learning import mastery_guard

    grants = [{"collection_id": "c", "object_id": name, "revision": "1",
               "fragment_id": "whole", "role": "explain", "sha256": "a" * 64,
               "goals": ["goal"]} for name in ("one", "two")]
    keys = authoring_jobs.author_refs(grants)
    expected = {"goal": keys}
    hashes = {key: "a" * 64 for key in keys}
    assert mastery_guard.authored_goals(grants, expected, hashes) == {"goal"}
    assert mastery_guard.authored_goals(grants[1:], expected, hashes) == set()
    assert mastery_guard.authored_goals(grants, expected, {**hashes, keys[0]: "b" * 64}) == set()


def test_each_teaching_relationship_is_checked(monkeypatch):
    from contextlib import nullcontext

    from services.courses.learning import mastery_guard

    class Library:
        @property
        def client(self):
            return self

        def inspect(self, placements):
            return {k: p["knowledge"]["objectId"] != "denied" for k, p in placements.items()}

        def call(self, operation, request):
            if operation == "read":
                return {"kind": "text", "text": "Разрешённый текст"}
            return {"items": [{"status": "available"}]}

    lib = Library()
    monkeypatch.setattr(mastery_guard, "gateway", lambda actor: nullcontext(lib))
    base = {"resource": {"collectionId": "c", "objectId": "r", "revision": 1},
            "purpose": "teach", "format": "text", "role": "example", "assists": []}
    placements = {"a": {**base, "goal": "a", "knowledge": {"objectId": "allowed"}},
                  "b": {**base, "goal": "b", "knowledge": {"objectId": "denied"}}}
    grants = mastery_guard._collect(None, {"placements": placements})
    assert [g["goals"] for g in grants] == [["a"]]
    monkeypatch.setattr(lib, "inspect", lambda p: {k: False for k in p})
    with pytest.raises(GuardDenied):
        mastery_guard._check_grants(None, grants)
