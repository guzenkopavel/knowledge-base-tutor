"""A local, deterministic executor with durable receipts and renewed Library authorization."""

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from services.knowledge_library.auth import Failure as LibraryFailure
from services.knowledge_library.client import Client

from ..contracts import Failure
from ..http.auth import authorize
from ..storage import connect, digest
from . import appsec, assessment, motion, session
from .library import Library, request_for
from .port import Result


@contextmanager
def gateway(actor, *, evaluator=False, subscribe=False):
    principal = "evaluator" if evaluator else "courses"
    path = Path(os.environ["COURSES_HOME"]) / f"library-{actor.app}-{principal}"
    if not path.is_file():
        raise Failure(503, "dependency_unavailable")
    sub = (
        digest([actor.app, actor.tenant, principal, actor.subject])
        if subscribe
        else None
    )
    with Client(
        os.environ["LIBRARY_URL"],
        path.read_text(),
        actor.tenant,
        actor.subject,
        timeout=30,
    ) as client:
        yield Library(client, None, subscription=sub)


def inputs(lease):
    cmd = lease.command
    with connect() as db:
        enrollment, out = assessment.fence(db, lease)
        actor = authorize(
            db,
            cmd.scope.app,
            cmd.scope.tenant,
            cmd.scope.subject,
            out["account_revision"],
        )
        _, edition, attempt, step = session.context(db, actor, enrollment["id"])
        session.policy(db, actor, step)
        if attempt["id"] != cmd.attempt.attemptId:
            raise Failure(409, "version_conflict")
        placement = edition["manifest"]["placements"][cmd.evaluationRef]
    return actor, placement


def checked_key(actor, placement, access):
    with access(actor) as library:
        if not library.inspect({"task": placement})["task"]:
            raise Failure(409, "paused")
    with access(actor, evaluator=True) as evaluator:
        delivery = evaluator.client.call(
            "read", {**request_for(placement), "purpose": "evaluate"}
        )
        return json.loads(delivery["key"])


def native(command, key):
    return {"motion.v1": motion.evaluate, "appsec.v1": appsec.evaluate}[
        command.subjectType
    ](command, key)


def run(lease, *, access=gateway, after_execute=None):
    cmd = lease.command
    actor, placement = inputs(lease)
    key = checked_key(actor, placement, access)
    with connect() as db:
        if not lease.reconcile:
            assessment.mark_sent(db, lease)
        # Native evaluation has no external effects. Keep its receipt in the same
        # transaction as dispatch, so there is no unrecoverable sent-but-lost state.
        row = db.execute(
            "SELECT result FROM learning_execution_receipts WHERE operation=%s",
            (cmd.operationId,),
        ).fetchone()
        if row:
            result = Result.model_validate(row[0])
        elif lease.reconcile:
            raise Failure(409, "incomplete_mapping")
        else:
            binding, _ = assessment.fence(db, lease)
            if binding["executor"] == "native":
                result = native(cmd, key)
            elif binding["executor"] == "portable":
                from .transfer import execute

                result = execute(db, binding, cmd, key)
            else:
                raise Failure(409, "capability_missing")
            result.verify(cmd)
            db.execute(
                "INSERT INTO learning_execution_receipts(operation,result) VALUES(%s,%s)",
                (cmd.operationId, Jsonb(result.model_dump())),
            )
    if after_execute:
        after_execute()
    if key != checked_key(actor, placement, access):
        raise Failure(409, "paused")
    with connect() as db:
        _e, _, _, step = session.context(db, actor, cmd.scope.enrollmentId)
        session.policy(db, actor, step)
        return assessment.finish(db, lease, result, advance=session.advance)


def tick(*, access=gateway):
    from . import authoring_jobs, intents, mastery, personal_revision

    if mastery.tick():
        return True
    if intents.tick_intent() or intents.tick_selection() or personal_revision.tick() or intents.tick_change():
        return True
    if authoring_jobs.tick():
        return True
    with connect() as db:
        lease = assessment.claim(db, seconds=180)
    if not lease:
        return False
    try:
        run(lease, access=access)
    except (LibraryFailure, Failure, OSError, ValueError):
        with connect() as db:
            db.execute(
                """UPDATE outbox_v2 SET expires=now()+interval '10 seconds'
              WHERE operation=%s AND lease=%s""",
                (lease.command.operationId, lease.token),
            )
        return False
    return True


if __name__ == "__main__":
    while True:
        try:
            if not tick():
                time.sleep(1)
        except psycopg.OperationalError:
            # A sent operation is reconciled after lease expiry.
            time.sleep(3)
