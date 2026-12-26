"""Fenced subject evaluation and append-only decisions.

A worker may release its transaction only after marking a dispatch. An expired
sent lease authorizes receipt lookup, never another external evaluation.
"""

from dataclasses import dataclass

from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import uid
from . import release
from .port import Command, Result
from .work import check, event, one


@dataclass(frozen=True)
class Lease:
    token: str
    command: Command
    reconcile: bool


def claim(db, seconds=60):
    row = db.execute(
        """WITH candidate AS (
        SELECT o.operation FROM outbox_v2 o JOIN learning_enrollments e ON e.id=o.enrollment
        WHERE o.status IN ('queued','sent','unknown') AND NOT e.frozen
          AND (%s OR o.dispatched)
          AND (o.expires IS NULL OR o.expires<=now())
        ORDER BY o.created FOR UPDATE OF o SKIP LOCKED LIMIT 1)
        UPDATE outbox_v2 SET lease=%s,expires=now()+make_interval(secs=>%s)
        FROM candidate c WHERE outbox_v2.operation=c.operation
        RETURNING lease,command,dispatched""",
        (release.writable(), uid(), seconds),
    ).fetchone()
    if row:
        return Lease(row[0], Command.model_validate(row[1]), row[2])
    return None


def fence(db, lease):
    cmd = lease.command
    scope = cmd.scope
    enrollment = one(
        db,
        """SELECT * FROM learning_enrollments WHERE id=%s AND
        app_id=%s AND tenant_id=%s AND subject_id=%s FOR UPDATE""",
        (scope.enrollmentId, scope.app, scope.tenant, scope.subject),
    )
    check(
        not enrollment["frozen"]
        and enrollment["version"] == cmd.stateVersion
        and enrollment["generation"] == cmd.generation
        and enrollment["edition_id"] == cmd.editionId
        and enrollment["stage"] == "checking"
    )
    out = one(
        db,
        """SELECT * FROM outbox_v2 WHERE operation=%s AND enrollment=%s
        AND lease=%s AND expires>clock_timestamp() AND status IN ('queued','sent','unknown') FOR UPDATE""",
        (cmd.operationId, scope.enrollmentId, lease.token),
    )
    check(out["command"] == cmd.model_dump())
    require(
        authorize(db, scope.app, scope.tenant, scope.subject, out["account_revision"]),
        "learn",
    )
    return enrollment, out


def mark_sent(db, lease):
    if not release.writable():
        raise Failure(409, "paused")
    _, out = fence(db, lease)
    check(not out["dispatched"] and not lease.reconcile)
    db.execute(
        "UPDATE outbox_v2 SET dispatched=true,status='sent' WHERE operation=%s",
        (lease.command.operationId,),
    )


def finish(db, lease, result: Result, *, advance=None):
    cmd = lease.command
    result.verify(cmd)
    enrollment, out = fence(db, lease)
    check(out["dispatched"])
    status = {"requires_review": "review"}.get(result.state, result.state)
    db.execute(
        """UPDATE outbox_v2 SET status=%s,lease=NULL,
        expires=CASE WHEN %s='unknown' THEN now()+interval '10 seconds' END WHERE operation=%s""",
        (status, status, cmd.operationId),
    )
    actions = []
    if status != "unknown":
        db.execute(
            "INSERT INTO learning_evidence(operation,detail) VALUES(%s,%s)",
            (cmd.operationId, Jsonb(result.model_dump())),
        )
        enrollment["stage"] = "feedback" if status == "confirmed" else "review"
        if status == "confirmed":
            for item in result.observations:
                observation = uid()
                data = Jsonb(item.model_dump())
                db.execute(
                    """INSERT INTO learning_observations(id,submission,criterion,revision,observation)
                    VALUES(%s,%s,%s,%s,%s)""",
                    (
                        observation,
                        cmd.submissionId,
                        item.criterionId,
                        item.revision,
                        data,
                    ),
                )
                db.execute(
                    """INSERT INTO decision_revisions(observation,revision,decision,status,reason)
                    VALUES(%s,1,%s,'current',%s)""",
                    (observation, data, item.reason),
                )
                if (
                    item.level == "complete"
                    and not item.assistance
                    and cmd.attempt.mode != "training"
                ):
                    db.execute(
                        """INSERT INTO learning_credits(observation,revision,enrollment,criterion)
                        VALUES(%s,1,%s,%s)""",
                        (observation, enrollment["id"], item.criterionId),
                    )
            actions = (
                advance(db, enrollment, cmd, result) if advance else ["next", "appeal"]
            )
        event(
            db,
            enrollment,
            "decision",
            {"operationId": cmd.operationId, "state": result.state},
        )
    row = one(
        db,
        "SELECT receipt FROM learning_operations WHERE id=%s FOR UPDATE",
        (cmd.operationId,),
    )
    receipt = {
        **row["receipt"],
        "state": result.state,
        "version": enrollment["version"],
        "actions": actions,
    }
    db.execute(
        "UPDATE learning_operations SET receipt=%s WHERE id=%s",
        (Jsonb(receipt), cmd.operationId),
    )
    return receipt


def revise(db, actor, eid, sid, criterion, revision, reason, *, correction=None, clarification=None):
    """Caller validates reviewer assignment before resolving an appeal."""
    require(authorize(db, *actor.owner, actor.revision), "review")
    enrollment = one(
        db,
        "SELECT * FROM learning_enrollments WHERE app_id=%s AND tenant_id=%s AND id=%s FOR UPDATE",
        (*actor.scope, eid),
    )
    assigned = one(
        db,
        """SELECT s.conditions->>'teacher' AS teacher FROM learning_submissions s
        JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s AND s.id=%s""",
        (eid, sid),
    )["teacher"]
    if assigned != actor.subject:
        raise Failure(403, "action_denied")
    detached = enrollment["executor"] == "deeptutor"
    check(not enrollment["frozen"] and (detached or enrollment["stage"] != "checking"))
    row = one(
        db,
        """SELECT o.id,d.revision,d.decision FROM learning_observations o
        JOIN decision_revisions d ON d.observation=o.id
        JOIN learning_submissions s ON s.id=o.submission JOIN learning_attempts a ON a.id=s.attempt
        WHERE a.enrollment=%s AND o.submission=%s AND o.criterion=%s ORDER BY d.revision DESC LIMIT 1 FOR UPDATE OF o""",
        (eid, sid, criterion),
    )
    check(row["revision"] == revision)
    if correction is not None and (
        correction.criterionId != criterion
        or correction.revision != row["decision"]["revision"]
        or correction.assistance != row["decision"]["assistance"]
        or correction.uncertain
    ):
        raise Failure(422, "invalid_input")
    verified_correction = False
    if correction is not None and clarification is not None:
        from .meeting_review import clarification_evidence

        evidence = clarification_evidence(db, sid, criterion, row["decision"], clarification)
        if evidence is None or correction.level != evidence.level:
            raise Failure(422, "invalid_input")
        verified_correction = True
    elif correction is not None and (row["decision"].get("uncertain") or (
            correction.level == "complete" and row["decision"]["level"] != "complete")):
        from .meeting_review import disagreement_evidence

        evidence = disagreement_evidence(db, sid, criterion, row["decision"])
        if evidence is None or correction.level != evidence.level:
            raise Failure(422, "invalid_input")
        verified_correction = True
    decision = correction.model_dump() if correction else row["decision"]
    db.execute(
        """INSERT INTO decision_revisions(observation,revision,decision,status,reason)
        VALUES(%s,%s,%s,%s,%s)""",
        (
            row["id"],
            revision + 1,
            Jsonb(decision),
            "current" if correction else "revoked",
            reason,
        ),
    )
    db.execute(
        "UPDATE learning_credits SET stale=true WHERE observation=%s", (row["id"],)
    )
    if verified_correction and correction.level == "complete" and not correction.assistance:
        db.execute("""INSERT INTO learning_credits(observation,revision,enrollment,criterion)
            VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (row["id"], revision + 1, eid, criterion))
    if not detached:
        event(db, enrollment, "revision", {"observation": row["id"], "revision": revision + 1})
    return revision + 1
