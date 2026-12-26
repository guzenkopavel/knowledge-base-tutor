"""AC-123 on a separately published G9 task and a fresh independent case.

The native completion signal is supplied by the fixture. The Library, work,
review queue, evidence ledger and meeting lifecycle are real.
"""

# ruff: noqa: F811
import os

from psycopg.types.json import Jsonb

from scripts.learning_lab import g9_review, library, programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.http.auth import authorize
from services.courses.learning import (
    lesson_assessment,
    lesson_meeting,
    lesson_presentations,
    mastery,
    meeting_review,
    progress,
    publication,
    session,
    work,
)
from services.courses.learning.library import Library
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_g9_missing_unit_then_fresh_independent_work(library_lab, monkeypatch):
    manifest = g9_review.edition()
    with library.client(os.environ, "editor") as editor:
        library.install(editor, [manifest], [*programs.materials(), g9_review.document()])
    with library.client(os.environ, "courses", "learner") as reader:
        prepared = publication.prepare(manifest, Library(reader, g9_review.supports),
            families=g9_review.families(), capabilities=manifest["requiredCapabilities"])
    assert prepared.ready, prepared.gaps
    actors = lab_actors()
    with connect() as db:
        author = authorize(db, actors["author"]["app_id"], actors["author"]["tenant_id"], "author", 1)
        edition = publication.publish(db, author, prepared, expected=0, fingerprint=prepared.fingerprint,
                                      mastery_executor=True)
        monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
        learner = authorize(db, actors["learner"]["app_id"], actors["learner"]["tenant_id"],
                            actors["learner"]["subject_id"], 1)
        e = session.enrollment(db, learner, edition, actors["teacher"]["subject_id"],
                               [*manifest["requiredCapabilities"], "mastery.v1"])

    def submit(step_id, placement_id, answers, family, native_correct):
        step = manifest["steps"][step_id]
        criteria = {k: manifest["criteria"][k]["criterion"]["revision"] for k in step["criteria"]}
        with connect() as db:
            enrollment = work.owner(db, learner, e["id"])
            binding = enrollment["state"]["mastery"]
            attempt = work.begin(db, enrollment, step=step_id, variant=step["variant"]["id"],
                revision=1, family=family, mode="assessment", subject=step["type"],
                evaluation_ref=placement_id, criteria=criteria, context={"binding": binding,
                    "goal": "average", "reviewStep": step_id, "eligibleCriteria": sorted(criteria),
                    "method": step["method"], "view": step["view"], "recommended": step["placements"],
                    "nativePointId": "average-point"})
            db.execute("""INSERT INTO learning_presentations(attempt,placement,teacher,method,resource,
                family,assistance) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
                (attempt, placement_id, actors["teacher"]["subject_id"], Jsonb(step["method"]),
                 Jsonb(manifest["placements"][placement_id]["resource"]), family, []))
            _, revision = work.save(db, work.active(db, enrollment, attempt), {
                "baseRevision": 0, "parts": {"criterion:" + k: v for k, v in answers.items()},
                "attachments": [], "input": "text", "confirmed": True, "acceptedEditIds": []})
            operation, submission = uid(), uid()
            mastery._store_receipt(db, learner, uid(), uid(), operation, enrollment["version"],
                                   "confirmed", e["id"])
            conditions = {"meetingId": enrollment["state"]["meeting"], "generation": enrollment["generation"],
                "editionId": edition, "accountRevision": learner.revision, "binding": binding,
                "goal": "average", "questionId": "question", "criterionParts": {k: "criterion:" + k for k in criteria},
                "nativeVerdict": {"binding": binding, "generation": enrollment["generation"],
                    "attemptId": attempt, "workRevision": revision, "submissionId": submission,
                    "questionId": "question", "pointId": "average-point", "correct": native_correct}}
            db.execute("INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions) VALUES(%s,%s,%s,%s,%s)",
                       (submission, attempt, revision, operation, Jsonb(conditions)))
            # The native submission boundary closes the original attempt.
            db.execute("UPDATE learning_attempts SET closed=true WHERE id=%s", (attempt,))
            meeting = enrollment["state"]["meeting"]
            lesson_meeting.close(db, learner, e["id"], enrollment["version"], uid(),
                                 {"generation": enrollment["generation"], "meetingId": meeting})
        assert meeting_review.tick()
        with connect() as db:
            reviewed = meeting_review.view(db, learner, e["id"], meeting)
            result = next(s for s in reviewed["submissions"] if s["submissionId"] == submission)
            current = work.owner(db, learner, e["id"])
            lesson_meeting.resume(db, learner, e["id"], current["version"], uid(),
                                 {"generation": current["generation"], "meetingId": meeting})
        return {c["criterionId"]: c for c in result["criteria"]}

    first = submit("transfer", "transfer-prompt", {"stop": "2 до 3 с", "distance": "14 м",
        "displacement": "-6 м", "velocity": "2; 0; -2,5 м/с", "mean-speed": "2",
        "justification": "Δx/Δt"}, "G9", True)
    assert first["mean-speed"]["status"] == "uncertain" and first["mean-speed"]["unitRequired"]
    assert all(v["status"] == "confirmed" for k, v in first.items() if k != "mean-speed")
    with connect() as db:
        guidance = meeting_review.guidance(db, learner, e["id"])
        assert next(c for c in guidance["openCriteria"] if c["criterionId"] == "mean-speed")["reasonCode"] == "missing_unit"
        assert "distance" in guidance["confirmedCriteria"]
        assert not lesson_assessment.fresh_candidate(db, learner, manifest["placements"]["transfer-prompt"])
        assert lesson_assessment.fresh_candidate(db, learner, manifest["placements"]["recheck-prompt"])
        goals = lesson_assessment.diagnostic_goals(db, learner, manifest,
            {"active_module_id": "average", "map": [{"id": "average", "client_ref": "average"}]},
            lesson_presentations.CAPABILITIES, guidance)
        assert any(g["goalId"] == "average" for g in goals)
    second = submit("recheck", "recheck-prompt", {"stop": "2 до 3 с", "distance": "11 м",
        "displacement": "3 м", "velocity": "-2; 0; 3,5 м/с", "mean-speed": "2,2 м/с",
        "justification": "Δx/Δt"}, "F4", True)
    assert all(v["status"] == "confirmed" for v in second.values())
    assert not meeting_review.tick()
    with connect() as db:
        course = next(c for c in progress.report(db, learner)["courses"] if c["enrollmentId"] == e["id"])
        skills = {s["criterionId"]: s for g in course["goals"] for s in g["criteria"]}
        assert all(s["confirmed"] for s in skills.values())
        assert db.execute("SELECT count(*) FROM learning_submissions s JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s",
                          (e["id"],)).fetchone()[0] == 2
