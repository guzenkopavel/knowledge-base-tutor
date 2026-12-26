"""HTTP and durable queue tests on an independent synthetic Courses database."""

import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.database import dispose_test_database
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.programs import families, programs
from scripts.learning_lab.web import application
from services.courses.http.auth import authorize
from services.courses.learning import mastery, publication, session
from services.courses.storage import connect, uid
from services.courses.tests.test_learning_session import Port


class Provider:
    def __init__(self):
        self.calls = []
        self.modules = []
        self.question = {
            "question_id": "private-question",
            "prompt": "Как найти среднюю путевую скорость?",
            "questions": [
                {"question_id": "private-part-1", "prompt": "Каков путь?"},
                {"question_id": "private-part-2", "prompt": "Каково время?"},
            ],
        }
        self.fail = False

    def result(self, question=None, status="ready"):
        if question and self.modules:
            question = {**question, "knowledge_point_id": self.modules[0]["knowledge_points"][0]["id"]}
        return {
            "status": status,
            "state": {
                "path_revision": 1,
                "map": self.modules,
                "pending_question": question,
                "active_action": None,
                "attempts": [],
            },
            "events": [],
            "action_id": None,
        }

    def create(self, binding, topic):
        self.calls.append(("create", binding))
        self.modules = [
            {
                "id": o["id"],
                "name": o["title"],
                "client_ref": o["id"],
                "knowledge_points": [
                    {
                        "id": o["id"],
                        "client_ref": o["id"],
                        "prerequisite_ids": o.get("prerequisite_ids", []),
                    }
                ],
            }
            for o in topic["objectives"]
        ]
        # The enrollment lock is available while the provider executes.
        with connect() as db:
            db.execute(
                "SELECT id FROM learning_enrollments WHERE id=(SELECT enrollment FROM learning_mastery_bindings WHERE id=%s) FOR UPDATE NOWAIT",
                (binding,),
            )
        return self.result()

    def turn(self, binding, **kwargs):
        self.calls.append(("turn", binding, kwargs))
        if self.fail:
            raise TimeoutError()
        return self.result(self.question)

    def recover(self, binding, *, command_id):
        self.calls.append(("recover", binding, command_id))
        return self.result(self.question)


@pytest.fixture(scope="module")
def lab_database():
    if os.getenv("LEARNING_LAB_TEST") != "1":
        pytest.skip("Requires independent Docker lab")
    original = os.environ.copy()
    instance = f"mastery-binding-{os.getpid()}-{uuid4().hex[:6]}"
    token = uuid4().hex
    try:
        bootstrap(instance, disposable_token=token)
        yield
    finally:
        os.environ.clear()
        os.environ.update(original)
        dispose_test_database(instance, token)


@pytest.fixture
def lab(lab_database, monkeypatch, tmp_path):
    original = os.environ.copy()
    try:
        monkeypatch.setenv("COURSES_LEARNING", "1")
        monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
        # The fake provider has no Library or model context to revoke.
        monkeypatch.setattr(
            "services.courses.learning.mastery_guard.visible", lambda *a: True
        )
        actors = lab_actors()
        author = actors["author"]
        m = programs()["physics-intro"]
        m["edition"] = uid()
        prepared = publication.prepare(
            m, Port(), families=families(), capabilities=m["requiredCapabilities"]
        )
        with connect() as db:
            editor = authorize(
                db, author["app_id"], author["tenant_id"], author["subject_id"], 1
            )
            prior = db.execute(
                "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
                (*editor.scope, m["course"]),
            ).fetchone()
            edition = publication.publish(
                db,
                editor,
                prepared,
                expected=prior[0] if prior else 0,
                fingerprint=prepared.fingerprint,
            )
        monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
        monkeypatch.setattr(
            session, "enter", lambda *a, **kw: pytest.fail("local step selection")
        )
        client = TestClient(application(), base_url=os.environ["COURSES_ORIGIN"])
        client.headers["origin"] = os.environ["COURSES_ORIGIN"]
        login = client.post("/lab/login/learner")
        assert login.status_code == 200, login.text
        client.headers["x-csrf-token"] = login.json()["csrf"]
        yield client, edition, m
    finally:
        # Remaining jobs belong exclusively to this isolated test database.
        with connect() as db:
            db.execute("""UPDATE learning_mastery_commands SET status='review',expires=NULL
              WHERE status IN ('queued','sent','unknown')""")
        os.environ.clear()
        os.environ.update(original)


def post(client, path, body, version=0, key=None):
    return client.post(
        "/v2/courses" + path,
        json=body,
        headers={"if-match": f'"{version}"', "idempotency-key": key or uid()},
    )


def test_disabled_mastery_never_dispatches_queued_or_falls_back(lab, monkeypatch):
    client, edition, manifest = lab
    enrollment = {"editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
                  "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"]}
    response = post(client, "/enrollments", enrollment)
    assert response.status_code == 200, response.text
    eid = response.json()["resourceId"]
    monkeypatch.delenv("COURSES_DEEPTUTOR_EDITIONS")
    monkeypatch.delenv("COURSES_MASTERY_HOME")
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "1")
    assert client.get("/v2/courses/enrollments/" + eid + "/mastery").status_code == 200
    with connect() as db:
        assert mastery.claim(db, reconcile_only=True) is None
        assert mastery.claim(db) is None
    monkeypatch.delenv("COURSES_LEARNING_READONLY")
    with connect() as db:
        command = mastery.claim(db)
        assert command and command["kind"] == "create"
        db.execute("UPDATE learning_mastery_commands SET expires=now() WHERE id=%s", (command["id"],))
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "1")
    for status in ("sent", "unknown"):
        with connect() as db:
            db.execute("UPDATE learning_mastery_commands SET status=%s,expires=now() WHERE id=%s",
                       (status, command["id"]))
            recovered = mastery.claim(db, reconcile_only=True)
            assert recovered["id"] == command["id"] and recovered["status"] == "unknown"
            assert recovered["dispatched"]
    class ReadOnlyProvider:
        def read(self, _binding):
            return {"status": "unknown"}

        def create(self, *_args):
            pytest.fail("A disabled runtime must not start a new operation")

    assert mastery.run(recovered, provider=ReadOnlyProvider())
    monkeypatch.delenv("COURSES_LEARNING_READONLY")
    # The persisted executor still rejects enrollment without a configured runtime.
    assert post(client, "/enrollments", enrollment).status_code == 409
    monkeypatch.setenv("COURSES_MASTERY_HOME", "/tmp/unused-test-mastery")
    assert post(client, "/enrollments", enrollment).status_code == 200


def test_deeptutor_gate_fences_claim_and_reenable(lab, monkeypatch):
    client, edition, manifest = lab
    enrollment = {"editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
                  "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"]}
    response = post(client, "/enrollments", enrollment)
    assert response.status_code == 200, response.text
    eid = response.json()["resourceId"]
    with connect() as db:
        job = mastery.claim(db)
    monkeypatch.setenv("COURSES_DEEPTUTOR_ENABLED", "0")
    provider = Provider()
    assert not mastery.run(job, provider=provider)
    assert not provider.calls
    assert post(client, "/enrollments", enrollment).status_code == 409
    assert client.get(f"/v2/courses/enrollments/{eid}/mastery").status_code == 200
    with connect() as db:
        assert mastery.claim(db) is None
        assert db.execute("SELECT status,dispatched FROM learning_mastery_commands WHERE id=%s",
                          (job["id"],)).fetchone() == ("queued", False)
    monkeypatch.delenv("COURSES_DEEPTUTOR_ENABLED")
    with connect() as db:
        resumed = mastery.claim(db)
    assert resumed["id"] == job["id"] and mastery.run(resumed, provider=provider)
    with connect() as db:
        queued = db.execute("""SELECT id FROM learning_mastery_commands
            WHERE binding=%s AND status='queued'""", (job["binding"],)).fetchone()[0]
    monkeypatch.setenv("COURSES_DEEPTUTOR_ENABLED", "0")
    with connect() as db:
        assert mastery.claim(db) is None
        db.execute("""UPDATE learning_mastery_commands SET status='unknown',dispatched=true
            WHERE id=%s""", (queued,))
        recovery = mastery.claim(db)
    assert recovery["id"] == queued and recovery["status"] == "unknown"
    before = len(provider.calls)
    assert mastery.run(recovery, provider=provider)
    assert [c[0] for c in provider.calls[before:]] == ["recover"]
    monkeypatch.delenv("COURSES_DEEPTUTOR_ENABLED")


def test_binding_http_recovery_and_partial(lab):
    client, edition, manifest = lab
    enroll = {
        "editionId": edition,
        "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": manifest["requiredCapabilities"],
    }
    assert post(client, "/enrollments", enroll).status_code == 409
    enroll["capabilities"] = [*enroll["capabilities"], "mastery.v1"]
    response = post(client, "/enrollments", enroll)
    assert response.status_code == 200, response.text
    eid = response.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"

    def view():
        response = client.get("/v2/courses" + path)
        assert response.status_code == 200, response.text
        return response.json()

    provider = Provider()
    assert view()["status"] == "pending"
    assert mastery.tick(provider=provider)
    assert mastery.tick(provider=provider)
    current = view()
    assert not current["canTransfer"]
    assert current["questionId"] and len(current["parts"]) == 2
    assert "private-" not in str(current)
    observation = {
        "generation": current["generation"],
        "actionId": current["actionId"],
        "deliveryId": uid(),
        "sequence": 0,
        "channel": "web",
        "kind": "shown",
    }
    key = uid()
    first = post(client, path + "/observe", observation, current["version"], key)
    assert first.status_code == 200, first.text
    assert (
        post(client, path + "/observe", observation, current["version"], key).json()
        == first.json()
    )
    assert view()["version"] == current["version"]
    part = current["parts"][0]["id"]
    body = {
        "generation": current["generation"],
        "actionId": current["actionId"],
        "questionId": current["questionId"],
        "purpose": "answer",
        "text": "",
        "answers": {part: "10 м"},
        "baseRevision": 0,
    }
    key = uid()
    response = post(client, path + "/turn", body, current["version"], key)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "queued"
    assert (
        post(client, path + "/turn", body, current["version"], key).json()
        == response.json()
    )
    provider.fail = True
    assert mastery.tick(provider=provider)
    operation = client.get("/v2/courses/operations/" + key).json()
    assert operation["state"] == "unknown"
    assert view()["draft"]["answers"] == {part: "10 м"}
    with connect() as db:
        db.execute(
            "UPDATE learning_mastery_commands SET expires=now() WHERE status='unknown'"
        )
    assert mastery.tick(provider=provider)
    assert client.get("/v2/courses/operations/" + key).json()["state"] == "confirmed"
    assert [c[0] for c in provider.calls] == ["create", "turn", "turn", "recover"]
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) FROM learning_attempts WHERE enrollment=%s", (eid,)
            ).fetchone()[0]
            == 1
        )
    assert (
        post(client, path + "/turn", body, current["version"], uid()).status_code == 409
    )


def test_draft_and_stale_generation(lab):
    client, edition, manifest = lab
    teacher = lab_actors()["teacher"]["subject_id"]
    r = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": teacher,
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    assert r.status_code == 200, r.text
    eid = r.json()["resourceId"]
    provider = Provider()
    mastery.tick(provider=provider)
    mastery.tick(provider=provider)
    path = f"/enrollments/{eid}/mastery"
    v = client.get("/v2/courses" + path).json()
    draft = {
        "generation": v["generation"],
        "actionId": v["actionId"],
        "questionId": v["questionId"],
        "baseRevision": 0,
        "text": "Черновик",
        "answers": {},
    }
    assert (
        post(
            client, path + "/draft", {**draft, "generation": 99}, v["version"]
        ).status_code
        == 409
    )
    key = uid()
    result = post(client, path + "/draft", draft, v["version"], key)
    assert result.status_code == 200, result.text
    assert (
        post(client, path + "/draft", draft, v["version"], key).json() == result.json()
    )
    assert client.get("/v2/courses" + path).json()["draft"]["text"] == "Черновик"
    assert post(client, path + "/draft", draft, v["version"]).status_code == 409
    answer = {
        "generation": v["generation"],
        "actionId": v["actionId"],
        "questionId": v["questionId"],
        "purpose": "answer",
        "text": "Старый ответ",
        "answers": {},
        "baseRevision": 0,
    }
    assert post(client, path + "/turn", answer, v["version"]).status_code == 409
    # A question action cannot be used as an ask_user reply.
    answer.update(purpose="reply", questionId=None)
    assert post(client, path + "/turn", answer, v["version"]).status_code == 409


def test_help_preserves_pending_work_and_message_cannot_bypass_it(lab):
    client, edition, manifest = lab
    r = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    assert r.status_code == 200
    eid = r.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    view = lambda: client.get("/v2/courses" + path).json()
    provider = Provider()
    mastery.tick(provider=provider)
    mastery.tick(provider=provider)
    v = view()
    assert (
        post(
            client,
            path + "/draft",
            {
                "generation": v["generation"],
                "actionId": v["actionId"],
                "questionId": v["questionId"],
                "baseRevision": 0,
                "text": "Мой черновик",
            },
            v["version"],
        ).status_code
        == 200
    )
    with connect() as db:
        attempt = db.execute(
            "SELECT id FROM learning_attempts WHERE enrollment=%s AND NOT closed",
            (eid,),
        ).fetchone()[0]
    message = {
        "generation": v["generation"],
        "actionId": v["actionId"],
        "purpose": "message",
        "text": "Уточни",
    }
    assert post(client, path + "/turn", message, v["version"]).status_code == 409
    help_request = {**message, "purpose": "help", "questionId": v["questionId"]}
    assert post(client, path + "/turn", help_request, v["version"]).status_code == 200
    provider.help = lambda *a, **kw: {
        "status": "ready",
        "events": [{"type": "content", "data": {"text": "Путь измеряется в метрах."}}],
    }
    mastery.tick(provider=provider)
    ask_view = view()
    assert (
        ask_view["questionId"] == v["questionId"]
        and ask_view["draft"]["text"] == "Мой черновик"
    )
    assert any(
        m["role"] == "learner" and m["text"] == "Уточни" for m in ask_view["messages"]
    )
    with connect() as db:
        assert (
            db.execute(
                "SELECT id FROM learning_attempts WHERE enrollment=%s AND NOT closed",
                (eid,),
            ).fetchone()[0]
            == attempt
        )


def test_reenrollment_binds_without_local_entry(lab, monkeypatch):
    client, edition, manifest = lab
    teacher = lab_actors()["teacher"]["subject_id"]
    caps = [*manifest["requiredCapabilities"], "mastery.v1"]
    initial = post(
        client,
        "/enrollments",
        {"editionId": edition, "teacherId": teacher, "capabilities": caps},
    )
    assert initial.status_code == 200
    source = initial.json()["resourceId"]
    m = {**manifest, "edition": uid()}
    prepared = publication.prepare(
        m, Port(), families=families(), capabilities=m["requiredCapabilities"]
    )
    with connect() as db:
        a = lab_actors()["author"]
        editor = authorize(db, a["app_id"], a["tenant_id"], a["subject_id"], 1)
        v = db.execute(
            "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
            (*editor.scope, m["course"]),
        ).fetchone()[0]
        target = publication.publish(
            db, editor, prepared, expected=v, fingerprint=prepared.fingerprint
        )
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition + "," + target)
    r = post(
        client,
        "/enrollments",
        {
            "editionId": target,
            "teacherId": teacher,
            "capabilities": caps,
            "previousEnrollmentId": source,
        },
        initial.json()["version"],
    )
    assert r.status_code == 200, r.text
    new = r.json()["resourceId"]
    with connect() as db:
        assert (
            db.execute(
                "SELECT executor FROM learning_enrollments WHERE id=%s", (new,)
            ).fetchone()[0]
            == "deeptutor"
        )
        assert (
            db.execute(
                "SELECT count(*) FROM learning_attempts WHERE enrollment=%s", (new,)
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute(
                "SELECT count(*) FROM learning_mastery_bindings WHERE enrollment=%s",
                (new,),
            ).fetchone()[0]
            == 1
        )


def test_answer_then_ask_user_links_original_submission(lab):
    client, edition, manifest = lab
    r = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    assert r.status_code == 200
    eid = r.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    view = lambda: client.get("/v2/courses" + path).json()
    provider = Provider()
    mastery.tick(provider=provider)
    mastery.tick(provider=provider)
    v = view()
    original_turn = provider.turn
    native_question = None

    def ask(binding, **kwargs):
        nonlocal native_question
        native_question = kwargs["mastery_answer"]["question_id"]
        result = original_turn(binding, **kwargs)
        result["state"]["active_action"] = {
            "action_id": "private-ask",
            "prompt": "Уточни единицы",
        }
        result["answer_receipt"] = {"question_id": native_question, "status": "clarification"}
        result["status"] = "waiting_input"
        return result

    provider.turn = ask
    key = uid()
    answer = {
        "generation": v["generation"],
        "actionId": v["actionId"],
        "questionId": v["questionId"],
        "purpose": "answer",
        "text": "1,67 м/с",
        "baseRevision": 0,
    }
    receipt = post(client, path + "/turn", answer, v["version"], key)
    assert receipt.status_code == 200
    answer_operation = receipt.json()["operationId"]
    mastery.tick(provider=provider)
    ask_view = view()
    assert ask_view["status"] == "waiting_input"

    def finish(binding, **kwargs):
        assert "user_reply" in kwargs
        result = provider.result()
        result["state"]["attempts"] = [{"question_id": native_question,
            "knowledge_point_id": provider.modules[0]["knowledge_points"][0]["id"],
            "voided": False, "correct": True}]
        return result

    provider.turn = finish
    reply = {
        "generation": v["generation"],
        "actionId": ask_view["actionId"],
        "purpose": "reply",
        "text": "Метры в секунду",
    }
    assert post(client, path + "/turn", reply, ask_view["version"]).status_code == 200
    mastery.tick(provider=provider)
    with connect() as db:
        rows = db.execute(
            """SELECT s.operation,s.work_revision,w.parts FROM learning_submissions s
          JOIN learning_attempts a ON a.id=s.attempt JOIN learning_work w
          ON (w.attempt,w.revision)=(s.attempt,s.work_revision) WHERE a.enrollment=%s""",
            (eid,),
        ).fetchall()
        assert rows == [(answer_operation, 1, {"answer": "1,67 м/с"})]


@pytest.mark.parametrize("before_send", [True, False])
def test_only_proven_prestart_failure_can_be_retried(lab, before_send):
    from services.courses.engine.deeptutor.mastery import MasteryRejected

    client, edition, manifest = lab
    r = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    assert r.status_code == 200
    eid = r.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    view = lambda: client.get("/v2/courses" + path).json()
    provider = Provider()
    provider.question = None
    mastery.tick(provider=provider)
    mastery.tick(provider=provider)
    v = view()
    key = uid()
    body = {
        "generation": v["generation"],
        "actionId": v["actionId"],
        "purpose": "message",
        "text": "Поясни",
    }
    assert post(client, path + "/turn", body, v["version"], key).status_code == 200

    def fail(*args, **kwargs):
        if before_send:
            raise MasteryRejected("invalid")
        raise ValueError("response decoding failed")

    provider.turn = fail
    mastery.tick(provider=provider)
    receipt = client.get("/v2/courses/operations/" + key).json()
    assert receipt["state"] == ("rejected" if before_send else "unknown")
    if not before_send:
        assert post(client, path + "/turn", body, v["version"]).status_code == 409
        with connect() as db:
            db.execute(
                """UPDATE learning_mastery_commands SET expires=now()
              WHERE binding=(SELECT id FROM learning_mastery_bindings WHERE enrollment=%s)
              AND status='unknown'""",
                (eid,),
            )
        mastery.tick(provider=provider)
        assert provider.calls[-1][0] == "recover"


def test_training_request_and_reentry_never_choose_a_local_step(lab):
    client, edition, manifest = lab
    r = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    assert r.status_code == 200
    eid = r.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    view = lambda: client.get("/v2/courses" + path).json()
    provider = Provider()
    mastery.tick(provider=provider)
    mastery.tick(provider=provider)
    first = view()
    with connect() as db:
        attempt = db.execute(
            "SELECT id FROM learning_attempts WHERE enrollment=%s AND NOT closed",
            (eid,),
        ).fetchone()[0]
    assert (
        post(
            client,
            f"/enrollments/{eid}/actions",
            {
                "generation": first["generation"],
                "attemptId": attempt,
                "action": "training",
            },
            1,
        ).status_code
        == 409
    )
    request = {
        "generation": first["generation"],
        "actionId": first["actionId"],
        "purpose": "message",
        "text": "Хочу потренироваться",
    }
    assert post(client, path + "/turn", request, first["version"]).status_code == 409
    request.update(purpose="help", questionId=first["questionId"])
    calls = []

    def help_request(binding, **kwargs):
        calls.append(kwargs)
        return {"status": "ready", "events": []}

    provider.help = help_request
    assert post(client, path + "/turn", request, first["version"]).status_code == 200
    mastery.tick(provider=provider)
    assert calls[0]["content"] == "Хочу потренироваться"
    calls = len(provider.calls)
    assert view() == view()
    assert len(provider.calls) == calls
    with connect() as db:
        assert (
            db.execute(
                "SELECT id FROM learning_attempts WHERE enrollment=%s AND NOT closed",
                (eid,),
            ).fetchone()[0]
            == attempt
        )


def test_full_answer_replaces_draft_without_hidden_text(lab):
    client, edition, manifest = lab
    enrollment = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    eid = enrollment.json()["resourceId"]
    provider = Provider()
    mastery.tick(provider=provider)
    mastery.tick(provider=provider)
    path = f"/enrollments/{eid}/mastery"
    v = client.get("/v2/courses" + path).json()
    base = {
        "generation": v["generation"],
        "actionId": v["actionId"],
        "questionId": v["questionId"],
    }
    assert (
        post(
            client,
            path + "/draft",
            {**base, "baseRevision": 0, "text": "Удалённый текст"},
            v["version"],
        ).status_code
        == 200
    )
    answer = {
        **base,
        "purpose": "answer",
        "baseRevision": 1,
        "text": "",
        "answers": {v["parts"][0]["id"]: "10 м"},
    }
    assert (
        post(
            client, path + "/turn", {**answer, "useDraft": True}, v["version"]
        ).status_code
        == 409
    )
    assert post(client, path + "/turn", answer, v["version"]).status_code == 200
    with connect() as db:
        parts = db.execute(
            """SELECT w.parts FROM learning_work w JOIN learning_attempts a ON a.id=w.attempt
            WHERE a.enrollment=%s ORDER BY w.revision DESC LIMIT 1""",
            (eid,),
        ).fetchone()[0]
        assert parts["answer"] == "" and "Удалённый текст" not in str(parts)


def test_create_dependency_failure_before_guard_can_recover(lab, monkeypatch):
    from services.courses.contracts import Failure

    client, edition, manifest = lab
    enrollment = post(
        client,
        "/enrollments",
        {
            "editionId": edition,
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
        },
    )
    eid = enrollment.json()["resourceId"]

    def unavailable(*args):
        raise Failure(503, "dependency_unavailable")

    monkeypatch.setattr(mastery, "adapter", unavailable)
    assert mastery.tick()
    path = f"/enrollments/{eid}/mastery"
    v = client.get("/v2/courses" + path).json()
    assert v["status"] == "rejected"
    assert (
        post(
            client, path + "/recover", {"generation": v["generation"]}, v["version"]
        ).status_code
        == 200
    )
    with connect() as db:
        job = mastery.claim(db)
        assert job["kind"] == "create"
    assert mastery.run(job, provider=Provider())
