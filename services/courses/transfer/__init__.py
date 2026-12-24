"""Transfer is a fenced import. The enrollment and its history never leave Courses."""

from .. import lesson
from ..contracts import Failure
from ..engine import Snapshot
from ..engine.routes import engine
from ..storage import E, J, U, digest, one, uid
from ..storage.commands import version


def snapshot(s, e):
    m = s.edition(e["editionId"])
    c = e.get("current")
    attempts = [
        {
            "attemptId": a["attemptId"],
            "activityId": a["activity"],
            "status": a["state"],
            "previousId": a.get("previousId"),
            "revision": a["revision"],
            "assisted": a["assisted"],
            "due": a.get("due", {}),
        }
        for a in e["attempts"]
    ]
    # No text of answers, review comments, sample solutions, private receipts or model traces.
    results = []
    for aid, rev, op, detail in s.q(
        f"SELECT aid,revision,op,result FROM verdicts WHERE {E} ORDER BY aid,revision",
        (*s.u, e["enrollmentId"]),
    ):
        results.append(
            {
                "attemptId": aid,
                "revision": rev,
                "operationId": op,
                "result": detail.get("result"),
                "due": detail.get("due"),
                "invalidated": "result" not in detail,
            }
        )
    snap = {
        "schemaVersion": "1",
        "enrollmentId": e["enrollmentId"],
        "edition": m["edition"],
        "editionId": e["editionId"],
        "manifestDigest": digest(m),
        "generation": e["generation"],
        "lastSeq": e["version"],
        "stage": e["state"],
        "materials": {l["source"]["id"]: digest(l["source"]) for l in m["lessons"]},
        "goals": m["goals"],
        "criteria": m["criteria"],
        "nextActivityId": e["nextActivityId"],
        "lessonId": e["lessonId"],
        "paused": e["paused"],
        "current": None
        if not c
        else {
            "activityId": c["activity"],
            "attemptId": c["attemptId"],
            "deliveryId": c["deliveryId"],
            "shown": c["shown"],
            "digest": c["digest"],
            "assistance": c["assistance"],
        },
        "attempts": attempts,
        "assistance": e["assistance"],
        "results": results,
        "due": e["due"],
    }
    return Snapshot.model_validate(snap).model_dump(mode="json")


def public(t):
    return {k: t[k] for k in ("transferId", "version", "state", "diff")}


def read(s, tid, lock=False):
    return one(
        s.q(
            f"SELECT doc FROM transfers WHERE {U} AND tid=%s"
            + (" FOR UPDATE" if lock else ""),
            (*s.u, tid),
        )
    )


def report(s, tid):
    return public(read(s, tid))


def save(s, t, state):
    t.update(state=state, version=t["version"] + 1)
    s.q(
        f"UPDATE transfers SET state=%s,doc=%s WHERE {U} AND tid=%s",
        (state, J(t), *s.u, t["transferId"]),
    )
    return public(t)


def begin(s, e, op, target, undo=None):
    if (
        e.get("pendingOperation")
        or e.get("transferId")
        or e.get("blocked")
        or e["state"] in ("provisioning", "unavailable")
    ):
        raise Failure(409, "active_attempt")
    engine(target)
    k = (*s.u, e["enrollmentId"])
    source = one(
        s.q(
            f"SELECT adapter FROM bindings WHERE {E} AND active AND generation=%s",
            (*k, e["generation"]),
        )
    )
    if source == target:
        raise Failure(409, "same_route")
    generation = one(s.q(f"SELECT max(generation)+1 FROM bindings WHERE {E}", k))
    s.q(
        "INSERT INTO bindings VALUES (%s,%s,%s,%s,%s,%s,false,'staged')",
        (*k, generation, target),
    )
    prev = read(s, undo) if undo else None
    immediate = prev and prev.get("commitSeq") == e["version"]
    tid = uid()
    e["transferId"] = tid
    s.save(e, "rollback.requested" if undo else "transfer.requested", op)
    snap = snapshot(s, e)
    t = {
        "transferId": tid,
        "version": 1,
        "state": "requested",
        "eid": e["enrollmentId"],
        "source": source,
        "target": target,
        "access": s.actor.revision,
        "newGeneration": generation,
        "snapshot": snap,
        "checksum": digest(snap),
        "undo": undo,
        "diff": ["writes_frozen"],
        "replacementId": uid(),
    }
    if immediate:
        t["prior"] = prev["snapshot"]
        if prev.get("savedCard"):
            t["restoreCard"] = prev["savedCard"]
    s.q("INSERT INTO transfers VALUES (%s,%s,%s,%s,%s,'requested',%s)", (*k, tid, J(t)))
    return public(t)


def prepare(s, e, op, body):
    return begin(s, e, op, body["target"])


def fresh(s, e, t):
    return (
        e.get("transferId") == t["transferId"]
        and s.actor.revision == t["access"]
        and s.accessible(e["editionId"])
        and digest(snapshot(s, e)) == t["checksum"]
    )


def move(s, _, op, body, tid, expected):
    eid = read(s, tid)["eid"]
    e = s.load(eid, lock=True)
    t = read(s, tid, True)
    version(t["version"], expected)
    k = (*s.u, eid)
    action = body["action"]
    if not s.accessible(e["editionId"]):
        raise Failure()
    s.q(
        "UPDATE operations SET eid=%s,generation=%s WHERE op=%s",
        (eid, e["generation"], op),
    )
    if action == "rollback":
        # A transient staging failure leaves the reverse transfer fenced. The
        # same target, generation and action keys must be reused on recovery.
        if (
            t.get("undo")
            and t["state"] == "blocked"
            and t.get("diff") == ["adapter_unavailable"]
        ):
            if not fresh(s, e, t) or e["generation"] != t["snapshot"]["generation"]:
                raise Failure(412, "stale_version")
            for field in ("lease", "until", "replacement"):
                t.pop(field, None)
            t["diff"] = ["writes_frozen"]
            return save(s, t, "requested")
        if t["state"] != "committed" or t["newGeneration"] != e["generation"]:
            raise Failure(409, "unavailable")
        return begin(s, e, op, t["source"], tid)
    if action == "cancel":
        if e.get("transferId") != tid or e["generation"] != t["snapshot"]["generation"]:
            raise Failure(412, "stale_version")
        if t.get("undo") or t["state"] == "staging":
            raise Failure(409, "requires_review")
        s.q(
            f"UPDATE bindings SET cleanup='pending' WHERE {E} AND generation=%s",
            (*k, t["newGeneration"]),
        )
        e.pop("transferId")
        s.save(e, "transfer.cancelled", op)
        return save(s, t, "cancelled")
    if not fresh(s, e, t):
        raise Failure(412, "stale_version")
    if action != "commit" or t["state"] != "verified":
        raise Failure(409, "requires_review")
    if not s.q(
        f"UPDATE bindings SET active=false,cleanup='retained',retained_until=now()+interval '7 days' WHERE {E} AND generation=%s AND active",
        (*k, e["generation"]),
    ).rowcount:
        raise Failure(409, "stale_version")
    if not s.q(
        f"UPDATE bindings SET active=true,cleanup=NULL WHERE {E} AND generation=%s AND cleanup='staged'",
        (*k, t["newGeneration"]),
    ).rowcount:
        raise Failure(409, "stale_version")
    e["generation"] = t["newGeneration"]
    if t.get("restoreCard"):
        current = next(
            a for a in e["attempts"] if a["attemptId"] == e["current"]["attemptId"]
        )
        current["state"] = "replaced"
        lesson.persist(s, e, current)
        c = t["restoreCard"]
        old = next(a for a in e["attempts"] if a["attemptId"] == c["attemptId"])
        old["state"] = "open" if c["shown"] else "awaiting_display"
        lesson.persist(s, e, old)
        e.update(current=c, nextActivityId=c["activity"])
    if t.get("replacement"):
        t["savedCard"] = e["current"]
        aid = e["current"]["attemptId"]
        old = next(a for a in e["attempts"] if a["attemptId"] == aid)
        old["state"] = "replaced"
        lesson.persist(s, e, old)
        lesson.open_card(s, e, t["replacement"], t["replacementId"], aid)
        e["paused"] = t["snapshot"]["paused"]
    e.pop("transferId")
    s.save(e, "transfer.committed", op)
    t["commitSeq"] = e["version"]
    if t["undo"]:
        prev = read(s, t["undo"], True)
        save(s, prev, "rolled_back")
    return save(s, t, "committed")
