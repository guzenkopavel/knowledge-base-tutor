"""Opt-in F6 change with the real tutor. Coordinate the model slot first."""

import os

import pytest
from fastapi.testclient import TestClient

from scripts.learning_lab import f6_changes, library, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.web import application
from services.courses.engine.deeptutor import mastery as native
from services.courses.http.auth import authorize
from services.courses.learning import intents, mastery, publication
from services.courses.learning.library import Library
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401
from services.courses.tests.test_mastery_binding import post


@pytest.mark.skipif(os.getenv("COURSES_LIVE_F6_CHANGES") != "1",
                    reason="Requires a coordinated local model slot")
def test_live_f6_flexible_change(library_lab, monkeypatch):  # noqa: F811
    monkeypatch.setenv("COURSES_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("COURSES_LESSON_TOOLS", "1")
    manifests = list(f6_changes.editions()[:2])
    f6_changes.install_resources(manifests)
    editions = []
    with library.client(os.environ, "courses", "learner") as reader:
        for index, manifest in enumerate(manifests):
            preview = publication.prepare(manifest, Library(reader, programs.supports),
                families=programs.families(), capabilities=manifest["requiredCapabilities"])
            assert preview.ready, preview.gaps
            with connect() as db:
                actor = authorize(db, "a", lab_actors()["author"]["tenant_id"], "author", 1)
                editions.append(publication.publish(db, actor, preview, expected=index,
                    fingerprint=preview.fingerprint, mastery_executor=True))

    client = TestClient(application(), base_url=os.environ["COURSES_ORIGIN"])
    client.headers["origin"] = os.environ["COURSES_ORIGIN"]
    login = client.post("/lab/login/learner")
    login.raise_for_status()
    client.headers["x-csrf-token"] = login.json()["csrf"]
    try:
        response = post(client, "/enrollments", {"editionId": editions[0],
            "teacherId": lab_actors()["teacher"]["subject_id"],
            "capabilities": [*manifests[0]["requiredCapabilities"], "mastery.v1"]})
        response.raise_for_status()
        eid = response.json()["resourceId"]
        assert mastery.tick() and mastery.tick()
        path = f"/enrollments/{eid}"
        view = client.get("/v2/courses" + path + "/mastery").json()
        assert view["status"] in {"ready", "waiting_input"}, view["status"]
        version = client.get("/v2/courses" + path + "/changes").json()
        with connect() as db:
            enrollment_version = db.execute("SELECT version FROM learning_enrollments WHERE id=%s",
                                            (eid,)).fetchone()[0]
        assert any(c["id"] == editions[1] for c in version["candidates"])

        def propose():
            r = post(client, path + "/changes", {"targetEditionId": editions[1],
                "addVisualGoals": ["read"], "reason": "Добавить чтение графика.",
                "windows": [{"start": "2027-01-04T10:00:00+00:00", "minutes": 30}],
                "languages": {"explanation": "ru", "answer": "ru", "reading": ["ru", "en"],
                              "audio": ["ru"]}}, enrollment_version)
            r.raise_for_status()
            return next(c for c in client.get("/v2/courses" + path + "/changes").json()["changes"]
                        if c["id"] == r.json()["resourceId"])

        change = propose()
        assert change["outcomesChanged"]
        def decide(c, decision, key=None):
            return post(client, path + "/changes/" + c["id"] + "/decision",
                        {"decision": decision, "digest": c["digest"]}, c["version"], key)

        assert decide(change, "keep").status_code == 200
        change = propose()
        key = uid()
        accepted = decide(change, "accept", key)
        assert accepted.status_code == 200, accepted.text
        assert decide(change, "accept", key).json() == accepted.json()
        # An open teacher action can defer application. Never submit or close it
        # on the learner's behalf just to make the test pass.
        closed = False
        for _ in range(6):
            changed = intents.tick_change()
            with connect() as db:
                status = db.execute("SELECT status FROM learning_outcome_changes WHERE id=%s",
                                    (change["id"],)).fetchone()[0]
            if status == "applied":
                break
            if not changed:
                if closed:
                    break
                meeting_path = path + "/mastery/meeting"
                meeting = client.get("/v2/courses" + meeting_path).json()
                close = post(client, meeting_path + "/close",
                    {"generation": meeting["generation"], "meetingId": meeting["id"]},
                    meeting["revision"])
                close.raise_for_status()
                closed = True
            else:
                mastery.tick()
        assert status == "applied", f"Change remains {status}; finish the open work before applying"
        with connect() as db:
            edition = db.execute("SELECT edition_id FROM learning_enrollments WHERE id=%s", (eid,)).fetchone()[0]
            assert edition.startswith("personal-outcome-")
    finally:
        # Only runtimes owned by this isolated pytest process are closed.
        for key in list(native._LIVE):
            native._close(key)
