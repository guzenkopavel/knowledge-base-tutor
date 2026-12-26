"""A-17 admission and presentation on real isolated Library and Courses storage.

The teacher's choice is scripted here. The local-model probe is separate.
"""
# ruff: noqa: F811
import os

import pytest
from psycopg.types.json import Jsonb

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.engine.deeptutor.mastery_gateway import _assessment_material
from services.courses.http.auth import authorize
from services.courses.learning import lesson_presentations as presentations
from services.courses.learning import mastery, mastery_guard, publication, session
from services.courses.learning.library import Library
from services.courses.storage import connect
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_appsec_a17_scoped_assessment_and_presentation(library_lab, monkeypatch):
    manifest = programs.mastery_programs()["mobile-appsec"]
    with library.client(os.environ, "editor") as editor:
        library.install(editor, [manifest], programs.materials())
    with library.client(os.environ, "courses", "learner") as reader:
        prepared = publication.prepare(manifest, Library(reader, programs.supports),
            families=programs.families(), capabilities=manifest["requiredCapabilities"])
    assert prepared.ready, prepared.gaps
    names = lab_actors()
    with connect() as db:
        author = authorize(db, names["author"]["app_id"], names["author"]["tenant_id"], "author", 1)
        edition = publication.publish(db, author, prepared, expected=0, fingerprint=prepared.fingerprint)
        learner = authorize(db, names["learner"]["app_id"], names["learner"]["tenant_id"],
                            names["learner"]["subject_id"], 1)
        monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
        e = session.enrollment(db, learner, edition, names["teacher"]["subject_id"],
                               [*manifest["requiredCapabilities"], "mastery.v1"])
        _, b = mastery.binding(db, learner, e["id"])
        job = mastery.claim(db)
    grants = mastery_guard._collect(learner, manifest)

    class Teacher:
        def create(self, _binding, topic):
            ids = {o["id"]: o["id"] + "-point" for o in topic["objectives"]}
            self.state = {"map": [{"id": o["id"] + "-module", "client_ref": o["id"],
                "knowledge_points": [{"id": ids[o["id"]], "client_ref": o["id"],
                    "prerequisite_ids": [ids[k] for k in o.get("prerequisite_ids", [])],
                    "source_refs": o.get("source_refs", []),
                    "required_visual_tasks": o.get("required_visual_tasks", [])}]}
                for o in topic["objectives"]], "active_module_id": "privacy-module", "attempts": []}
            return {"status": "ready", "state": self.state, "events": []}

        def turn(self, _binding, **_kwargs):
            return {"status": "ready", "state": self.state, "events": []}

    with connect() as db:
        db.execute("""INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
            VALUES(%s,'fixture',%s,1000,false,true)""",
            (b["id"], Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants])))
    teacher = Teacher()
    assert mastery.run(job, provider=teacher)
    with connect() as db:
        start = mastery.claim(db)
    assert mastery.run(start, provider=teacher)
    with connect() as db:
        _, b = mastery.binding(db, learner, e["id"])
        mastery.turn(db, learner, e["id"], b["action_version"], "diagnostic", {
            "generation": b["generation"], "purpose": "diagnostic", "text": "",
            "actionId": b["public_state"].get("actionId"), "questionId": None,
            "answers": {}, "baseRevision": 0, "toolCapabilities": sorted(presentations.CAPABILITIES)})
        command = mastery.claim(db)
    args = (b["id"], command["id"], command["lease"])
    options = presentations.native(*args, "options", {})
    choice = next(o for o in options["options"] if o["mode"] == "assessment")
    assert choice["operation"] == "appsec.timeline@1"
    issued = presentations.native(*args, "present", {"contextVersion": options["contextVersion"],
        "requestKey": choice["requestKey"], "optionId": choice["id"], "operation": choice["operation"]})
    from types import SimpleNamespace

    server = SimpleNamespace(lesson_binding=b["id"], lesson_refs={"view1": {
        "nativeId": issued["id"], "type": "object", "mode": "assessment"}},
        lesson_guard=SimpleNamespace(check=lambda *_: None,
            lesson_tools=lambda _, operation, data: presentations.native(*args, operation, data)))
    material = _assessment_material(server, "view1")
    assert material["kind"] == "case.events"
    assert len(material["data"]["events"]) == 5
    assert {f["id"] for f in material["fields"]} == set(manifest["steps"]["proposal"]["criteria"])
    revision = presentations.native(*args, "assessment_question", {"goal": "privacy"})["revision"]
    assert presentations.native(*args, "question", {"presentationId": issued["id"],
        "goal": "privacy", "revision": revision})["status"] == "queued"
    with pytest.raises(Failure):
        presentations.native(*args, "question", {"presentationId": issued["id"], "goal": "privacy"})
    with pytest.raises(Failure):
        presentations.native(*args, "question", {"presentationId": issued["id"],
            "goal": "privacy", "revision": revision + 1})
