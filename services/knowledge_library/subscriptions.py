"""A cursor belongs to exactly one product, principal, tenant and delegated user."""

from . import catalog
from .access import identity, missing
from .auth import Failure


def stream(db, actor, sub):
    row = db.execute(
        """SELECT cursor FROM subscriptions WHERE id=%s AND app=%s AND tenant=%s
        AND principal=%s AND subject=%s""",
        (sub, actor.app, actor.tenant, actor.principal, actor.subject),
    ).fetchone()
    if not row:
        missing()
    return row[0]


def events(db, actor, sub, after):
    cursor = stream(db, actor, sub)
    if after > cursor:
        raise Failure(409, "cursor_expired")
    rows = db.execute(
        """SELECT sequence,event_id,kind,collection,object_id,revision FROM library_events
        WHERE subscription=%s AND sequence>%s AND sequence<=%s ORDER BY sequence LIMIT 1000""",
        (sub, after, cursor),
    ).fetchall()
    result = []
    for seq, eid, kind, cid, oid, revision in rows:
        if seq != after + 1:
            raise Failure(409, "cursor_expired")
        result.append(
            {
                "version": 1,
                "sequence": seq,
                "eventId": str(eid),
                "type": kind,
                "collectionId": cid,
                "objectId": oid,
                "revision": revision,
            }
        )
        after = seq
    if after < cursor and not rows:
        raise Failure(409, "cursor_expired")
    return {"events": result, "nextCursor": after, "hasMore": after < cursor}


def watch(db, actor, sub, ref, seen):
    triple = identity(ref)
    if triple in seen:
        return
    seen.add(triple)
    doc, _, _ = catalog.authorized(db, actor, ref, "discover")
    db.execute(
        "INSERT INTO watches VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING", (sub, *triple)
    )
    for dep in doc.get("dependencies", []):
        watch(db, actor, sub, dep, seen)
    for source, _ in catalog.evidence(doc):
        watch(db, actor, sub, source, seen)


def snapshot(db, actor, sub, requests):
    cursor = stream(db, actor, sub)
    result = []
    seen = set()
    for index, request in enumerate(requests):
        ref = request["ref"]
        entry = catalog.resolve(db, actor, {**request, "refs": [ref]})["items"][0]
        if entry["status"] == "available":
            if "discover" in entry["item"]["access"]["rights"]:
                watch(db, actor, sub, ref, seen)
                # Graph reviews can add evidence after the immutable revision
                # was imported. Track only endpoints visible in this projection.
                for proof in entry.get("knowledge", {}).get("evidence", []):
                    watch(db, actor, sub, proof["source"], seen)
                for relation in entry.get("relations", []):
                    link = relation["link"]
                    if link["role"] == "evidence" and link["to"] == ref:
                        watch(db, actor, sub, link["from"], seen)
            else:
                db.execute(
                    "INSERT INTO watches VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (sub, *identity(ref)),
                )
        result.append({**entry, "index": index})
    return {"sequence": cursor, "items": result}
