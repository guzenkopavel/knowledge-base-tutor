"""Operator boundary for v2 executor transfers. No browser-supplied target state."""

import os
from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from services.knowledge_library.auth import Failure as LibraryFailure

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import connect, digest, uid
from . import appsec, motion, progress, session, work
from .executor import gateway
from .methods import _graph
from .port import Result, Snapshot
from .work import check, one

PROVIDERS = ("native", "portable")


def operator(db, actor, eid):
    require(authorize(db, *actor.owner, actor.revision), "transfer")
    return work.owner(db, actor, eid)


def snapshot(db, actor, eid):
    """Build from Courses only. Use deterministic ordering even after import."""
    e, ed, a, step = session.context(db, actor, eid)
    method = session.policy(db, actor, step)
    state, manifest = e["state"], ed["manifest"]
    attempts = []
    for (
        aid,
        sid,
        variant,
        revision,
        mode,
        rev,
        criteria,
        assistance,
        family,
        submission,
        submitted,
        context,
    ) in db.execute(
        """SELECT a.id,a.step,a.variant,a.variant_revision,a.mode,a.work_revision,
        a.criteria,a.assistance,a.family,s.id,s.work_revision,a.context FROM learning_attempts a
        LEFT JOIN learning_submissions s ON s.attempt=a.id WHERE enrollment=%s ORDER BY a.created,a.id""",
        (eid,),
    ):
        attempts.append(
            {
                "attemptId": aid,
                "stepId": sid,
                "variantId": variant,
                "variantRevision": revision,
                "mode": mode,
                "workRevision": rev,
                "family": family,
                "submissionId": submission,
                "submittedRevision": submitted,
                "clarifies": context.get("clarifies"),
                "exposure": context.get("exposure"),
                "methodId": context.get("method", {}).get("id"),
                "methodRevision": context.get("method", {}).get("revision"),
                "criteria": [
                    {
                        "criterionId": k,
                        "revision": v,
                        "assistance": assistance.get(k, []),
                    }
                    for k, v in sorted(criteria.items())
                ],
            }
        )
    deliveries = []
    for aid, pid, resource, helps in db.execute(
        """SELECT p.attempt,p.placement,p.resource,p.assistance FROM learning_presentations p
           JOIN learning_attempts a ON a.id=p.attempt WHERE a.enrollment=%s
           ORDER BY p.shown,p.attempt,p.placement""",
        (eid,),
    ):
        deliveries.append(
            {
                "deliveryId": digest([aid, pid]),
                "attemptId": aid,
                "resourceId": resource["objectId"],
                "revision": resource["revision"],
                "kind": manifest["placements"][pid]["role"],
                "state": "delivered",
                "helpedCriteria": helps,
            }
        )
    records = progress._read(db, actor)
    target = records[eid]
    decisions = [
        {
            "submissionId": row["submission"],
            "attemptId": row["attempt"],
            "revision": row["revision"],
            "status": "superseded"
            if row["latest"] != row["revision"]
            else row["status"],
            "evidenceIds": [row["observation"]],
            "reasonCode": digest(row["reason"]),
            "observations": [row["decision"]],
        }
        for row in target.rows
    ]
    goals = progress.score(
        manifest, progress._sources(records, target), datetime.now(UTC)
    )
    due = {
        proof.observationId: proof.expires
        for goal in goals
        for skill in goal.criteria
        for proof in skill.history
        if proof.enrollmentId == eid and proof.expires
    }
    pending = [
        {"operationId": op, "stepId": sid, "state": status}
        for op, sid, status in db.execute(
            """SELECT operation,command->'attempt'->>'stepId',status FROM outbox_v2 WHERE enrollment=%s
        AND status IN ('queued','sent','unknown','review') ORDER BY created,operation""",
            (eid,),
        )
    ]
    last, skipped = db.execute(
        """SELECT coalesce(max(seq),0),
        array_agg(payload->>'attempt' ORDER BY seq) FILTER (WHERE kind='skip')
        FROM learning_events WHERE enrollment=%s""",
        (eid,),
    ).fetchone()
    return Snapshot(
        schemaVersion="2",
        scope={
            "app": actor.app,
            "tenant": actor.tenant,
            "subject": actor.subject,
            "enrollmentId": eid,
        },
        generation=e["generation"],
        stateVersion=e["version"],
        editionId=e["edition_id"],
        manifestDigest=digest(manifest),
        lastSeq=last,
        goals=sorted(manifest["goals"]),
        materials={
            k: p["resource"]["revision"] for k, p in manifest["placements"].items()
        },
        lessonOrder=list(_graph(manifest)),
        currentStep=state["step"],
        stage=e["stage"],
        prompt=state.get("prompt"),
        resumeStage=state.get("previous"),
        outcome=state.get("outcome"),
        paused=e["stage"] == "paused",
        currentAttempt=a["id"],
        skipped=skipped or [],
        method={
            "methodId": step["method"]["id"],
            "revision": step["method"]["revision"],
            "phase": method.phase,
            "remaining": state["remaining"],
            "trainingConsent": a["mode"] == "training",
        },
        attempts=attempts,
        deliveries=deliveries,
        decisions=decisions,
        due=due,
        operations=pending,
    )


class Adapter:
    """Only exact imports are supported. Never mint a replacement for an unknown result."""

    subjects = frozenset({"motion.v1", "appsec.v1"})
    views = frozenset({"text", "graph", "ruler"})
    languages = frozenset({"ru", "en"})
    versions = frozenset({"2"})

    def restore(self, source, manifest):
        if (
            source.schemaVersion not in self.versions
            or not set(manifest["requiredCapabilities"]) <= self.subjects | self.views
            or not {s["type"] for s in manifest["steps"].values()} <= self.subjects
            or not {p["language"] for p in manifest["placements"].values()}
            <= self.languages
        ):
            raise ValueError("incompatible executor")
        return Snapshot.model_validate_json(source.model_dump_json())


def execute(db, enrollment, command, key):
    """Second adapter with a private receipt index, sharing only the domain rules."""
    local = enrollment["executor_binding"]
    row = one(
        db,
        "SELECT snapshot,initial_digest FROM learning_executor_bindings WHERE local_id=%s",
        (local,),
    )
    source = Snapshot.model_validate(row["snapshot"])
    check(
        digest(row["snapshot"]) == row["initial_digest"]
        and source.scope == command.scope
        and source.generation + 1 == command.generation
        and source.editionId == command.editionId
        and source.stateVersion < command.stateVersion
        and command.attempt.stepId in source.lessonOrder
    )
    fingerprint = digest(command.model_dump())
    known = db.execute(
        "SELECT request_digest,result FROM learning_executor_results WHERE binding=%s AND operation=%s",
        (local, command.operationId),
    ).fetchone()
    if known:
        check(known[0] == fingerprint)
        return Result.model_validate(known[1])
    if command.subjectType == "motion.v1":
        result = motion.evaluate(command, key)
    else:
        result = appsec.evaluate(command, key)
    result.verify(command)
    db.execute(
        """INSERT INTO learning_executor_results(binding,operation,request_digest,result)
        VALUES(%s,%s,%s,%s)""",
        (local, command.operationId, fingerprint, Jsonb(result.model_dump())),
    )
    return result


def authorized(actor, manifest, access):
    try:
        with access(actor) as lib:
            placements = manifest["placements"]
            valid = lib.inspect(placements)
            return all(valid.get(k) for k, p in placements.items() if p["mandatory"])
    except (LibraryFailure, Failure, OSError):
        return False


def report(db, actor, eid, transfer):
    operator(db, actor, eid)
    return one(
        db,
        """SELECT id,source,target,generation,version,boundary,rollback_of,
        state,report,retries,created,finished FROM learning_transfers WHERE enrollment=%s AND id=%s""",
        (eid, transfer),
    )


def replay(db, actor, eid, key, fingerprint):
    previous = db.execute(
        """SELECT id,fingerprint FROM learning_transfers
       WHERE enrollment=%s AND request_key=%s""",
        (eid, key),
    ).fetchone()
    if previous:
        if previous[1] != fingerprint:
            raise Failure(409, "key_conflict")
        db.execute(
            "UPDATE learning_transfers SET retries=retries+1 WHERE id=%s",
            (previous[0],),
        )
        return report(db, actor, eid, previous[0])


def prepare(
    actor, eid, version, target, key, *, rollback_of=None, adapter=None, access=gateway
):
    if target not in PROVIDERS or not key:
        raise Failure(422, "invalid_input")
    fingerprint = digest([version, target, rollback_of])
    with connect() as db:
        e = operator(db, actor, eid)
        previous = replay(db, actor, eid, key, fingerprint)
        if previous:
            return previous
        if os.getenv("COURSES_LEARNING_READONLY") == "1" and not rollback_of:
            raise Failure(409, "paused")
        check(e["version"] == version and not e["frozen"] and e["executor"] != target)
        # Reconciliation must remain runnable. The checking stage already
        # prohibits dependent commands; freezing now would deadlock the worker.
        if e["stage"] == "checking":
            raise Failure(409, "paused")
        origin = None
        if rollback_of:
            origin = report(db, actor, eid, rollback_of)
            check(
                origin["state"] == "switched"
                and origin["source"] == target
                and origin["generation"] + 1 == e["generation"]
            )
        _, ed, _, _ = session.context(db, actor, eid)
    rights = authorized(actor, ed["manifest"], access)
    with connect() as db:
        e = operator(db, actor, eid)
        previous = replay(db, actor, eid, key, fingerprint)
        if previous:
            return previous
        if os.getenv("COURSES_LEARNING_READONLY") == "1" and not rollback_of:
            raise Failure(409, "paused")
        check(e["version"] == version and not e["frozen"] and e["executor"] != target)
        source = snapshot(db, actor, eid)
        if any(o.state != "review" for o in source.operations):
            raise Failure(409, "paused")
        try:
            restored = (adapter or Adapter()).restore(
                source.model_copy(deep=True), ed["manifest"]
            )
            mismatch = [
                k
                for k in Snapshot.model_fields
                if getattr(restored, k) != getattr(source, k)
            ]
        except ValueError:
            mismatch = ["capabilities"]
        if not rights:
            mismatch.append("rights")
        delta = bool(origin and version > origin["version"] + 1)
        state = ("paused" if delta else "rejected") if mismatch else "prepared"
        ident = uid()
        detail = {
            "schema": "2",
            "mismatch": mismatch,
            "delta": delta,
            "digest": digest(source.model_dump()),
            "step": source.currentStep,
            "goals": source.goals,
            "materials": source.materials,
            "rights": rights,
            "due": source.due,
            "attempts": len(source.attempts),
            "decisions": len(source.decisions),
            "excluded": ["audio", "private_profile", "work_text", "evaluation_keys"],
        }
        db.execute(
            """INSERT INTO learning_transfers(id,enrollment,request_key,fingerprint,source,target,
            generation,version,boundary,rollback_of,state,report,finished)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s THEN clock_timestamp() END)""",
            (
                ident,
                eid,
                key,
                fingerprint,
                e["executor"],
                target,
                e["generation"],
                version,
                source.lastSeq,
                rollback_of,
                state,
                Jsonb(detail),
                state == "rejected",
            ),
        )
        if state != "rejected":
            db.execute(
                "UPDATE learning_enrollments SET frozen=true WHERE id=%s", (eid,)
            )
            db.execute(
                "UPDATE learning_voice_grants SET closed=true WHERE enrollment=%s",
                (eid,),
            )
        if state == "prepared":
            db.execute(
                """INSERT INTO learning_executor_bindings(transfer,snapshot,initial_digest)
                VALUES(%s,%s,%s)""",
                (ident, Jsonb(restored.model_dump()), detail["digest"]),
            )
        return report(db, actor, eid, ident)


def finish(actor, eid, ident, *, cancel=False, access=gateway):
    with connect() as db:
        t = report(db, actor, eid, ident)
        if t["state"] not in {"prepared", "paused"}:
            return t
        _, ed, _, _ = session.context(db, actor, eid)
    rights = authorized(actor, ed["manifest"], access)
    with connect() as db:
        e = operator(db, actor, eid)
        t = report(db, actor, eid, ident)
        if t["state"] not in {"prepared", "paused"}:
            return t
        check(
            e["frozen"]
            and e["version"] == t["version"]
            and e["generation"] == t["generation"]
        )
        detail = t["report"]
        source = snapshot(db, actor, eid)
        check(
            source.lastSeq == t["boundary"]
            and digest(source.model_dump()) == detail["digest"]
        )
        if not rights:
            raise Failure(409, "paused")
        if (
            not cancel
            and not t["rollback_of"]
            and os.getenv("COURSES_LEARNING_READONLY") == "1"
        ):
            raise Failure(409, "paused")
        if cancel:
            if detail["delta"]:
                raise Failure(409, "paused")
            db.execute(
                "DELETE FROM learning_executor_bindings WHERE transfer=%s", (ident,)
            )
            state = "cancelled"
        else:
            if t["state"] == "paused":
                restored = Adapter().restore(source, ed["manifest"])
                db.execute(
                    """INSERT INTO learning_executor_bindings(transfer,snapshot,initial_digest)
                    VALUES(%s,%s,%s)""",
                    (ident, Jsonb(restored.model_dump()), detail["digest"]),
                )
            local = one(
                db,
                "SELECT local_id,snapshot,initial_digest FROM learning_executor_bindings WHERE transfer=%s FOR UPDATE",
                (ident,),
            )
            if (
                local["snapshot"] != source.model_dump()
                or local["initial_digest"] != detail["digest"]
            ):
                raise Failure(409, "incomplete_mapping")
            detail["verifiedDigest"] = digest(local["snapshot"])
            detail["rights"] = True
            # Native executes directly on the authoritative Courses record.
            assigned = local["local_id"] if t["target"] == "portable" else None
            e["generation"] += 1
            db.execute(
                """UPDATE learning_enrollments SET executor=%s,generation=%s,executor_binding=%s
                WHERE id=%s""",
                (t["target"], e["generation"], assigned, eid),
            )
            if assigned is None:
                db.execute(
                    "DELETE FROM learning_executor_bindings WHERE transfer=%s", (ident,)
                )
            if e["executor_binding"]:
                db.execute(
                    "DELETE FROM learning_executor_bindings WHERE local_id=%s",
                    (e["executor_binding"],),
                )
            state = "switched"
        db.execute("UPDATE learning_enrollments SET frozen=false WHERE id=%s", (eid,))
        if state == "switched":
            e["frozen"] = False
            work.event(
                db,
                e,
                "executor-switch",
                {"transfer": ident, "generation": e["generation"]},
            )
        db.execute(
            "UPDATE learning_transfers SET state=%s,report=%s,finished=clock_timestamp() WHERE id=%s",
            (state, Jsonb(detail), ident),
        )
        return report(db, actor, eid, ident)
