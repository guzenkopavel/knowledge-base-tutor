"""Leased dispatch. Interrupted delivery always switches to outcome lookup."""

import os
from dataclasses import dataclass
from time import monotonic

from ..contracts import Failure
from ..engine import Result
from ..engine.routes import command, engine
from ..http.auth import authorize, require
from ..storage import E, J, Store, connect, digest, uid


@dataclass(frozen=True)
class Lease:
    op: str
    token: str
    owner: tuple
    eid: str
    rev: int
    grant: str
    action: str
    tries: int


def notify(db, op):
    if (
        os.getenv("COURSES_LIVE_DIALOGUE") == "1"
        and os.getenv("COURSES_WAIT_DISABLED") != "1"
    ):
        db.execute("SELECT pg_notify('course_operation', %s)", (digest(op),))


def timing(op, stage, seconds):
    if os.getenv("COURSES_TIMINGS") == "1":
        print("course_ms", digest(op)[:16], stage, round(seconds * 1000, 3), flush=True)


def claim():
    with connect() as db:
        row = db.execute("""SELECT op,app_id,tenant_id,subject_id,eid,actor_rev,grant_name,action,outbox.tries,extract(epoch from clock_timestamp()-available)::float8
         FROM outbox JOIN operations USING(op) WHERE available<=now()
         ORDER BY available FOR UPDATE OF outbox SKIP LOCKED LIMIT 1""").fetchone()
        if not row:
            return None
        op, app, tenant, subject, eid, rev, grant, action, tries, queued = row
        timing(op, "queue", queued)
        lease = Lease(
            op, uid(), (app, tenant, subject), eid, rev, grant, action, tries + 1
        )
        db.execute(
            "UPDATE outbox SET lease=%s,tries=tries+1,available=now()+interval '180 seconds' WHERE op=%s",
            (lease.token, op),
        )
        db.execute("UPDATE operations SET tries=tries+1 WHERE op=%s", (op,))
        return lease


def checked(db, l):
    actor = authorize(db, *l.owner, l.rev)
    require(actor, l.grant)
    s = Store(db, actor)
    e = s.load(l.eid, lock=True)
    row = db.execute(
        """SELECT generation,expected FROM operations JOIN outbox USING(op)
        WHERE op=%s AND lease=%s FOR UPDATE""",
        (l.op, l.token),
    ).fetchone()
    if not row:
        return None
    if (
        row != (e["generation"], e["version"] - 1)
        or e.get("pendingOperation") != l.op
        or not s.accessible(e["editionId"])
    ):
        raise Failure()
    return s, e


def dispatch(l, registry=engine):
    with connect() as db:
        pair = checked(db, l)
        if not pair:
            return Result(state="unknown")
        _s, e = pair
        payload = db.execute(
            "SELECT payload FROM evidence WHERE op=%s", (l.op,)
        ).fetchone()[0]
        route = db.execute(
            f"SELECT adapter FROM bindings WHERE {E} AND generation=%s AND active",
            (*l.owner, l.eid, e["generation"]),
        ).fetchone()[0]
        # checked() holds the operation and current lease until this TX commits.
        # Claiming a lease alone is not evidence of possible external execution.
        lookup = db.execute(
            "SELECT dispatch_started FROM outbox WHERE op=%s", (l.op,)
        ).fetchone()[0]
        if lookup:
            payload = dict(payload, originalAction=l.action)
        cmd = command(l.owner, e, l.op, "reconcile" if lookup else l.action, payload)
        db.execute("UPDATE outbox SET dispatch_started=true WHERE op=%s", (l.op,))
        db.execute("UPDATE operations SET state='processing' WHERE op=%s", (l.op,))
        notify(db, l.op)
    return registry(route).execute(cmd)


def defer(l, park=False, reason="unknown"):
    with connect() as db:
        delay = None if park or l.tries >= 5 else 2**l.tries
        if db.execute(
            "UPDATE outbox SET available=now()+%s*interval '1 second',lease=NULL WHERE op=%s AND lease=%s",
            (delay, l.op, l.token),
        ).rowcount:
            db.execute(
                """UPDATE operations SET state='reconciling',reason_code=%s,
                receipt=CASE WHEN receipt ? 'operationId' THEN receipt||'{"state":"reconciling"}'::jsonb ELSE receipt END
                WHERE op=%s""",
                (reason, l.op),
            )
            notify(db, l.op)


def finish(l, result, apply):
    if result.state in ("unknown", "requires_review"):
        defer(l, result.state == "requires_review", result.state)
        return
    with connect() as db:
        pair = checked(db, l)
        if not pair:
            return
        s, e = pair
        db.execute("INSERT INTO inbox VALUES (%s,%s)", (l.op, result.revision))
        data = db.execute(
            "SELECT payload FROM evidence WHERE op=%s", (l.op,)
        ).fetchone()[0]
        e.pop("pendingOperation")
        receipt = apply(s, e, l, result, data)
        s.save(e, l.action + "." + result.state, l.op)
        db.execute(
            "UPDATE evidence SET proof=%s WHERE op=%s", (J(result.model_dump()), l.op)
        )
        db.execute(
            "UPDATE operations SET state=%s,receipt=%s,completed_at=now() WHERE op=%s",
            (result.state, J(receipt), l.op),
        )
        db.execute("DELETE FROM outbox WHERE op=%s", (l.op,))
        notify(db, l.op)


def tick(apply, registry=engine):
    start = monotonic()
    lease = claim()
    if not lease:
        return False
    try:
        claimed = monotonic()
        timing(lease.op, "claim", claimed - start)
        result = dispatch(lease, registry)
        dispatched = monotonic()
        timing(lease.op, "dispatch", dispatched - claimed)
        finish(lease, result, apply)
        timing(lease.op, "finish", monotonic() - dispatched)
    except Exception as exc:  # noqa: BLE001 - redact upstream exceptions at service boundary
        # Avoid dumping student data or upstream response bodies.
        print("courses dispatch", lease.op, type(exc).__name__, flush=True)
        defer(
            lease,
            isinstance(exc, Failure) and exc.status in (403, 404),
            type(exc).__name__,
        )
    return True
