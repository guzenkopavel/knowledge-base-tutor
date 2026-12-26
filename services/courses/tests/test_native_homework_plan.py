"""A native submission remains waiting until its own criterion review completes."""
# ruff: noqa: F811
import os
from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.http.auth import authorize
from services.courses.learning import (
    lesson_meeting,
    mastery,
    mastery_guard,
    meeting_review,
    plan,
    publication,
    session,
    work,
)
from services.courses.learning import lesson_presentations as presentations
from services.courses.learning.library import Library
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_native_homework_plan_after_review(library_lab, monkeypatch):
    manifest = programs.mastery_programs()["mobile-appsec"]
    docs = {d["objectId"]: d for d in programs.materials()}
    ids = {p[k]["objectId"] for p in manifest["placements"].values() for k in ("resource", "knowledge")}
    ids.update(k for k, d in docs.items() if d["kind"] in {"source", "concept", "knowledge"})
    while True:
        expanded = ids | {r["objectId"] for key in ids for r in docs[key].get("dependencies", [])}
        if expanded == ids:
            break
        ids = expanded
    with library.client(os.environ, "editor") as editor:
        library.install(editor, [manifest], [d for k, d in docs.items() if k in ids])
    with library.client(os.environ, "courses", "learner") as reader:
        prepared = publication.prepare(manifest, Library(reader, programs.supports),
            families=programs.families(), capabilities=manifest["requiredCapabilities"])
    assert prepared.ready, prepared.gaps
    names = lab_actors()
    with connect() as db:
        author = authorize(db, names["author"]["app_id"], names["author"]["tenant_id"], "author", 1)
        edition = publication.publish(db, author, prepared, expected=0, fingerprint=prepared.fingerprint)
        actor = authorize(db, names["learner"]["app_id"], names["learner"]["tenant_id"],
                          names["learner"]["subject_id"], 1)
        monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
        e = session.enrollment(db, actor, edition, names["teacher"]["subject_id"],
                               [*manifest["requiredCapabilities"], "mastery.v1"])
        _, binding = mastery.binding(db, actor, e["id"])
        create = mastery.claim(db)
    grants = mastery_guard._collect(actor, manifest)

    class Teacher:
        job = None
        state = None

        def create(self, _binding, topic):
            points = {o["id"]: o["id"] + "-point" for o in topic["objectives"]}
            self.state = {"map": [{"id": o["id"] + "-module", "client_ref": o["id"],
                "knowledge_points": [{"id": points[o["id"]], "client_ref": o["id"],
                    "prerequisite_ids": [points[k] for k in o.get("prerequisite_ids", [])],
                    "source_refs": o.get("source_refs", []),
                    "required_visual_tasks": o.get("required_visual_tasks", [])}]}
                for o in topic["objectives"]], "active_module_id": "dispatch-module",
                "active_point_id": points["dispatch"], "attempts": []}
            return {"status": "ready", "state": self.state, "events": []}

        def turn(self, _binding, **kwargs):
            answer = kwargs.get("mastery_answer")
            if answer and answer.get("question_id") == "assessment-question":
                self.state["attempts"].append({"question_id": "assessment-question"})
                self.state["pending_question"] = None
            elif answer:
                choices = presentations.native(binding["id"], self.job["id"], self.job["lease"],
                                               "options", {"goal": "Проверить отправку"})
                option = next(o for o in choices["options"] if o["mode"] == "assessment")
                issued = presentations.native(binding["id"], self.job["id"], self.job["lease"], "present", {
                    "contextVersion": choices["contextVersion"], "requestKey": option["requestKey"],
                    "optionId": option["id"], "operation": option["operation"]})
                self.state["attempts"] = [{"question_id": "training-question"}]
                self.state["pending_question"] = {"question_id": "assessment-question",
                    "presentation_id": issued["id"], "prompt": "Защити правило отправки."}
            else:
                self.state["pending_question"] = {"question_id": "training-question",
                                                  "prompt": "Что нужно сохранить?"}
            return {"status": "waiting_input", "state": self.state, "events": []}

    with connect() as db:
        db.execute("""INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
            VALUES(%s,'fixture',%s,1000,false,true)""",
            (binding["id"], Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants])))
    teacher = Teacher()
    assert mastery.run(create, provider=teacher)
    with connect() as db:
        teacher.job = mastery.claim(db)
    assert mastery.run(teacher.job, provider=teacher)
    with connect() as db:
        _, b = mastery.binding(db, actor, e["id"])
        assert b["status"] in {"ready", "waiting_input"}, db.execute(
            "SELECT status,payload FROM learning_mastery_commands WHERE id=%s", (teacher.job["id"],)
        ).fetchone()
        p = b["public_state"]
        mastery.turn(db, actor, e["id"], b["action_version"], "training-answer", {
            "generation": b["generation"], "purpose": "answer", "text": "Сохранить документ",
            "answers": {}, "actionId": p["actionId"], "questionId": p["questionId"],
            "baseRevision": 0, "toolCapabilities": sorted(presentations.CAPABILITIES)})
        teacher.job = mastery.claim(db)
    assert mastery.run(teacher.job, provider=teacher)
    with connect() as db:
        _, b = mastery.binding(db, actor, e["id"])
        p = b["public_state"]
        shown = presentations.view(db, actor, e["id"])[0]
        presentations.observe(db, actor, e["id"], b["action_version"], {
            "generation": b["generation"], "actionId": p["actionId"],
            "presentationId": shown["id"], "presentationVersion": shown["version"],
            "revision": shown["revision"], "sequence": shown["nextSequence"],
            "toolCapabilities": sorted(presentations.CAPABILITIES),
            "receipt": {"kind": "shown", "parts": shown["requiredParts"],
                        "address": shown["control"]["address"]},
        })
        mastery.turn(db, actor, e["id"], b["action_version"], "assessment-answer", {
            "generation": b["generation"], "purpose": "answer", "text": "",
            "criterionAnswers": {"authorship": "Не знаю"}, "answers": {},
            "actionId": p["actionId"], "questionId": p["questionId"],
            "baseRevision": 0, "toolCapabilities": sorted(presentations.CAPABILITIES)})
        teacher.job = mastery.claim(db)
    assert mastery.run(teacher.job, provider=teacher)
    with connect() as db:
        tasks = list(plan._tasks(db, actor, programs.seed()["schedule"], datetime.now(UTC)))
        worksheet = next(t for t in tasks if t["id"] == "worksheet-" + e["id"])
        assert worksheet["state"] == "waiting" and worksheet["submissionId"]
        current = work.owner(db, actor, e["id"])
        lesson_meeting.close(db, actor, e["id"], current["version"], uid(),
            {"generation": current["generation"], "meetingId": current["state"]["meeting"]})
    # Training and assessment can each enqueue a review for this meeting.
    for _ in range(5):
        if not meeting_review.tick():
            break
    with connect() as db:
        tasks = list(plan._tasks(db, actor, programs.seed()["schedule"], datetime.now(UTC)))
        worksheet = next(t for t in tasks if t["id"] == "worksheet-" + e["id"])
        assert worksheet["state"] == "correction" and worksheet["submissionId"]
        assert db.execute("""SELECT count(*) FROM learning_submissions s JOIN learning_attempts a
            ON a.id=s.attempt WHERE a.enrollment=%s AND a.step='homework'""", (e["id"],)).fetchone()[0] == 1
