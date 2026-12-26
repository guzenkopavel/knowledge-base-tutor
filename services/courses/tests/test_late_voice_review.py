"""A historical playback can revise independent evidence without overriding an appeal."""
# ruff: noqa: F811
from psycopg.types.json import Jsonb

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.fixtures.oracles import CASE_ANSWERS
from services.courses.http.auth import authorize, hashed
from services.courses.learning import (
    lesson_meeting,
    mastery,
    meeting_review,
    publication,
    reviews,
    session,
    work,
)
from services.courses.learning import voice_mastery as voice
from services.courses.learning.library import Library
from services.courses.learning.tool_sources import ASSESSMENT_FAMILIES
from services.courses.storage import connect, digest, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_late_playback_reconciles_review_without_overwriting_appeal(library_lab, monkeypatch):
    manifest = programs.mastery_programs()["mobile-appsec"]
    import os

    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_VOICE_SECRET", "test-" + "x" * 40)
    with library.client(os.environ, "editor") as editor:
        library.install(editor, [manifest], programs.materials())
    with library.client(os.environ, "courses", "learner") as reader:
        prepared = publication.prepare(manifest, Library(reader, programs.supports),
            families=programs.families(), capabilities=manifest["requiredCapabilities"])
    assert prepared.ready, prepared.gaps
    who = lab_actors()
    with connect() as db:
        author = authorize(db, who["author"]["app_id"], who["author"]["tenant_id"], "author", 1)
        edition = publication.publish(db, author, prepared, expected=0, fingerprint=prepared.fingerprint)
        learner = authorize(db, who["learner"]["app_id"], who["learner"]["tenant_id"],
                            who["learner"]["subject_id"], 1)
        monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
        e = session.enrollment(db, learner, edition, who["teacher"]["subject_id"],
                               [*manifest["requiredCapabilities"], "mastery.v1"])
        _, binding = mastery.binding(db, learner, e["id"])
        sid = "proposal"
        step = manifest["steps"][sid]
        placement = next(p for p in step["placements"] if manifest["placements"][p]["purpose"] == "assess")
        criteria = {k: manifest["criteria"][k]["criterion"]["revision"] for k in step["criteria"]}
        variant = step["variant"]["id"]
        attempt = work.begin(db, e, step=sid, variant=variant, revision=1,
            family=ASSESSMENT_FAMILIES[variant], mode="assessment", subject=step["type"],
            evaluation_ref=placement, criteria=criteria,
            context={"binding": binding["id"], "goal": manifest["placements"][placement]["goal"],
                     "reviewStep": sid, "eligibleCriteria": sorted(criteria), "method": step["method"],
                     "view": step["view"], "recommended": step["placements"]})
        # Seed the immutable receipt of a previously issued, safe public projection.
        # The actual ingress below must validate this original grant and digest.
        session_hash, call, request, playback, delivery = hashed(uid()), "mastery-" + uid(), uid(), uid(), uid()
        action, text = "teacher-action", "Проверь ответ ещё раз."
        scope = {"version": e["version"], "generation": e["generation"], "actionId": action,
                 "questionId": "old-question", "purpose": "answer"}
        scope_rev = digest([call, scope])
        db.execute("INSERT INTO sessions VALUES(%s,%s,%s,%s,%s,now()+interval '30 minutes')",
                   (session_hash, *learner.owner, learner.revision))
        db.execute("""INSERT INTO learning_mastery_voice_grants
            (call_id,target_kind,target_id,session_hash,request_key,fingerprint,scope,scope_rev,opened,closed)
            VALUES(%s,'mastery',%s,%s,%s,'fixture',%s,%s,true,true)""",
            (call, e["id"], session_hash, uid(), Jsonb(scope), scope_rev))
        content_rev = digest([e["id"], scope["version"], scope["generation"], delivery, text])
        snapshot = {"fragmentId": "explanation", "actionId": action, "from": 0,
                    "length": len(text), "text": text}
        db.execute("""INSERT INTO learning_mastery_voice_outputs
            (call_id,request_id,playback_id,delivery_id,content_rev,projection_snapshot,terminal,termination)
            VALUES(%s,%s,%s,%s,%s,%s,true,'revoked')""",
            (call, request, playback, delivery, content_rev, Jsonb(snapshot)))
        ref = CASE_ANSWERS[variant]
        parts = {"criterion:" + k: v for k, v in {"retention": ref["retention"],
            "visibility": ref["visibility"], "authorship": ref["authorship"][0],
            "justification": ref["authorship"][0]}.items()}
        _, revision = work.save(db, work.active(db, e, attempt), {"baseRevision": 0, "parts": parts,
            "attachments": [], "input": "text", "confirmed": True, "acceptedEditIds": []})
        operation, submission = uid(), uid()
        mastery._store_receipt(db, learner, uid(), uid(), operation, e["version"], "confirmed", e["id"])
        conditions = {"meetingId": e["state"]["meeting"], "generation": e["generation"],
            "editionId": edition, "accountRevision": learner.revision, "binding": binding["id"],
            "actionId": action, "goal": manifest["placements"][placement]["goal"],
            "criterionParts": {k: "criterion:" + k for k in criteria}, "teacher": who["teacher"]["subject_id"]}
        db.execute("INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions) VALUES(%s,%s,%s,%s,%s)",
                   (submission, attempt, revision, operation, Jsonb(conditions)))
        lesson_meeting.close(db, learner, e["id"], e["version"], uid(),
                             {"generation": e["generation"], "meetingId": e["state"]["meeting"]})
    assert meeting_review.tick()
    with connect() as db:
        record = meeting_review.view(db, learner, e["id"], conditions["meetingId"])["submissions"][0]
        decision = next(c for c in record["criteria"] if c["criterionId"] == "retention")
        assert decision["status"] == "confirmed"
        current = work.owner(db, learner, e["id"])
        reviews.apply(db, learner, e["id"], current["version"], "appeal", {
            "submissionId": submission, "criterionId": "retention", "decisionRevision": 1,
            "reason": "Прошу проверить решение."})
    event = {"type": "course.v2.playback", "callId": call, "generation": scope["generation"],
        "scopeRev": scope_rev, "requestId": request, "playbackId": playback, "deliveryId": delivery,
        "contentRev": content_rev, "seq": 1, "segment": 0, "playedSamples": 2400,
        "totalSamples": 2400, "sampleRate": 24000, "spanStart": 0, "spanEnd": len(text), "complete": True}
    assert voice.receive({**event, "playbackId": "foreign"})["status"] == "stale"
    assert voice.receive({**event, "spanEnd": len(text) + 1})["status"] == "stale"
    assert voice.receive(event)["status"] == "accepted"
    assert voice.receive(event)["status"] == "duplicate"
    with connect() as db:
        assert db.execute("SELECT count(*) FROM learning_review_jobs WHERE submission=%s", (submission,)).fetchone()[0] == 2
        assert db.execute("SELECT count(*) FROM learning_review_evidence WHERE submission=%s", (submission,)).fetchone()[0] > 0
    assert meeting_review.tick()
    assert not meeting_review.tick()
    with connect() as db:
        record = meeting_review.view(db, learner, e["id"], conditions["meetingId"])["submissions"][0]
        assert next(c for c in record["criteria"] if c["criterionId"] == "retention")["status"] == "disputed"
        assert any(c["status"] == "uncertain" for c in record["criteria"] if c["criterionId"] != "retention")
