from ..contracts import Failure
from ..http.auth import require
from . import J, Store, U, digest, uid


def version(actual, expected):
    if expected is None:
        raise Failure(428, "version_required")
    if expected != actual:
        raise Failure(412, "stale_version")


def accept(s: Store, key, path, expected, body, grant, handler, eid=None):
    """TX1. Serialize absent keys too. A retry never reaches domain code."""
    require(s.actor, grant)
    fp = digest([path, expected, body])
    s.q("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (digest([s.u, key]),))
    e = s.load(eid, lock=True) if eid else None
    if e and not s.accessible(e["editionId"]):
        raise Failure()
    old = s.q(
        f"SELECT fingerprint,receipt,grant_name,eid FROM operations WHERE {U} AND key_hash=%s FOR UPDATE",
        (*s.u, digest(key)),
    ).fetchone()
    if old:
        if old[0] != fp:
            raise Failure(409, "key_reused")
        require(s.actor, old[2])
        if old[3]:
            current = s.load(old[3])
            if not s.accessible(current["editionId"]):
                raise Failure()
            if path.endswith("/enrollments"):
                from ..lesson import view

                return view(s, current)
        return old[1]
    if e:
        version(e["version"], expected)
    op = uid()
    s.q(
        """INSERT INTO operations(op,app_id,tenant_id,subject_id,key_hash,fingerprint,grant_name,actor_rev,eid,generation,expected,state,receipt)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'accepted','{}')""",
        (
            op,
            *s.u,
            digest(key),
            fp,
            grant,
            s.actor.revision,
            eid,
            e["generation"] if e else None,
            expected,
        ),
    )
    reply = handler(s, e, op, body)
    pending = s.q("SELECT 1 FROM outbox WHERE op=%s", (op,)).fetchone()
    s.q(
        "UPDATE operations SET receipt=%s,state=%s,completed_at=CASE WHEN %s THEN NULL ELSE now() END WHERE op=%s",
        (J(reply), "accepted" if pending else "confirmed", bool(pending), op),
    )
    return reply


def receipt(s, *, op=None, key=None):
    clause = "op=%s" if op else "key_hash=%s"
    row = s.q(
        f"SELECT grant_name,eid,receipt,op,state FROM operations WHERE {U} AND "
        + clause,
        (*s.u, op or digest(key)),
    ).fetchone()
    if not row:
        raise Failure()
    require(s.actor, row[0])
    if row[1] and not s.accessible(s.load(row[1])["editionId"]):
        raise Failure()
    if "operationId" in row[2]:
        return row[2]
    return {"operationId": row[3], "state": row[4], "enrollmentId": row[1]}
