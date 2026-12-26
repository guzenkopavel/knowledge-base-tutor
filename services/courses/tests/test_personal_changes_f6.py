"""Published F6 and AppSec changes through HTTP, with a deterministic tutor."""
import os
from typing import ClassVar

from fastapi.testclient import TestClient

from scripts.learning_lab import f6_changes, library, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.courses.engine.deeptutor import mastery as native
from services.courses.http.auth import authorize
from services.courses.learning import intents, mastery, personal_revision, publication
from services.courses.learning.library import Library
from services.courses.storage import connect, uid

from .test_mastery_authoring import Study, library_lab  # noqa: F401


class QuietTutor(Study):
    states: ClassVar[dict] = {}
    revisions: ClassVar[dict] = {}

    def create(self, binding, topic):
        result = super().create(binding, topic)
        self.states[binding] = result["state"]
        return result

    def turn(self, binding, **kwargs):
        return {"status": "ready", "state": self.states[binding], "events": []}

    def prepare(self, binding, topic):
        state = super().create(binding, topic)["state"]
        state["path_revision"] = 1
        return {"status": "ready", "authoring": {"status": "complete"}, "state": state}

    def revise(self, binding, *, session_ref, command_id, action, **kwargs):
        self.guard.check(binding, "revision")
        if action == "preview":
            receipt = {"preview_id": "preview-" + session_ref, "base_revision": kwargs["base_revision"],
                       "changes_digest": "a" * 64, "proposed_module_order": kwargs["module_order"],
                       "expires_at": 9999999999}
            self.revisions[session_ref] = receipt
        else:
            order = self.revisions[session_ref]["proposed_module_order"]
            receipt = {"preview_id": kwargs["preview_id"], "current_matches": True,
                       "applied_revision": kwargs["base_revision"] + 1,
                       "state": {"map": [{"id": m} for m in order]}}
        return {"status": "confirmed", "receipt": receipt}


def test_f6_and_appsec_personal_changes(library_lab, monkeypatch):  # noqa: F811
    monkeypatch.setattr(native, "MasteryAdapter", QuietTutor)
    manifests = f6_changes.acceptance_manifests()
    print("F6 and AppSec fixture installation", flush=True)
    f6_changes.install_resources(manifests)
    print("F6 and AppSec publication", flush=True)
    ids = []
    versions = {}
    with library.client(os.environ, "courses", "learner") as reader:
        for m in manifests:
            prepared = publication.prepare(m, Library(reader, programs.supports),
                families=programs.families(), capabilities=m["requiredCapabilities"])
            assert prepared.ready, prepared.gaps
            with connect() as db:
                actor = authorize(db, "a", lab_actors()["author"]["tenant_id"], "author", 1)
                version = versions.get(m["course"], 0)
                ids.append(publication.publish(db, actor, prepared, expected=version,
                    fingerprint=prepared.fingerprint, mastery_executor=True))
                versions[m["course"]] = version + 1

    client = TestClient(application(), base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    client.headers["x-csrf-token"] = login.json()["csrf"]

    def post(path, body, version=0, key=None):
        return client.post("/v2/courses" + path, json=body, headers={
            "if-match": chr(34) + str(version) + chr(34), "idempotency-key": key or uid()})

    def get(path):
        return client.get("/v2/courses" + path).json()

    def enroll(index):
        m = manifests[index]
        r = post("/enrollments", {"editionId": ids[index],
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*m["requiredCapabilities"], "mastery.v1"]})
        assert r.status_code == 200, r.text
        assert mastery.tick() and mastery.tick()
        return r.json()["resourceId"]

    def propose(eid, body):
        with connect() as db:
            version = db.execute("SELECT version FROM learning_enrollments WHERE id=%s", (eid,)).fetchone()[0]
        r = post(f"/enrollments/{eid}/changes", body, version)
        assert r.status_code == 200, r.text
        return next(c for c in get(f"/enrollments/{eid}/changes")["changes"]
                    if c["id"] == r.json()["resourceId"])

    def decide(eid, change, decision, key=None):
        return post(f"/enrollments/{eid}/changes/{change['id']}/decision",
                    {"decision": decision, "digest": change["digest"]}, change["version"], key)

    flexible = enroll(0)
    print("F6 and AppSec HTTP changes", flush=True)
    other = enroll(0)
    fixed = enroll(3)
    app = enroll(6)
    fixed_app = enroll(8)

    # Fixed programmes may add an optional graph explanation without
    # changing the independent checks. A new mandatory goal is denied.
    support = propose(fixed, {"targetEditionId": ids[5], "reason": "Показать график."})
    assert not support["outcomesChanged"]
    denied = propose(fixed, {"targetEditionId": ids[4], "addVisualGoals": ["read"],
                             "reason": "Добавить обязательное чтение графика."})
    assert denied["outcomesChanged"]
    assert decide(fixed, denied, "accept").status_code == 403
    assert decide(fixed, support, "keep").status_code == 200
    support = propose(fixed, {"targetEditionId": ids[5], "reason": "Добавить график как пояснение."})
    assert decide(fixed, support, "accept").status_code == 200
    assert intents.tick_change() and mastery.tick() and intents.tick_change() and mastery.tick()
    with connect() as db:
        manifest = db.execute("""SELECT d.manifest FROM learning_enrollments e
            JOIN learning_previews d ON d.id=e.edition_id WHERE e.id=%s""", (fixed,)).fetchone()[0]
        assert set(manifest["goals"]) == set(manifests[3]["goals"])
        assert manifest["steps"]["graph-support"]["view"] == "graph"

    for eid, target in ((fixed_app, ids[9]),):
        candidates = get(f"/enrollments/{eid}/changes")["candidates"]
        candidate = next(c for c in candidates if c["id"] == target)
        change = propose(eid, {"targetEditionId": target, "reason": "Заменить результат проверки.",
                               "removeGoals": [g["id"] for g in candidate["removedGoals"]]})
        assert change["outcomesChanged"]
        assert decide(eid, change, "accept").status_code == 403

    candidate = next(c for c in get(f"/enrollments/{app}/changes")["candidates"] if c["id"] == ids[7])
    # The replacement changes the criterion of the existing privacy goal.
    change = propose(app, {"targetEditionId": ids[7], "reason": "Заменить результат проверки.",
                           "removeGoals": [g["id"] for g in candidate["removedGoals"]]})
    assert decide(app, change, "accept").status_code == 200
    assert intents.tick_change() and mastery.tick() and intents.tick_change() and mastery.tick()
    with connect() as db:
        row = db.execute("""SELECT d.manifest FROM learning_enrollments e JOIN learning_previews d
            ON d.id=e.edition_id WHERE e.id=%s""", (app,)).fetchone()[0]
        assert row["goals"]["privacy"]["criteria"] == ["notification-visibility"]

    change = propose(flexible, {"targetEditionId": ids[1], "addVisualGoals": ["read"],
                                "reason": "Добавить чтение графика."})
    assert change["outcomesChanged"] and change["status"] == "proposed"
    assert decide(flexible, change, "keep").status_code == 200
    change = propose(flexible, {"targetEditionId": ids[1], "addVisualGoals": ["read"],
                                "reason": "Добавить чтение графика.",
                                "windows": [{"start": "2027-01-04T10:00:00+00:00", "minutes": 30}],
                                "languages": {"explanation": "ru", "answer": "ru",
                                              "reading": ["ru", "en"], "audio": ["ru"]}})
    assert any("дефицит" in line for line in change["after"])
    # A stale digest cannot approve a new proposal.
    assert decide(flexible, {**change, "digest": "0" * 64}, "accept").status_code == 409
    key = uid()
    accepted = decide(flexible, change, "accept", key)
    assert accepted.status_code == 200, accepted.text
    assert decide(flexible, change, "accept", key).json() == accepted.json()
    assert intents.tick_change()
    assert mastery.tick()
    assert intents.tick_change()
    assert mastery.tick()
    updated = next(c for c in get(f"/enrollments/{flexible}/changes")["changes"] if c["id"] == change["id"])
    assert updated["status"] == "applied", updated
    with connect() as db:
        rows = dict(db.execute("SELECT id,edition_id FROM learning_enrollments WHERE id IN (%s,%s)",
                               (flexible, other)).fetchall())
        assert rows[flexible].startswith("personal-outcome-")
        assert rows[other] == ids[0]

    # Both policies permit a valid reorder without removing any requirement.
    for eid, order in ((fixed, ["measure", "observe", "journey"]),
                       (fixed_app, ["privacy", "retain", "dispatch"]),
                       (app, ["privacy", "retain", "dispatch"])):
        change = propose(eid, {"order": order, "reason": "Изменить порядок тем."})
        assert change["status"] == "preparing" and not change["outcomesChanged"]
        assert personal_revision.tick() and personal_revision.tick() and personal_revision.tick()
        change = next(c for c in get(f"/enrollments/{eid}/changes")["changes"] if c["id"] == change["id"])
        assert change["status"] == "proposed", change
        accepted = decide(eid, change, "accept")
        assert accepted.status_code == 200, accepted.text
        assert personal_revision.tick()
        assert intents.tick_change() and mastery.tick() and intents.tick_change() and mastery.tick()
        change = next(c for c in get(f"/enrollments/{eid}/changes")["changes"] if c["id"] == change["id"])
        assert change["status"] == "applied", change
        with connect() as db:
            outline = db.execute("""SELECT p.outline FROM learning_personal_editions p
                JOIN learning_enrollments e ON e.edition_id=p.id WHERE e.id=%s""", (eid,)).fetchone()[0]
            assert outline["personal_order"] == order
