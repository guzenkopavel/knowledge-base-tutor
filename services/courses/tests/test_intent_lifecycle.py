"""Intent selection and outcome changes with an isolated HTTP Library."""

import os
from copy import deepcopy
from typing import ClassVar

from fastapi.testclient import TestClient

from scripts.learning_lab import programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.courses.learning import authoring_jobs, intents, mastery
from services.courses.storage import connect, uid

from .test_mastery_authoring import Native, Study, library_lab  # noqa: F401


def test_help_cannot_replace_current_task_stimulus():
    public = {"actionId": "action", "prompt": "Текущий вопрос?", "helpMessages": {"help": {}},
              "transcript": [
                  {"id": "task", "role": "teacher", "actionId": "action", "text": "Условие задачи."},
                  {"id": "help", "role": "teacher", "actionId": "action", "text": "Другая задача."},
              ]}
    assert mastery._current_stimulus({"public_state": public}) == ["Текущий вопрос?", "Условие задачи."]


def test_legacy_prompt_deduplicates_before_later_help():
    transcript = [
        {"id": "turn", "role": "teacher", "actionId": "prompt", "text": "Начнём. Готовы начать?"},
        {"id": "prompt", "role": "teacher", "actionId": "prompt", "text": "Готовы начать?"},
        {"id": "help", "role": "teacher", "actionId": "prompt", "text": "Подсказка"},
        {"id": "other", "role": "teacher", "actionId": "other", "text": "Готовы начать?"},
    ]
    assert [m["id"] for m in mastery._transcript({"transcript": transcript})] == ["turn", "help", "other"]
    for text in ("Не готовы начать?", "Готовы начать? Продолжим.", "СловоГотовы начать?"):
        assert not mastery._prompt_suffix(text, "Готовы начать?")


def test_map_rejects_duplicate_and_unbound_points():
    topic = {"objectives": [{"id": "a", "prerequisite_ids": []},
                            {"id": "b", "prerequisite_ids": ["a"]}]}
    state = {"map": [{"id": "ma", "client_ref": "a", "knowledge_points": [{"id": "pa", "client_ref": "a"}]},
                     {"id": "mb", "client_ref": "b", "knowledge_points": [
                         {"id": "pb", "client_ref": "b", "prerequisite_ids": ["pa"]}]}]}
    assert mastery.valid_map(topic, state)
    for field, value in (("id", "pa"), ("source_refs", ["other"]), ("prerequisite_ids", ["pb"])):
        bad = deepcopy(state)
        bad["map"][1]["knowledge_points"][0][field] = value
        assert not mastery.valid_map(topic, bad)


def test_intent_projection_removes_dependent_consent_blocks():
    from services.courses.learning.presentation import safe_intent_text

    text = ('Пожалуйста, подтвердите, хотите ли вы, чтобы я: 1. 2. 3. '
            'Добавил рекомендации по проверке. Если да — просто скажите "да".')
    assert safe_intent_text(text) == ""
    assert safe_intent_text("Получается 120 мин. в неделю.") == ""
    assert safe_intent_text("Договорились о четырёх занятиях по 30 мин каждое.") == ""
    assert safe_intent_text("Вы хотите изучить физику за 9 класс?") == "Вы хотите изучить физику за 9 класс?"
    assert safe_intent_text("Уточните участие владельца.") == "Уточните участие владельца."
    assert safe_intent_text("Объяснения на английском.") == ""


def test_intent_recovery_selection_and_policy(library_lab, monkeypatch):  # noqa: F811
    from services.courses.engine.deeptutor import mastery as native

    class Provider(Native):
        receipts: ClassVar[dict] = {}
        creates: ClassVar[list] = []
        intents: ClassVar[list] = []
        maps: ClassVar[dict] = {}
        contexts: ClassVar[list] = []
        last_help: ClassVar[list] = []

        def intent(self, binding, *, command_id, session_ref, content, language):
            assert binding == session_ref
            rid = self.guard.begin(binding, command_id, {"content": content})
            self.guard.finish(binding, rid, {"total_tokens": 10})
            self.intents.append(command_id)
            result = {"status": "ready", "events": [{"text": "Подготовлю программу."}]}
            self.receipts[command_id] = result
            raise TimeoutError("lost intent receipt")

        def recover_intent(self, binding, *, command_id, session_ref):
            return self.receipts.get(command_id, {"status": "absent"})

        def create(self, binding, topic):
            self.creates.append(binding)
            self.guard.check(binding, "create")
            self.state = None
            result = Study.create(self, binding, topic)
            self.maps[binding] = result["state"]
            return result

        def turn(self, binding, **kwargs):
            type(self).last_help = kwargs.get("help_context", [])
            return Study.turn(self, binding, **kwargs)

        def help(self, binding, **kwargs):
            return {"status": "ready", "events": [{"type": "content",
                    "data": {"text": "Сначала выделите известные величины."}}]}

    monkeypatch.setattr(native, "MasteryAdapter", Provider)
    Native.calls = []
    Native.fail = None
    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    client.headers["x-csrf-token"] = login.json()["csrf"]

    def post(path, data, version=0, key=None):
        return client.post("/v2/courses" + path, json=data,
            headers={"if-match": f'"{version}"', "idempotency-key": key or uid()})

    def get(path):
        return client.get("/v2/courses" + path)

    request = {"course": "physics-intro", "origin": {"kind": "template", "editionId": library_lab},
               "windows": [{"start": "2027-01-04T10:00:00+00:00", "minutes": 30},
                           {"start": "2027-01-06T10:00:00+00:00", "minutes": 30}],
               "sessionsPerWeek": 2, "weeklyMinutes": 60,
               "languages": {"explanation": "ru", "answer": "ru", "reading": ["ru"], "audio": ["ru"]}}
    incompatible = deepcopy(request)
    incompatible["languages"]["reading"] = ["en"]
    denied = post("/intents", incompatible)
    assert denied.status_code == 422 and "languages" in denied.json()["fields"], denied.text
    assert not get("/catalog").json()["enrollments"]
    r = post("/intents", request)
    assert r.status_code == 200, r.text
    ident = r.json()["resourceId"]
    assert intents.tick_intent()
    assert get("/intents/" + ident).json()["status"] == "unknown"
    with connect() as db:
        db.execute("UPDATE learning_intent_jobs SET expires=now() WHERE intent=%s", (ident,))
    assert intents.tick_intent()
    view = get("/intents/" + ident).json()
    assert view["status"] == "ready" and view["weeklyMinutes"] == 60 and len(Provider.intents) == 1
    r = post(f"/intents/{ident}/previews", {}, view["version"])
    assert r.status_code == 200, r.text
    pid = r.json()["resourceId"]
    Native.fail = "Определить полный путь"
    assert authoring_jobs.tick()
    p = get(f"/intents/{ident}/previews/{pid}").json()
    failed = next(b for b in p["readiness"]["blocks"] if b["retryable"])
    assert p["status"] == "incomplete"
    Native.fail = None
    retry = post(f"/previews/{pid}/retry", {"blockId": failed["id"]}, p["draftVersion"])
    assert retry.status_code == 200, retry.text
    assert authoring_jobs.tick()
    p = get(f"/intents/{ident}/previews/{pid}").json()
    assert p["status"] == "ready", p
    data = {"previewId": pid, "previewVersion": p["version"], "digest": p["digest"],
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*programs.programs()["physics-intro"]["requiredCapabilities"], "mastery.v1"]}
    assert post("/enrollments", {"editionId": pid, "teacherId": data["teacherId"],
                                "capabilities": data["capabilities"]}).status_code == 403
    first = post(f"/intents/{ident}/select", data, view["version"])
    second = post(f"/intents/{ident}/select", data, view["version"])
    assert first.status_code == second.status_code == 200
    assert first.json()["resourceId"] == second.json()["resourceId"]
    assert intents.tick_selection()
    assert not get("/catalog").json()["enrollments"]
    assert mastery.tick()
    assert intents.tick_selection()
    selected = get(f"/intents/{ident}/selection").json()
    assert selected["status"] == "active" and len(Provider.creates) == 1
    assert len(get("/catalog").json()["enrollments"]) == 1
    assert get("/operations/" + first.json()["key"]).json()["state"] == "confirmed"
    assert mastery.tick()
    eid = selected["enrollmentId"]
    card = get(f"/enrollments/{eid}/mastery").json()
    assert card["questionId"]
    help_response = post(f"/enrollments/{eid}/mastery/turn", {
        "generation": card["generation"], "actionId": card["actionId"],
        "questionId": card["questionId"], "purpose": "help", "text": "С чего начать?"
    }, card["version"])
    assert help_response.status_code == 200, help_response.text
    assert mastery.tick()
    after = get(f"/enrollments/{eid}/mastery").json()
    assert after["questionId"] == card["questionId"] and after["version"] == card["version"]
    explanation = after["messages"][-1]["id"]
    observed = post(f"/enrollments/{eid}/mastery/observe", {
        "generation": card["generation"], "actionId": card["actionId"], "deliveryId": uid(),
        "sequence": 0, "channel": "web", "kind": "shown", "fragmentId": explanation
    }, card["version"])
    assert observed.status_code == 200, observed.text
    answer = post(f"/enrollments/{eid}/mastery/turn", {
        "generation": card["generation"], "actionId": card["actionId"],
        "questionId": card["questionId"], "purpose": "answer", "text": "Дано",
        "baseRevision": 0
    }, card["version"])
    assert answer.status_code == 200, answer.text
    assert mastery.tick() and len(Provider.last_help) == 1


def test_personal_change_policy_and_schedule(library_lab, monkeypatch):  # noqa: F811
    """Published editions remain immutable while a consented personal path changes."""
    from psycopg.types.json import Jsonb

    from scripts.learning_lab import library
    from services.courses.engine.deeptutor import mastery as native
    from services.courses.http.auth import authorize
    from services.courses.learning import publication
    from services.courses.learning.library import Library

    class Provider(Native):
        maps: ClassVar[dict] = {}
        revisions: ClassVar[dict] = {}
        with_question: ClassVar[bool] = False

        def prepare(self, binding, topic):
            result = super().prepare(binding, topic)
            result["state"] = {"path_revision": 1, "map": [
                {"id": "module-" + o["id"], "client_ref": o["id"], "knowledge_points": [p]}
                for o, p in zip(topic["objectives"], result["state"]["map"][0]["knowledge_points"], strict=True)]}
            return result

        def revise(self, binding, *, session_ref, command_id, action, **kwargs):
            self.guard.check(binding, "revision")
            if action == "preview":
                receipt = {"preview_id": "preview-" + session_ref, "base_revision": kwargs["base_revision"],
                           "changes_digest": "a" * 64, "proposed_module_order": kwargs["module_order"],
                           "expires_at": 9999999999}
            else:
                order = self.revisions[session_ref, "preview"]["receipt"]["proposed_module_order"]
                receipt = {"preview_id": kwargs["preview_id"], "current_matches": True,
                           "applied_revision": kwargs["base_revision"] + 1,
                           "state": {"map": [{"id": m} for m in order]}}
            self.revisions[session_ref, action] = {"status": "confirmed", "receipt": receipt}
            raise TimeoutError("native receipt lost")

        def recover_revision(self, binding, *, session_ref, command_id):
            self.guard.check(binding, "revision")
            action = "preview" if (session_ref, "commit") not in self.revisions else "commit"
            return self.revisions[session_ref, action]

        def create(self, binding, topic):
            result = Study.create(self, binding, topic)
            self.maps[binding] = result["state"]
            return result

        def turn(self, binding, **kwargs):
            if self.with_question:
                state = deepcopy(self.maps[binding])
                answered = bool(kwargs.get("mastery_answer"))
                state["pending_question"] = {"question_id": "next" if answered else "first",
                                             "prompt": "Следующий вопрос" if answered else "Первый вопрос",
                                             "questions": []}
                state["attempts"] = [{"question_id": "first"}] if answered else []
                return {"status": "waiting_input", "state": state, "events": []}
            return {"status": "ready", "state": self.maps[binding], "events": []}

    monkeypatch.setattr(native, "MasteryAdapter", Provider)
    Native.calls = []
    Native.fail = None
    app = application()
    app.state.learning = programs
    client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/author")
    client.headers["x-csrf-token"] = login.json()["csrf"]

    def post(path, body, version=0):
        return client.post("/v2/courses" + path, json=body,
                           headers={"if-match": f'"{version}"', "idempotency-key": uid()})

    def get(path):
        return client.get("/v2/courses" + path)

    draft = post("/previews", {"course": "physics-intro",
                               "origin": {"kind": "template", "editionId": library_lab}}).json()
    assert authoring_jobs.tick()
    report = get("/previews/" + draft["resourceId"]).json()
    assert report["publishable"], report
    published = post("/publications", {"draftId": draft["resourceId"], "digest": report["digest"]},
                     report["version"])
    assert published.status_code == 200, published.text
    fixed = published.json()["resourceId"]
    with connect() as db:
        tenant = lab_actors()["author"]["tenant_id"]
        actor = authorize(db, "a", tenant, "author", 1)
        original = db.execute("SELECT manifest FROM learning_editions WHERE id=%s", (fixed,)).fetchone()[0]
        outline = db.execute("SELECT outline FROM learning_mastery_editions WHERE edition=%s",
                             (fixed,)).fetchone()[0]
    editions = []
    for name, policy, help_level, expected in (
            ("consent", "learner_consent", "clarify", 2),
            ("changed", "learner_consent", "none", 3),
            ("fixedchanged", "fixed", "none", 4)):
        m = deepcopy(original)
        m["edition"] += "-" + name
        m["outcomePolicy"] = policy
        m["steps"]["probe"]["help"] = help_level
        with library.client(os.environ, "courses", "learner") as reader:
            prepared = publication.prepare(m, Library(reader, programs.supports),
                families=programs.families(), capabilities=m["requiredCapabilities"])
        assert prepared.ready, prepared.gaps
        with connect() as db:
            edition = publication.publish(db, actor, prepared, expected=expected,
                fingerprint=prepared.fingerprint, content_digest=outline["outline_digest"])
            db.execute("""INSERT INTO learning_mastery_editions(app_id,tenant_id,edition,preview,outline)
                VALUES(%s,%s,%s,%s,%s)""",
                (*actor.scope, edition, draft["resourceId"], Jsonb(outline)))
        editions.append(edition)
    login = client.post("/lab/login/learner")
    client.headers["x-csrf-token"] = login.json()["csrf"]
    caps = [*original["requiredCapabilities"], "mastery.v1"]
    teacher = lab_actors()["teacher"]["subject_id"]
    enrollments = []
    for edition in (fixed, editions[0]):
        result = post("/enrollments", {"editionId": edition, "teacherId": teacher, "capabilities": caps})
        assert result.status_code == 200, result.text
        enrollments.append(result.json()["resourceId"])
        assert mastery.tick() and mastery.tick()
    for eid, allowed in zip(enrollments, (False, True), strict=True):
        with connect() as db:
            version = db.execute("SELECT version FROM learning_enrollments WHERE id=%s", (eid,)).fetchone()[0]
        if not allowed:
            denied = post(f"/enrollments/{eid}/changes", {
                "targetEditionId": editions[0], "reason": "Сменить политику."}, version)
            assert denied.status_code == 403, denied.text
        proposed = post(f"/enrollments/{eid}/changes", {
            "targetEditionId": editions[1] if allowed else editions[2], "reason": "Одно окно вместо двух.",
            "windows": [{"start": "2027-01-04T10:00:00+00:00", "minutes": 30}]}, version)
        assert proposed.status_code == 200, proposed.text
        change = proposed.json()["resourceId"]
        view = next(c for c in get(f"/enrollments/{eid}/changes").json()["changes"] if c["id"] == change)
        assert view["outcomesChanged"]
        assert any("дефицит" in line for line in view["after"])
        decision = post(f"/enrollments/{eid}/changes/{change}/decision",
                        {"decision": "accept", "digest": view["digest"]}, view["version"])
        assert decision.status_code == (200 if allowed else 403), decision.text
        if allowed:
            assert intents.tick_change()
            assert mastery.tick()
            assert intents.tick_change()
            assert mastery.tick()
            updated = next(c for c in get(f"/enrollments/{eid}/changes").json()["changes"] if c["id"] == change)
            assert updated["status"] == "applied", updated
            with connect() as db:
                row = db.execute("SELECT edition_id,generation FROM learning_enrollments WHERE id=%s", (eid,)).fetchone()
                assert row[0].startswith("personal-outcome-") and row[1] == 2

    from services.courses.learning import personal_revision

    eid = enrollments[0]
    Provider.with_question = True
    card = get(f"/enrollments/{eid}/mastery").json()
    started = post(f"/enrollments/{eid}/mastery/turn", {
        "generation": card["generation"], "actionId": card["actionId"], "purpose": "message", "text": "Начать"
    }, card["version"])
    assert started.status_code == 200, started.text
    assert mastery.tick()
    card = get(f"/enrollments/{eid}/mastery").json()
    assert card["questionId"]
    goals = [{"id": k, "prerequisite_ids": g["prerequisites"]} for k, g in original["goals"].items()]
    order = [o["id"] for o in authoring_jobs.order(goals)]
    with connect() as db:
        version = db.execute("SELECT version FROM learning_enrollments WHERE id=%s", (eid,)).fetchone()[0]
    response = post(f"/enrollments/{eid}/changes", {"order": order, "reason": "Изменить порядок."}, version)
    assert response.status_code == 200, response.text
    change = response.json()["resourceId"]
    assert personal_revision.tick() and personal_revision.tick() and personal_revision.tick()
    with connect() as db:
        assert db.execute("SELECT revision_phase FROM learning_outcome_changes WHERE id=%s", (change,)).fetchone()[0] == "preview_sent"
        db.execute("UPDATE learning_outcome_changes SET expires=now() WHERE id=%s", (change,))
    assert personal_revision.tick()
    view = next(c for c in get(f"/enrollments/{eid}/changes").json()["changes"] if c["id"] == change)
    assert view["status"] == "proposed"
    decision = post(f"/enrollments/{eid}/changes/{change}/decision",
                    {"decision": "accept", "digest": view["digest"]}, view["version"])
    assert decision.status_code == 200, decision.text
    assert personal_revision.tick()
    with connect() as db:
        assert db.execute("SELECT revision_phase FROM learning_outcome_changes WHERE id=%s", (change,)).fetchone()[0] == "commit_sent"
        db.execute("UPDATE learning_outcome_changes SET expires=now() WHERE id=%s", (change,))
    assert personal_revision.tick()
    assert not intents.tick_change()  # The open question remains answerable.
    answer = post(f"/enrollments/{eid}/mastery/turn", {
        "generation": card["generation"], "actionId": card["actionId"], "questionId": card["questionId"],
        "purpose": "answer", "text": "Ответ", "baseRevision": 0
    }, card["version"])
    assert answer.status_code == 200, answer.text
    assert mastery.tick()
    held = get(f"/enrollments/{eid}/mastery").json()
    assert held["status"] == "pending" and held["questionId"] is None
    assert intents.tick_change() and mastery.tick() and intents.tick_change()
    view = next(c for c in get(f"/enrollments/{eid}/changes").json()["changes"] if c["id"] == change)
    assert view["status"] == "applied", view
