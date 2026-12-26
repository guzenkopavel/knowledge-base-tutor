"""AC-52 through the independent evaluator and real published Library editions."""

# ruff: noqa: F811
import os
from copy import deepcopy

from psycopg.types.json import Jsonb

from scripts.learning_lab import dt4_programs, library, programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import (
    lesson_meeting,
    mastery,
    meeting_review,
    motion,
    publication,
    reviews,
    session,
    work,
)
from services.courses.learning.library import Library
from services.courses.learning.tool_sources import ASSESSMENT_FAMILIES
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_native_disagreement_preserves_calculation_and_issued_units(library_lab, monkeypatch):
    manifests = [m for m in dt4_programs.editions() if "physics-9-new-F" in m["edition"]]
    with library.client(os.environ, "editor") as editor:
        library.install(editor, manifests, programs.materials() + dt4_programs.extra_docs())
    for index, manifest in enumerate(manifests):
        with library.client(os.environ, "courses", "learner") as reader:
            prepared = publication.prepare(manifest, Library(reader, dt4_programs.supports),
                families=dt4_programs.families(), capabilities=manifest["requiredCapabilities"])
        assert prepared.ready, prepared.gaps
        with connect() as db:
            actors = lab_actors()
            author = authorize(db, *[actors["author"][k] for k in ("app_id", "tenant_id", "subject_id")], 1)
            edition = publication.publish(db, author, prepared, expected=index,
                                          fingerprint=prepared.fingerprint)
            monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
            learner = authorize(db, *[actors["learner"][k] for k in ("app_id", "tenant_id", "subject_id")], 1)
            enrollment = session.enrollment(db, learner, edition, actors["teacher"]["subject_id"],
                                           [*manifest["requiredCapabilities"], "mastery.v1"])
        step = manifest["steps"]["diagnostic"]
        criteria = {k: manifest["criteria"][k]["criterion"]["revision"] for k in step["criteria"]}
        attempt, submission, operation = uid(), uid(), uid()
        binding = enrollment["state"]["mastery"]
        generation = enrollment["generation"]
        condition = {"binding": binding, "generation": generation, "questionId": "question",
                     "goal": "read", "uncertainAssistance": ["justification"],
                     "teacher": actors["teacher"]["subject_id"],
                     "criterionParts": {k: "criterion:" + k for k in criteria},
                     "nativeVerdict": {"binding": binding, "generation": generation, "attemptId": attempt,
                         "workRevision": 1, "submissionId": submission, "questionId": "question",
                         "pointId": "point", "correct": "new-F4" not in manifest["edition"],
                         "result": "incorrect" if "new-F4" in manifest["edition"] else "correct"}}
        snapshot = {"submission": submission, "attempt": attempt, "workRevision": 1,
            "generation": generation, "edition": edition, "criteria": criteria, "conditions": condition,
            "context": {"nativePointId": "point", "answerForm": {"revision": 1,
                "edition": manifest["edition"], "units": {"mean-speed": "м/с"}
                    if "new-F4" in manifest["edition"] else {}}},
            "mode": "assessment", "subject": "motion.v1", "evaluationRef": "diagnostic-prompt",
            "variant": "F1-graph", "variantRevision": 1, "step": "diagnostic",
            "parts": {"criterion:stop": "2 до 4 с", "criterion:distance": "10 м",
                "criterion:displacement": "2 м", "criterion:velocity": "3; 0; -2 м/с",
                "criterion:mean-speed": "1,67", "criterion:justification": "неясно"}}
        with connect() as db:
            actual = work.begin(db, enrollment, step="diagnostic", variant="F1-graph", revision=1,
                family=ASSESSMENT_FAMILIES["F1-graph"], mode="assessment", subject="motion.v1",
                evaluation_ref="diagnostic-prompt", criteria=criteria, context={
                    **snapshot["context"], "goal": "read", "uncertainAssistance": ["justification"]})
            # Keep the issued attempt identity in the immutable verdict.
            attempt = actual
            condition["nativeVerdict"]["attemptId"] = attempt
            condition.update(meetingId=enrollment["state"]["meeting"], editionId=edition,
                             accountRevision=learner.revision)
            _, revision = work.save(db, work.active(db, enrollment, attempt), {
                "baseRevision": 0, "parts": snapshot["parts"], "attachments": [],
                "input": "text", "confirmed": True, "acceptedEditIds": []})
            mastery._store_receipt(db, learner, uid(), uid(), operation, enrollment["version"],
                                   "confirmed", enrollment["id"])
            db.execute("""INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions)
                VALUES(%s,%s,%s,%s,%s)""", (submission, attempt, revision, operation, Jsonb(condition)))
            lesson_meeting.close(db, learner, enrollment["id"], enrollment["version"], uid(), {
                "generation": generation, "meetingId": enrollment["state"]["meeting"]})
        # Simulate the old parser's incorrect distance score. Only this
        # criterion changes when the current parser is restored for review.
        evaluate = motion.evaluate
        def old_parser(*args, evaluate=evaluate):
            result = evaluate(*args)
            return result.model_copy(update={"observations": [
                o.model_copy(update={"level": "incorrect", "reason": "Старый разбор."})
                if o.criterionId == "distance" else o for o in result.observations]})

        with monkeypatch.context() as parser:
            parser.setattr(motion, "evaluate", old_parser)
            assert meeting_review.tick()
        with connect() as db:
            review = meeting_review.view(db, learner, enrollment["id"], enrollment["state"]["meeting"])
        assert review["submissions"][0]["nativeVerdict"] == (
            "incorrect" if "new-F4" in manifest["edition"] else "correct")
        outcomes = {o["criterionId"]: o for o in review["submissions"][0]["criteria"]}
        if "new-F4" not in manifest["edition"]:
            assert outcomes["distance"]["status"] == "uncertain"
        assert outcomes["distance"]["level"] == "incorrect"
        with connect() as db:
            teacher = authorize(db, *[actors["teacher"][k] for k in ("app_id", "tenant_id", "subject_id")], 1)
            sid = submission
            data = {"submissionId": sid, "criterionId": "distance", "decisionRevision": 1}
            def apply(actor, action, payload, eid=enrollment["id"]):
                version = work.one(db, "SELECT version FROM learning_enrollments WHERE id=%s", (eid,))["version"]
                return reviews.apply(db, actor, eid, version, action, payload)
            apply(learner, "appeal", data | {"reason": "Проверить разбор"})
            disputed = data | {"decisionRevision": 2}
            apply(teacher, "review", disputed | {"resolution": "reassess", "correctedLevel": "complete",
                "reason": "Повторная проверка исходного ответа"})
            apply(learner, "confirmReview", disputed)
            credits = db.execute("""SELECT c.revision FROM learning_credits c JOIN learning_observations o
                ON o.id=c.observation WHERE o.submission=%s AND o.criterion='distance' AND NOT c.stale""", (sid,)).fetchall()
            assert credits == [(3,)]
            latest = db.execute("""SELECT d.decision FROM decision_revisions d JOIN learning_observations o
                ON o.id=d.observation WHERE o.submission=%s AND o.criterion='justification'
                ORDER BY d.revision DESC LIMIT 1""", (sid,)).fetchone()[0]
            assert latest["uncertain"]
        assert outcomes["justification"]["status"] == "uncertain"
        speed = outcomes["mean-speed"]
        if "new-F4" in manifest["edition"]:
            assert speed["level"] == "complete" and speed["status"] == "confirmed"
        else:
            assert speed["level"] == "partial" and speed["status"] == "uncertain"
            assert speed["numericValue"] == "1,67" and speed["unitRequired"]
            assert "единиц" in speed["reason"]
            with monkeypatch.context() as denied:
                def revoked(*_args):
                    raise Failure(403, "action_denied")
                denied.setattr(meeting_review, "AssessmentSources", revoked)
                with connect() as db:
                    hidden = meeting_review.view(db, learner, enrollment["id"], enrollment["state"]["meeting"])
                assert hidden["submissions"][0]["nativeVerdict"] is None
                field = next(o for o in hidden["submissions"][0]["criteria"] if o["criterionId"] == "mean-speed")
                assert field["numericValue"] is None and not field["unitRequired"]
        snapshot = deepcopy(snapshot)
        snapshot["attempt"] = attempt
        snapshot["conditions"]["nativeVerdict"]["pointId"] = "other-point"
        _, forged = meeting_review._evaluate(learner, enrollment, {
            "id": uid(), "submission": "submission", "input": snapshot})
        assert all(o.uncertain for o in forged.observations)
