"""Transaction boundaries against a private PostgreSQL instance."""

import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.fixtures import seed
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import assessment, work
from services.courses.learning.port import Binding, Result
from services.courses.storage import connect, uid


@pytest.fixture(scope="module")
def lab():
    if os.getenv("LEARNING_LAB_TEST") != "1":
        pytest.skip("Enable local Docker integration lab with LEARNING_LAB_TEST=1")
    old = os.environ.copy()
    try:
        bootstrap("work-tests")
        yield
    finally:
        os.environ.clear()
        os.environ.update(old)


@pytest.fixture
def start(lab):
    eid = uid()
    with connect() as db:

        def actor(key):
            x = seed()["actors"][key]
            return authorize(db, x["app_id"], x["tenant_id"], x["subject_id"], 1)

        learner, teacher = actor("learner"), actor("teacher")
        db.execute(
            """INSERT INTO learning_enrollments(id,app_id,tenant_id,subject_id,teacher,edition_id,stage,state)
           VALUES(%s,%s,%s,%s,%s,'sample','answer','{}')""",
            (eid, *learner.owner, teacher.subject),
        )
        attempt = work.begin(
            db,
            work.owner(db, learner, eid),
            step="apply",
            variant="report",
            revision=1,
            family="fresh",
            mode="transfer",
            subject="appsec.v1",
            evaluation_ref="ref-1",
            criteria={"visibility": 1, "retention": 1, "authorship": 1},
            context={"method": "M6", "material": "report"},
        )
        return learner, teacher, eid, attempt


def draft(aid, revision=0):
    return {
        "generation": 1,
        "attemptId": aid,
        "input": "dictation",
        "confirmed": True,
        "baseRevision": revision,
        "parts": {"visible": f"text {revision}", "private": "hidden"},
        "attachments": [{"name": "test.txt", "text": str(revision)}],
        "acceptedEditIds": [],
    }


def result(cmd):
    return Result(
        **{key: getattr(cmd, key) for key in Binding.model_fields},
        schemaVersion="2",
        operationId=cmd.operationId,
        submissionId=cmd.submissionId,
        state="confirmed",
        reason="verified",
        observations=[
            {
                **c.model_dump(),
                "part": "visible",
                "level": "complete",
                "reason": "supported",
                "uncertain": False,
            }
            for c in cmd.attempt.criteria
        ],
    )


def test_two_phase(start, monkeypatch):
    actor, teacher, eid, aid = start
    with connect() as db:
        work.mutate(db, actor, eid, 0, uid(), "save", draft(aid))
        shared = work.selection(db, actor, eid, aid, "visible", [])
        assert shared == {
            "part": "visible",
            "text": "text 0",
            "base": 1,
            "attachments": {},
        }
        work.mutate(db, actor, eid, 1, uid(), "save", draft(aid, 1))
        edit = work.propose(
            db, actor, eid, aid, teacher.subject, shared, "hint", ["visibility"]
        )
        assert work.show_edit(db, actor, eid, aid, edit)["conflict"]
        work.decline_edit(db, actor, eid, aid, edit)
        files = db.execute(
            "SELECT attachments FROM learning_work WHERE attempt=%s AND revision=2",
            (aid,),
        ).fetchone()[0]
        assert not db.execute(
            "SELECT 1 FROM learning_submissions WHERE attempt=%s", (aid,)
        ).fetchone()
    packet = {
        "generation": 1,
        "attemptId": aid,
        "workRevision": 2,
        "attachmentIds": list(files),
    }

    def submit(key):
        with connect() as db:
            return work.mutate(db, actor, eid, 3, key, "submit", packet)

    key = uid()
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(submit, [key, key])
    assert a == b and a["state"] == "queued"
    with pytest.raises(Failure, match="version_conflict"):
        submit(uid())
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "1")
    with connect() as db:
        assert assessment.claim(db) is None  # A queued operation cannot be dispatched.
    monkeypatch.delenv("COURSES_LEARNING_READONLY")
    with connect() as db:
        initial = assessment.claim(db)
        assert initial.command.submissionId == a["resourceId"]
        assert initial.command.work["visible"] == "text 1"
        assessment.mark_sent(db, initial)
        db.execute(
            "UPDATE outbox_v2 SET expires=now() WHERE operation=%s", (a["operationId"],)
        )
    monkeypatch.setenv("COURSES_LEARNING_READONLY", "1")
    with connect() as db:
        retry = assessment.claim(db)
        assert retry.reconcile and retry.token != initial.token
        db.execute("UPDATE outbox_v2 SET status='unknown',expires=now() WHERE operation=%s",
                   (a["operationId"],))
    with connect() as db:
        retry = assessment.claim(db)
        assert retry.reconcile  # Unknown may be reconciled without a second dispatch.
    with pytest.raises(Failure), connect() as db:
        assessment.mark_sent(db, retry)
    with pytest.raises(Failure), connect() as db:
        assessment.finish(db, initial, result(initial.command))
    with connect() as db:
        final = assessment.finish(db, retry, result(retry.command))
    assert submit(key) == final and final["state"] == "confirmed"
    monkeypatch.delenv("COURSES_LEARNING_READONLY")
    with connect() as db:
        work.mutate(db, actor, eid, 5, uid(), "save", draft(aid, 2))
        assert (
            db.execute(
                """SELECT w.attachments FROM learning_submissions s JOIN learning_work w
            ON w.attempt=s.attempt AND w.revision=s.work_revision WHERE s.id=%s""",
                (a["resourceId"],),
            ).fetchone()[0]
            == files
        )
        db.execute(
            "DELETE FROM learning_evidence WHERE operation=%s", (a["operationId"],)
        )
        assert {
            x[0]
            for x in db.execute(
                "SELECT criterion FROM learning_credits WHERE enrollment=%s AND NOT stale",
                (eid,),
            )
        } == {"retention", "authorship"}
        assessment.revise(
            db, teacher, eid, a["resourceId"], "retention", 1, "new review"
        )
        assert db.execute(
            "SELECT criterion FROM learning_credits WHERE enrollment=%s AND NOT stale",
            (eid,),
        ).fetchall() == [("authorship",)]
        assert db.execute(
            "SELECT count(*) FROM learning_observations WHERE submission=%s",
            (a["resourceId"],),
        ).fetchone() == (3,)


def test_unconfirmed_and_foreign_work(start):
    actor, _, eid, aid = start
    with connect() as db:
        version = work.mutate(
            db, actor, eid, 0, uid(), "save", {**draft(aid), "confirmed": False}
        )["version"]
        peer = authorize(
            db, actor.app, actor.tenant, seed()["actors"]["peer"]["subject_id"], 1
        )
        with pytest.raises(Failure):
            work.selection(db, peer, eid, aid, "private", [])
    with pytest.raises(Failure, match="version_conflict"), connect() as db:
        attachments = db.execute(
            "SELECT attachments FROM learning_work WHERE attempt=%s", (aid,)
        ).fetchone()[0]
        work.mutate(
            db,
            actor,
            eid,
            version,
            uid(),
            "submit",
            {
                "generation": 1,
                "attemptId": aid,
                "workRevision": 1,
                "attachmentIds": list(attachments),
            },
        )
    with connect() as db:
        assert not db.execute(
            "SELECT 1 FROM outbox_v2 WHERE enrollment=%s", (eid,)
        ).fetchone()
