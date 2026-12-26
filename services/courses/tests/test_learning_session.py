"""Runtime tests with real storage and isolated subject fixture responses."""

import json
import os
from contextlib import contextmanager

import pytest

from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.programs import families, programs, supports, variants
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import assessment, executor, publication, session, work
from services.courses.storage import connect, uid


class Port:
    review = staticmethod(supports)

    def __init__(self):
        self.active = True
        self.client = self

    @contextmanager
    def gateway(self, actor, *, evaluator=False):
        yield self

    def inspect(self, placements):
        return {"task": self.active}

    def call(self, op, body):
        assert op == "read" and body["purpose"] == "evaluate"
        key = body["ref"]["objectId"]
        return {
            "key": json.dumps(
                variants()[key].get(
                    "points",
                    {
                        "owner": "Ирина",
                        "other": "Павел",
                        "variantId": key,
                        "revision": 1,
                    },
                )
            )
        }


@pytest.fixture(scope="module")
def lab():
    if os.getenv("LEARNING_LAB_TEST") != "1":
        pytest.skip("Requires Docker lab")
    env = os.environ.copy()
    try:
        bootstrap("lesson-tests")
        yield
    finally:
        os.environ.clear()
        os.environ.update(env)


def start(program):
    p = Port()
    m = programs()[program]
    m["edition"] = uid()
    prepared = publication.prepare(
        m, p, families=families(), capabilities=m["requiredCapabilities"]
    )
    who = seed()["actors"]
    a = who["learner"]
    with connect() as db:
        actor = authorize(db, a["app_id"], a["tenant_id"], a["subject_id"], 1)
        editor = authorize(db, *actor.scope, "author", 1)
        version = db.execute(
            "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
            (*actor.scope, program),
        ).fetchone()
        eid = publication.publish(
            db,
            editor,
            prepared,
            expected=version[0] if version else 0,
            fingerprint=prepared.fingerprint,
        )
        learner = uid()
        db.execute(
            "INSERT INTO accounts(app_id,tenant_id,subject_id,grants) VALUES(%s,%s,%s,'{learn}')",
            (*actor.scope, learner),
        )
        actor = authorize(db, *actor.scope, learner, 1)
        row = session.enrollment(
            db, actor, eid, who["teacher"]["subject_id"], m["requiredCapabilities"]
        )
        return p, actor, row["id"]


def action(actor, eid, kind, selection=None):
    with connect() as db:
        e, _, a, _ = session.context(db, actor, eid)
        session.act(
            db,
            actor,
            eid,
            e["version"],
            {
                "attemptId": a["id"],
                "generation": e["generation"],
                "action": kind,
                "selection": selection,
            },
        )


def answer(actor, eid, parts, *, submit=True):
    with connect() as db:
        e, ed, a, _ = session.context(db, actor, eid)
        session.show(db, actor, e, ed, a, e["state"]["prompt"])
        ctx = {"attemptId": a["id"], "generation": e["generation"]}
        saved = work.mutate(
            db,
            actor,
            eid,
            e["version"],
            uid(),
            "save",
            {
                **ctx,
                "parts": parts,
                "baseRevision": 0,
                "confirmed": True,
                "input": "text",
                "attachments": [],
                "acceptedEditIds": [],
            },
        )
        if submit:
            work.mutate(
                db,
                actor,
                eid,
                saved["version"],
                uid(),
                "submit",
                {**ctx, "workRevision": 1, "attachmentIds": []},
            )


def test_consent_and_teacher(lab):
    p, actor, eid = start("mobile-appsec")
    answer(
        actor,
        eid,
        {
            "retention": "Ирина открывает свой сохранённый документ после повторного входа."
        },
    )
    assert executor.tick(access=p.gateway)
    action(actor, eid, "next")
    answer(actor, eid, {"visibility": "Мой черновик"}, submit=False)
    action(actor, eid, "hint")
    action(actor, eid, "clarify")
    with connect() as db:
        e, _, a, _ = session.context(db, actor, eid)
        assert e["stage"] == "answer" and not a["assistance"]
        original = a["id"]
    action(actor, eid, "hint")
    action(actor, eid, "training")
    action(actor, eid, "example", "example-example-list")
    action(actor, eid, "pause")
    action(actor, eid, "changeTeacher", seed()["actors"]["alternate"]["subject_id"])
    action(actor, eid, "resume")
    with connect() as db:
        e, _, a, _ = session.context(db, actor, eid)
        assert a["assistance"] == {"visibility": ["example-example-list"]}
        assert e["teacher"] == seed()["actors"]["alternate"]["subject_id"]
        assert (
            db.execute(
                "SELECT parts FROM learning_work WHERE attempt=%s", (original,)
            ).fetchone()[0]["visibility"]
            == "Мой черновик"
        )


def test_late_result(lab):
    p, actor, eid = start("physics-intro")
    answer(actor, eid, {"stop": "1–2 с", "distance": "3 м"})
    with connect() as db:
        lease = assessment.claim(db)
    with pytest.raises(Failure, match="paused"):
        executor.run(
            lease, access=p.gateway, after_execute=lambda: setattr(p, "active", False)
        )
    with connect() as db:
        e, _, _, _ = session.context(db, actor, eid)
        assert e["stage"] == "checking"
        db.execute(
            "UPDATE outbox_v2 SET expires=now() WHERE operation=%s",
            (lease.command.operationId,),
        )
    p.active = True
    assert executor.tick(access=p.gateway)
    action(actor, eid, "next")
    with connect() as db:
        e, _, _, step = session.context(db, actor, eid)
        assert e["stage"] == "observe"
        db.execute(
            "INSERT INTO learning_method_blocks VALUES(%s,%s,%s,%s,'review')",
            (*actor.scope, step["method"]["id"], step["method"]["revision"]),
        )
    try:
        with pytest.raises(Failure, match="paused"):
            action(actor, eid, "start")
    finally:
        with connect() as db:
            db.execute(
                "DELETE FROM learning_method_blocks WHERE app_id=%s AND tenant_id=%s AND method=%s AND revision=%s",
                (*actor.scope, step["method"]["id"], step["method"]["revision"]),
            )
    action(actor, eid, "start")


def test_clarify_once_without_silent_resubmission(lab):
    port, actor, eid = start("mobile-appsec")
    answer(actor, eid, {"retention": "Не уверен?"})
    assert executor.tick(access=port.gateway)
    with connect() as db:
        e, _, a, _ = session.context(db, actor, eid)
        assert e["stage"] == "review"
    action(actor, eid, "repeat")
    with connect() as db:
        e, _, new, step = session.context(db, actor, eid)
        assert new["id"] != a["id"] and new["context"]["exposure"] == a["id"]
        assert "submit" not in session.allowed(e, new, step)
        session.show(
            db, actor, e, session.context(db, actor, eid)[1], new, e["state"]["prompt"]
        )
        ctx = {"attemptId": new["id"], "generation": e["generation"]}
        saved = work.mutate(
            db,
            actor,
            eid,
            e["version"],
            uid(),
            "save",
            {
                **ctx,
                "parts": {"retention": "Ирина снова открывает сохранённый документ."},
                "baseRevision": 1,
                "confirmed": True,
                "input": "text",
                "attachments": [],
                "acceptedEditIds": [],
            },
        )
        work.mutate(
            db,
            actor,
            eid,
            saved["version"],
            uid(),
            "submit",
            {**ctx, "workRevision": 2, "attachmentIds": []},
        )
    assert executor.tick(access=port.gateway)
    with connect() as db:
        from services.courses.learning import progress

        e, _, _, _ = session.context(db, actor, eid)
        assert e["stage"] == "feedback"
        rows = progress._read(db, actor)[eid].rows
        assert len(rows) == 1 and rows[0]["exposure"] == 1
