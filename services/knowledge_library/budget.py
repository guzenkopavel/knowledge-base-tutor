"""Transactional enrichment requests. The worker alone reserves and spends."""

from uuid import uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import catalog
from .access import access, identity, missing
from .auth import Failure


def require_published(db, actor, ref, purpose):
    if purpose == "review":
        return
    if db.execute(
        """SELECT 1 FROM library_work WHERE result->>'collectionId'=%s
        AND result->>'objectId'=%s AND result->>'revision'=%s AND state<>'confirmed'""",
        (*identity(ref)[:2], str(ref["revision"])),
    ).fetchone():
        missing()


def reviewed(db, actor, body):
    if body["action"] not in {"approve", "reject", "suspend"}:
        return
    ref = body["ref"]
    with db.cursor(row_factory=dict_row) as cursor:
        work = cursor.execute(
            """SELECT * FROM library_work WHERE result->>'collectionId'=%s
            AND result->>'objectId'=%s AND result=%s AND state IN ('review','confirmed') FOR UPDATE""",
            (*identity(ref)[:2], Jsonb(ref)),
        ).fetchone()
    if not work:
        return
    link = work["candidate"].get("linkId")
    if body.get("linkId") != link or body["purpose"] != work["request"]["purpose"]:
        return
    if body["action"] == "approve":
        if not current(db, work):
            raise Failure(409, "stale_version")
        state = "confirmed"
    else:
        state = "rejected"
    db.execute("UPDATE library_work SET state=%s WHERE id=%s", (state, work["id"]))


def visible(db, actor, result):
    if "budgetVersion" in result:
        if "knowledge.budget" not in actor.permissions:
            missing()
        return result
    with db.cursor(row_factory=dict_row) as cursor:
        work = cursor.execute(
            """SELECT w.*,r.cancelled FROM library_requests r
           JOIN library_work w ON w.id=r.work WHERE (r.operation=%s OR r.cancellation=%s)
             AND w.app=%s AND w.tenant=%s AND w.principal=%s AND w.subject=%s""",
            (result["operationId"], result["operationId"], *_scope(actor)),
        ).fetchone()
    if not work:
        missing()
    _authority(db, actor, work["request"], check_current=False)
    return {"operationId": result["operationId"], **_projection(db, actor, work)}


def _scope(actor):
    return actor.app, actor.tenant, actor.principal, actor.subject


def _configure(db, actor, body):
    key = (actor.app, actor.tenant, body["budgetId"])
    parent = body.get("parentBudgetId")
    if parent == body["budgetId"]:
        raise Failure(422, "invalid_request")
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,3))", (str(key),))
    row = db.execute(
        """SELECT version,parent,spent+reserved FROM library_budgets
       WHERE (app,tenant,id)=(%s,%s,%s) FOR UPDATE""",
        key,
    ).fetchone()
    if (row[0] if row else 0) != body["expectedVersion"]:
        raise Failure(409, "stale_version")
    if row:
        if ("parentBudgetId" in body and parent != row[1]) or body["limitMicros"] < row[
            2
        ]:
            raise Failure(422, "invalid_request")
        db.execute(
            """UPDATE library_budgets SET ceiling=%s,version=version+1 WHERE
                 (app,tenant,id)=(%s,%s,%s)""",
            (body["limitMicros"], *key),
        )
    else:
        if (
            parent
            and not db.execute(
                """SELECT 1 FROM library_budgets
             WHERE (app,tenant,id)=(%s,%s,%s) AND parent IS NULL""",
                (*key[:2], parent),
            ).fetchone()
        ):
            missing()
        db.execute(
            """INSERT INTO library_budgets(app,tenant,id,parent,ceiling,version)
                VALUES (%s,%s,%s,%s,%s,1)""",
            (*key, parent, body["limitMicros"]),
        )
    # A quota change wakes deferred jobs. Skip leased rows to preserve lock order.
    db.execute(
        """UPDATE library_work SET available_at=now() WHERE id IN (
        SELECT id FROM library_work WHERE app=%s AND tenant=%s AND state='deferred'
        FOR UPDATE SKIP LOCKED)""",
        key[:2],
    )
    return {"budgetVersion": body["expectedVersion"] + 1}


def _authority(db, actor, body, *, check_current=True):
    from . import fragments, graph

    cid = body["collectionId"]
    grants, _ = access(db, actor, cid, "enrich")
    if "import" not in grants:
        missing()
    snapshots = []
    inputs = body["inputs"]
    refs = [*inputs, *([body["target"]] if "target" in body else [])]
    for ref in refs:
        if ref["collectionId"] != cid:
            raise Failure(422, "invalid_request")
        origin, rights, _ = catalog.authorized(db, actor, ref, "discover")
        if "store" not in rights:
            missing()
        if ref in inputs:
            if not {"derive", "model"} <= rights:
                missing()
            require_published(db, actor, ref, "derive")
            fragments.select(origin, ref, "model")
            if check_current:
                graph.require_approved(db, actor, ref, body["purpose"])
        elif check_current and origin["kind"] == "knowledge":
            graph.require_approved(db, actor, ref, body["purpose"])
        if (
            check_current
            and db.execute(
                """SELECT 1 FROM revisions WHERE collection=%s AND object_id=%s
                            AND revision>%s""",
                identity(ref),
            ).fetchone()
        ):
            raise Failure(409, "stale_version")
        snapshots.append([ref, sorted(rights)])
    return {"grants": sorted(grants), "inputs": snapshots}


def requester(db, work):
    from .auth import Actor

    row = db.execute(
        """SELECT c.permissions FROM credentials c
        JOIN credential_tenants t USING (app_id,credential_digest)
        WHERE app_id=%s AND t.tenant_id=%s AND principal=%s AND c.revoked_at IS NULL
        AND 'knowledge.enrich'=ANY(c.permissions)
        ORDER BY c.credential_digest LIMIT 1 FOR SHARE OF c,t""",
        (work["app"], work["tenant"], work["principal"]),
    ).fetchone()
    if not row:
        missing()
    if (
        work["subject"]
        and not db.execute(
            """SELECT 1 FROM service_subject_grants
        WHERE (app_id,tenant_id,principal,user_id)=(%s,%s,%s,%s) FOR SHARE""",
            (work["app"], work["tenant"], work["principal"], work["subject"]),
        ).fetchone()
    ):
        missing()
    return Actor(
        work["app"],
        work["tenant"],
        work["subject"],
        work["principal"],
        frozenset(row[0]),
    )


def current(db, work):
    if not db.execute(
        "SELECT 1 FROM library_requests WHERE work=%s AND NOT cancelled", (work["id"],)
    ).fetchone():
        return False
    try:
        return _authority(db, requester(db, work), work["request"]) == work["authority"]
    except Failure as exc:
        if exc.status not in {403, 404, 409}:
            raise
        return False


def _projection(db, actor, work):
    if work.get("cancelled"):
        return {"state": "cancelled"}
    result = {"state": work["state"]}
    if work["result"] and (
        work["state"] == "confirmed"
        or work["state"] == "review"
        and "knowledge.review" in actor.permissions
    ):
        try:
            catalog.authorized(
                db,
                actor,
                work["result"],
                "discover" if work["state"] == "confirmed" else "review",
            )
            result["ref"] = work["result"]
            if work["candidate"].get("linkId"):
                result["linkId"] = work["candidate"]["linkId"]
        except Failure as exc:
            if exc.status != 404 or work["state"] != "review":
                raise
    if "knowledge.budget" in actor.permissions:
        result["cost"] = {
            "budgetId": work["budget"],
            "workId": work["id"],
            "currency": "USD",
            "reservedMicros": work["reserved"],
            "chargedMicros": work["charged"],
        }
        if work["reason"]:
            result["reason"] = work["reason"]
    return result


def _enrich(db, actor, body, op):
    from .repository import digest

    request = {**body, "inputs": sorted(body["inputs"], key=digest)}
    authority = _authority(db, actor, request)
    if not db.execute(
        """SELECT 1 FROM library_budgets WHERE (app,tenant,id)=(%s,%s,%s)""",
        (actor.app, actor.tenant, body["budgetId"]),
    ).fetchone():
        missing()
    key = digest(
        [_scope(actor), authority, {k: v for k, v in request.items() if k != "signal"}]
    )
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,4))", (key,))
    with db.cursor(row_factory=dict_row) as cursor:
        work = cursor.execute(
            """SELECT * FROM library_work WHERE fingerprint=%s AND
            state IN ('accepted','deferred','running','unknown','review','confirmed') FOR UPDATE""",
            (key,),
        ).fetchone()
        if not work:
            work = cursor.execute(
                """INSERT INTO library_work
                (id,app,tenant,principal,subject,collection,budget,fingerprint,request,authority,state,provider_key)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'accepted',%s) RETURNING *""",
                (
                    uuid4().hex,
                    *_scope(actor),
                    request["collectionId"],
                    request["budgetId"],
                    key,
                    Jsonb(request),
                    Jsonb(authority),
                    uuid4().hex,
                ),
            ).fetchone()
    db.execute(
        "INSERT INTO library_requests(operation,work) VALUES (%s,%s)", (op, work["id"])
    )
    return _projection(db, actor, work)


def _cancel(db, actor, operation, op):
    with db.cursor(row_factory=dict_row) as cursor:
        work = cursor.execute(
            """SELECT w.*,r.cancelled FROM library_requests r JOIN library_work w
          ON r.work=w.id WHERE r.operation=%s AND (w.app,w.tenant,w.principal,w.subject)=(%s,%s,%s,%s)
          FOR UPDATE OF w,r""",
            (operation, *_scope(actor)),
        ).fetchone()
    if not work:
        missing()
    _authority(db, actor, work["request"], check_current=False)
    if work["cancelled"] or work["state"] in {"confirmed", "rejected", "stale"}:
        raise Failure(409, "stale_version")
    db.execute(
        "UPDATE library_requests SET cancelled=true,cancellation=%s WHERE operation=%s",
        (op, operation),
    )
    if not db.execute(
        "SELECT 1 FROM library_requests WHERE work=%s AND NOT cancelled", (work["id"],)
    ).fetchone() and (not work["dispatch_started"] or work["state"] == "review"):
        if work["reserved"]:
            adjust(db, work, -work["reserved"])
        db.execute(
            "UPDATE library_work SET state='cancelled',reserved=0 WHERE id=%s",
            (work["id"],),
        )
    return {"state": "cancelled"}


def execute(db, actor, operation, body, params, op):
    if operation == "setBudget":
        return _configure(db, actor, body)
    if operation == "cancel":
        return _cancel(db, actor, params["id"], op)
    if operation == "enrich":
        return _enrich(db, actor, body, op)
    raise Failure(422, "unsupported")


def adjust(db, work, reserve, charge=0):
    """Lock parent and child in one deterministic order, then adjust both or neither."""
    rows = db.execute(
        """SELECT id,ceiling-reserved-spent FROM library_budgets
         WHERE app=%s AND tenant=%s AND (id=%s OR id=(
             SELECT parent FROM library_budgets WHERE app=%s AND tenant=%s AND id=%s))
         ORDER BY id FOR UPDATE""",
        (work["app"], work["tenant"], work["budget"]) * 2,
    ).fetchall()
    if not rows or any(free < reserve + charge for _, free in rows):
        return False
    db.execute(
        """UPDATE library_budgets SET reserved=reserved+%s,spent=spent+%s
                  WHERE app=%s AND tenant=%s AND id=ANY(%s)""",
        (reserve, charge, work["app"], work["tenant"], [row[0] for row in rows]),
    )
    return True
