"""AC-124 admission through the real Courses queue and Library."""

# ruff: noqa: F811 - imported pytest fixture
import os

import pytest
from psycopg.types.json import Jsonb

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.fixtures.oracles import CASE_ANSWERS
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import (
    lesson_assessment,
    lesson_meeting,
    lesson_presentations,
    mastery,
    meeting_review,
    publication,
    session,
    work,
)
from services.courses.learning.library import Library
from services.courses.learning.tool_sources import ASSESSMENT_FAMILIES
from services.courses.storage import connect, uid
from services.courses.tests.test_lesson_presentations import declare
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_used_probe_does_not_repurchase_until_a_new_goal(library_lab, monkeypatch, tmp_path):
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
    people = lab_actors()
    learner, teacher = people["learner"], people["teacher"]
    manifest = programs.mastery_programs()["physics-intro"]
    placement_id, placement = next(
        (k, p) for k, p in manifest["placements"].items()
        if p["goal"] == "observe" and p["purpose"] == "assess"
    )
    with connect() as db:
        actor = authorize(db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1)
        e = session.enrollment(
            db, actor, library_lab, teacher["subject_id"],
            [*manifest["requiredCapabilities"], "mastery.v1"],
        )
        _, binding = mastery.binding(db, actor, e["id"])
        create = mastery.claim(db)
        db.execute(
            "UPDATE learning_mastery_commands SET status='confirmed',lease=NULL,expires=NULL WHERE id=%s",
            (create["id"],),
        )
        state = {"map": [{"id": "first", "client_ref": "observe"},
                         {"id": "next", "client_ref": "journey"}],
                 "active_module_id": "first"}
        db.execute(
            """UPDATE learning_mastery_bindings SET snapshot=%s,public_state=%s,
            status='ready',action_version=1 WHERE id=%s""",
            (Jsonb({"state": state}), Jsonb({"actionId": "action"}), binding["id"]),
        )
        # Seed the historical exposure that the review identified as assisted.
        family = ASSESSMENT_FAMILIES[placement["resource"]["objectId"]]
        attempt = work.begin(
            db, e, step="observe", variant="historical", revision=1, family=family,
            mode="assessment", subject="motion.v1", evaluation_ref=placement_id,
            criteria={}, context={},
        )
        db.execute("UPDATE learning_attempts SET closed=true WHERE id=%s", (attempt,))
        db.execute(
            """INSERT INTO learning_presentations(attempt,placement,teacher,method,resource,family,assistance)
            VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            (attempt, placement_id, teacher["subject_id"], Jsonb({}),
             Jsonb(placement["resource"]), family, ["stop"]),
        )
        assert not lesson_assessment.diagnostic_available(
            db, actor, manifest, state, ["manual-frames"]
        )
        request = {"generation": binding["generation"], "purpose": "diagnostic",
                   "actionId": "action", "questionId": None, "text": "",
                   "toolCapabilities": sorted(lesson_presentations.CAPABILITIES)}
        for key in ("same-one", "same-two"):
            mastery.turn(db, actor, e["id"], 1, key, request)
            assert mastery.public(db, actor, e["id"])["diagnosticNotice"]
            assert not db.execute(
                "SELECT 1 FROM learning_mastery_commands WHERE binding=%s AND status='queued'",
                (binding["id"],),
            ).fetchone()
        state["active_module_id"] = "next"
        db.execute("UPDATE learning_mastery_bindings SET snapshot=%s WHERE id=%s",
                   (Jsonb({"state": state}), binding["id"]))
        assert lesson_assessment.diagnostic_available(
            db, actor, manifest, state, request["toolCapabilities"]
        )
        mastery.turn(db, actor, e["id"], 1, "new-goal", request)
        job = mastery.claim(db)
        assert job["binding"] == binding["id"] and job["payload"]["purpose"] == "diagnostic"
        assert not mastery.public(db, actor, e["id"])["diagnosticNotice"]


def test_a17_review_preserves_open_work_until_a_fresh_licensed_option(
    library_lab, monkeypatch, tmp_path
):
    """Real review/Library/queue; the native teacher's choice is scripted."""
    monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
    manifest = programs.mastery_programs()["mobile-appsec"]
    with library.client(os.environ, "editor") as editor:
        library.install(editor, [manifest], programs.materials())
    with library.client(os.environ, "courses", "learner") as reader:
        prepared = publication.prepare(
            manifest, Library(reader, programs.supports), families=programs.families(),
            capabilities=manifest["requiredCapabilities"],
        )
    assert prepared.ready, prepared.gaps
    with connect() as db:
        names = lab_actors()
        author = authorize(db, names["author"]["app_id"], names["author"]["tenant_id"], "author", 1)
        edition = publication.publish(db, author, prepared, expected=0, fingerprint=prepared.fingerprint)
        actor = authorize(db, names["learner"]["app_id"], names["learner"]["tenant_id"],
                          names["learner"]["subject_id"], 1)
        monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
        e = session.enrollment(db, actor, edition, names["teacher"]["subject_id"],
                               [*manifest["requiredCapabilities"], "mastery.v1"])
        _, binding = mastery.binding(db, actor, e["id"])
        create = mastery.claim(db)
        db.execute("UPDATE learning_mastery_commands SET status='confirmed',lease=NULL,expires=NULL WHERE id=%s",
                   (create["id"],))
        state = {"map": [{"id": "privacy-module", "client_ref": "privacy"}],
                 "active_module_id": "privacy-module"}
        db.execute("""UPDATE learning_mastery_bindings SET snapshot=%s,public_state=%s,
                   status='ready',action_version=1 WHERE id=%s""",
                   (Jsonb({"state": state}), Jsonb({"actionId": "action"}), binding["id"]))
        step = manifest["steps"]["proposal"]
        placement = manifest["placements"]["proposal-prompt"]
        criteria = {k: manifest["criteria"][k]["criterion"]["revision"] for k in step["criteria"]}
        prior = work.begin(db, e, step="proposal", variant="A-17", revision=1, family="A-17",
            mode="assessment", subject="appsec.v1", evaluation_ref="proposal-prompt",
            criteria=criteria, context={"goal": "privacy", "reviewStep": "proposal",
                "eligibleCriteria": sorted(criteria), "method": step["method"],
                "view": step["view"], "recommended": []})
        old = work.active(db, e, prior)
        work.assist(db, old, ["visibility"], "example-list")
        db.execute("""INSERT INTO learning_presentations(attempt,placement,teacher,method,resource,family,assistance)
                   VALUES(%s,%s,%s,%s,%s,'A-17',%s)""",
                   (prior, "proposal-prompt", names["teacher"]["subject_id"], Jsonb(step["method"]),
                    Jsonb(placement["resource"]), ["visibility"]))
        answers = {**CASE_ANSWERS["A-17"], "justification": CASE_ANSWERS["A-17"]["authorship"][0]}
        _, revision = work.save(db, old, {"baseRevision": 0,
            "parts": {"criterion:" + k: (answers[k][0] if isinstance(answers[k], list) else answers[k])
                      for k in criteria},
            "attachments": [], "input": "text", "confirmed": True, "acceptedEditIds": []})
        operation, submission = uid(), uid()
        mastery._store_receipt(db, actor, uid(), uid(), operation, e["version"], "confirmed", e["id"])
        conditions = {"meetingId": e["state"]["meeting"], "generation": e["generation"],
            "editionId": edition, "accountRevision": actor.revision, "binding": binding["id"],
            "goal": "privacy", "criterionParts": {k: "criterion:" + k for k in criteria},
            "assistance": {"visibility": ["example-list"]}, "teacher": names["teacher"]["subject_id"]}
        db.execute("""INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions)
                   VALUES(%s,%s,%s,%s,%s)""", (submission, prior, revision, operation, Jsonb(conditions)))
        db.execute("UPDATE learning_attempts SET closed=true WHERE id=%s", (prior,))
        lesson_meeting.close(db, actor, e["id"], e["version"], uid(),
                             {"generation": e["generation"], "meetingId": e["state"]["meeting"]})
        e, binding = mastery.binding(db, actor, e["id"])
        lesson_meeting.resume(db, actor, e["id"], e["version"], uid(),
                              {"generation": e["generation"], "meetingId": e["state"]["meeting"]})
        e, binding = mastery.binding(db, actor, e["id"])
        current = work.begin(db, e, step="example", variant="A-17", revision=1, family="A-17",
            mode="training", subject="appsec.v1", evaluation_ref="example-prompt",
            criteria=criteria, context={"binding": binding["id"], "goal": "privacy"})
        _, draft_revision = work.save(db, work.active(db, e, current), {"baseRevision": 0,
            "parts": {"criterion:retention": "Сохранить работу владельца"},
            "attachments": [], "input": "text", "confirmed": False, "acceptedEditIds": []})
        e["state"]["attempt"] = current
        work.event(db, e, "work-opened", {"attempt": current})
        state["pending_question"] = {"question_id": "current-question", "prompt": "Как проверить работу?"}
        db.execute("UPDATE learning_mastery_bindings SET snapshot=%s,status='waiting_input',public_state=%s WHERE id=%s",
                   (Jsonb({"state": state}), Jsonb({"actionId": "current-action", "questionId": "current-question"}),
                    binding["id"]))

    # The alternate report is temporarily unavailable to the learner.
    ref = manifest["placements"]["transfer-prompt"]["resource"]
    with library.client(os.environ, "editor") as editor:
        editor.call("review", {"action": "suspend", "ref": ref, "purpose": "assess",
                               "reason": "Проверка временной доступности"}, key=uid())
        # Guidance can legitimately offer other eligible goals. Suspend their
        # resources too while testing the no-fresh-option branch.
        for placement_id in ("diagnostic-prompt", "homework-prompt"):
            editor.call("review", {"action": "suspend",
                "ref": manifest["placements"][placement_id]["resource"], "purpose": "assess",
                "reason": "Проверка отсутствия доступных проб"}, key=uid())
    with connect() as db:
        review_job = meeting_review.claim(db)
    assert review_job
    meeting_review.run(review_job)
    assert not meeting_review.tick()
    with connect() as db:
        e, binding = mastery.binding(db, actor, e["id"])
        assert e["state"]["attempt"] == current
        assert work.active(db, e, current)["work_revision"] == draft_revision
        assert binding["snapshot"]["state"]["pending_question"]["question_id"] == "current-question"
        review_status = db.execute("SELECT status,result->>'reasonCode' FROM learning_review_jobs WHERE submission=%s",
                                   (submission,)).fetchall()
        assert review_status == [("complete", None)] or review_status == [("review", None)], review_status
        guidance = meeting_review.guidance(db, actor, e["id"])
        assert guidance is not None, review_status
        assert "retention" in guidance["confirmedCriteria"], guidance
        assert any(c["criterionId"] == "visibility" and c["reasonCode"] == "assisted"
                   for c in guidance["openCriteria"])
        assert not lesson_assessment.diagnostic_available(
            db, actor, manifest, state, sorted(lesson_presentations.CAPABILITIES), guidance)
        with pytest.raises(Failure), db.transaction():
            mastery.turn(db, actor, e["id"], 1, uid(), {
                "generation": binding["generation"], "purpose": "diagnostic", "text": "",
                "actionId": "current-action", "questionId": None, "answers": {}, "baseRevision": 0,
                "toolCapabilities": sorted(lesson_presentations.CAPABILITIES)})
        assert not db.execute("SELECT 1 FROM learning_mastery_commands WHERE binding=%s AND status='queued'",
                              (binding["id"],)).fetchone()

    # The learner explicitly finishes the old work before a new independent task.
    with connect() as db:
        e, binding = mastery.binding(db, actor, e["id"])
        db.execute("UPDATE learning_attempts SET closed=true WHERE id=%s", (current,))
        e["state"].pop("attempt")
        work.event(db, e, "work-closed", {"attempt": current})
        state.pop("pending_question")
        db.execute("UPDATE learning_mastery_bindings SET snapshot=%s,status='ready',public_state=%s WHERE id=%s",
                   (Jsonb({"state": state}), Jsonb({"actionId": "action"}), binding["id"]))
        assert not lesson_assessment.diagnostic_available(
            db, actor, manifest, state, sorted(lesson_presentations.CAPABILITIES))
        for key in ("no-fresh-first", "no-fresh-again"):
            mastery.turn(db, actor, e["id"], binding["action_version"], key, {
                "generation": binding["generation"], "purpose": "diagnostic", "text": "",
                "actionId": "action", "questionId": None, "answers": {}, "baseRevision": 0,
                "toolCapabilities": sorted(lesson_presentations.CAPABILITIES)})
            assert not db.execute(
                "SELECT 1 FROM learning_mastery_commands WHERE binding=%s AND status='queued'",
                (binding["id"],),
            ).fetchone()
    with library.client(os.environ, "editor") as editor:
        editor.call("review", {"action": "approve", "ref": ref, "purpose": "assess",
                               "reason": "Альтернативная проба проверена"}, key=uid())
    with connect() as db:
        e, binding = mastery.binding(db, actor, e["id"])
        caps = sorted(lesson_presentations.CAPABILITIES)
        assert lesson_assessment.diagnostic_available(db, actor, manifest, state, caps)
        mastery.turn(db, actor, e["id"], binding["action_version"], uid(), {"generation": binding["generation"],
            "purpose": "diagnostic", "text": "", "actionId": "action", "questionId": None,
            "answers": {}, "baseRevision": 0, "toolCapabilities": caps})
        command = mastery.claim(db)
        declare(db, command["id"])
    options = lesson_presentations.native(binding["id"], command["id"], command["lease"], "options", {})
    choice = next(o for o in options["options"] if o["mode"] == "assessment")
    assert choice["sourceId"] == f"{ref['collectionId']}:{ref['objectId']}"
    issued = lesson_presentations.native(binding["id"], command["id"], command["lease"], "present", {
        "contextVersion": options["contextVersion"], "requestKey": choice["requestKey"],
        "optionId": choice["id"], "operation": choice["operation"]})
    assert issued["status"] == "queued"
