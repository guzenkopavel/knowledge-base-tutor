"""Revocation hints accelerate invalidation. Library still owns every positive decision."""

from psycopg.types.json import Jsonb

from services.knowledge_library.auth import Failure as LibraryFailure

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import connect
from .library import matches, request_for

OWNER = "app_id=%s AND tenant_id=%s AND subject_id=%s AND subscription=%s"


def stream(db, actor, sub, *, lock=False):
    require(authorize(db, *actor.owner, actor.revision), "learn")
    params = (*actor.owner, sub)
    row = db.execute(
        f"SELECT cursor FROM learning_streams WHERE {OWNER}"
        + (" FOR UPDATE" if lock else ""),
        params,
    ).fetchone()
    if not row:
        raise Failure()
    return row[0]


def track(db, actor, sub, target, kind, placement, dependencies=()):
    require(authorize(db, *actor.owner, actor.revision), "learn")
    params = (*actor.owner, sub)
    db.execute(
        "INSERT INTO learning_streams(app_id,tenant_id,subject_id,subscription) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        params,
    )
    for ref in (placement["resource"], placement["knowledge"], *dependencies):
        db.execute(
            """INSERT INTO learning_dependencies VALUES(%s,%s,%s,%s,%s,%s,%s,%s,true)
            ON CONFLICT DO NOTHING""",
            (*params, target, kind, Jsonb(ref), Jsonb(placement)),
        )


def accept(db, actor, sub, events):
    cursor = stream(db, actor, sub, lock=True)
    params = (*actor.owner, sub)
    for message in events:
        seq = message["sequence"]
        if seq <= cursor:
            continue
        if seq != cursor + 1:
            raise Failure(409, "incomplete_mapping")
        inserted = db.execute(
            "INSERT INTO learning_received VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (*params, message["eventId"], seq),
        )
        if not inserted.rowcount:
            raise Failure(409, "incomplete_mapping")
        db.execute(
            f"""UPDATE learning_dependencies SET stale=true WHERE {OWNER}
            AND (target,kind) IN (SELECT target,kind FROM learning_dependencies WHERE {OWNER}
              AND ref->>'collectionId'=%s AND ref->>'objectId'=%s AND ref->>'revision'=%s)""",
            (
                *params,
                *params,
                message["collectionId"],
                message["objectId"],
                str(message["revision"]),
            ),
        )
        cursor = seq
    db.execute(
        f"UPDATE learning_streams SET cursor=%s WHERE {OWNER}", (cursor, *params)
    )
    return cursor


def reconcile(actor, client, sub):
    with connect() as db:
        before = stream(db, actor, sub)
        rows = db.execute(
            f"""SELECT DISTINCT target,kind,placement FROM learning_dependencies
            WHERE {OWNER} ORDER BY target,kind""",
            (*actor.owner, sub),
        ).fetchall()
    if not rows:
        return before
    snapshots = []
    for start in range(0, len(rows), 50):
        batch = rows[start : start + 50]
        requests = []
        for _, _, p in batch:
            requests.extend(
                [
                    request_for(p),
                    {
                        "ref": p["knowledge"],
                        "format": "text",
                        "purpose": p["purpose"],
                        "role": "topic",
                    },
                ]
            )
        snapshots.append(client.call("snapshot", {"items": requests}, id=sub))
    watermark = min(s["sequence"] for s in snapshots)
    items = [entry for snap in snapshots for entry in snap["items"]]
    with connect() as db:
        if stream(db, actor, sub, lock=True) != before or watermark < before:
            raise Failure(409, "version_conflict")
        params = (*actor.owner, sub)
        for i, (target, kind, p) in enumerate(rows):
            entry = items[2 * i]
            valid = matches(entry, p) and items[2 * i + 1]["status"] == "available"
            if valid:
                knowledge = items[2 * i + 1]
                sources = [
                    proof["source"]
                    for proof in knowledge.get("knowledge", {}).get("evidence", [])
                ]
                sources.extend(
                    r["link"]["from"]
                    for r in knowledge.get("relations", [])
                    if r["link"]["role"] == "evidence"
                    and r["link"]["to"] == p["knowledge"]
                )
                track(
                    db,
                    actor,
                    sub,
                    target,
                    kind,
                    p,
                    [*entry.get("dependencies", []), *sources],
                )
            db.execute(
                f"""UPDATE learning_dependencies SET stale=%s WHERE {OWNER}
                AND target=%s AND kind=%s AND placement=%s""",
                (not valid, *params, target, kind, Jsonb(p)),
            )
        db.execute(
            f"UPDATE learning_streams SET cursor=%s WHERE {OWNER}", (watermark, *params)
        )
    return watermark


def catch_up(actor, client, sub):
    while True:
        with connect() as db:
            pos = stream(db, actor, sub)
        try:
            reply = client.call("events", id=sub, after=pos)
            with connect() as db:
                pos = accept(db, actor, sub, reply["events"])
        except (Failure, LibraryFailure) as error:
            if error.status != 409:
                raise
            return reconcile(actor, client, sub)
        if not reply["hasMore"]:
            return pos
