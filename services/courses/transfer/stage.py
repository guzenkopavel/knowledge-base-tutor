"""Staging uses short transactions around isolated external work."""

import time

from ..contracts import Failure
from ..engine.routes import command, engine
from ..http.auth import authorize, require
from ..rules import next_activity
from ..storage import E, J, Store, connect, digest, uid
from . import fresh, read, save


def acquire():
    with connect() as db:
        row = db.execute(
            """SELECT app_id,tenant_id,subject_id,doc FROM transfers
            WHERE state='requested' OR (state='staging' AND (doc->>'until')::float8<%s)
            FOR UPDATE SKIP LOCKED LIMIT 1""",
            (time.time(),),
        ).fetchone()
        if not row:
            return
        *owner, t = row
        try:
            s = Store(db, authorize(db, *owner, t["access"]))
            require(s.actor, "transfer")
            e = s.load(t["eid"])
            if not fresh(s, e, t):
                raise Failure()
        except Failure:
            db.execute(
                "UPDATE transfers SET state='blocked',doc=doc||%s WHERE tid=%s AND app_id=%s AND tenant_id=%s AND subject_id=%s",
                (
                    J(
                        {
                            "state": "blocked",
                            "version": t["version"] + 1,
                            "diff": ["access_changed"],
                        }
                    ),
                    t["transferId"],
                    *owner,
                ),
            )
            return
        t.update(lease=uid(), until=time.time() + 600)
        save(s, t, "staging")
        return tuple(owner), t, e, s.edition(e["editionId"])


def check(condition, reason):
    if not condition:
        raise Failure(409, reason)


def compare(owner, t, e, m, registry=engine):
    snap = t.get("prior", t["snapshot"])
    check(
        snap["editionId"] == e["editionId"] and snap["manifestDigest"] == digest(m),
        "edition_mismatch",
    )
    current = snap["current"]

    def call(target, action, **payload):
        with connect() as db:
            s = Store(db, authorize(db, *owner, t["access"]))
            require(s.actor, "transfer")
            check(
                s.accessible(e["editionId"])
                and read(s, t["transferId"]).get("lease") == t["lease"],
                "access_changed",
            )
        gen = t["newGeneration"] if target else e["generation"]
        key = digest([t["transferId"], t["checksum"], action, gen])
        result = registry(t["target" if target else "source"]).execute(
            command(owner, dict(e, generation=gen), key, action, payload)
        )
        if result.state == "unknown":
            raise Failure(503, "adapter_unavailable")
        check(result.state == "confirmed", action + "_unconfirmed")
        return result.data

    def matching(path, activity, attempt):
        check(
            path.get("activityId") == activity and path.get("attemptId") == attempt,
            "path_mismatch",
        )
        check(path.get("dueAt") == snap["due"], "schedule_mismatch")

    expected = snap["nextActivityId"]
    aid = current and current["attemptId"]
    if "prior" not in t:
        matching(call(False, "exportState"), expected, aid)
    data = {"snapshot": snap, "manifest": m}
    preview = call(True, "validateImport", **data)
    exact = preview.get("exact") is True
    check(not set(preview.get("differences", [])) - {"replace_current"}, "lossy_import")
    check(exact or current, "incompatible")
    restored = call(True, "restore", **data)
    verified = call(True, "verify", **data)
    check(
        all(
            x.get("exact") == exact
            and not set(x.get("differences", [])) - {"replace_current"}
            for x in (restored, verified)
        ),
        "import_mismatch",
    )
    diff = [
        "edition_equal",
        "goals_equal",
        "rights_checked",
        "history_preserved",
        "schedule_equal",
        "excluded_private_text",
    ]
    if not exact:
        lesson = next(l for l in m["lessons"] if l["id"] == snap["lessonId"])
        excluded = {a["activityId"] for a in snap["attempts"] if a["assisted"]} | {
            expected
        }
        task = next_activity(lesson, expected, excluded)
        check(
            task and set(task["goals"]) == set(e["current"]["goals"]),
            "no_equivalent_task",
        )
        expected = t["replacement"] = task["id"]
        aid = t["replacementId"]
        card = call(True, "prepareTask", activity=task, attemptId=aid)["card"]
        check(all(card[k] == task[k] for k in ("prompt", "cue")), "card_mismatch")
        diff.append("replace_current")
    matching(call(True, "readPath"), expected, aid)
    return diff


def stage(registry=engine):
    job = acquire()
    if not job:
        return False
    owner, t, e, m = job
    try:
        diff = compare(owner, t, e, m, registry)
        state = "verified"
    except Exception as exc:  # noqa: BLE001 - redact upstream exceptions at service boundary
        diff = [exc.body["code"] if isinstance(exc, Failure) else "adapter_unavailable"]
        state = "blocked"
    with connect() as db:
        s = Store(db, authorize(db, *owner, t["access"]))
        doc = s.load(t["eid"], lock=True)
        actual = read(s, t["transferId"], True)
        if actual.get("lease") != t["lease"] or actual["state"] != "staging":
            return True
        if not fresh(s, doc, t) or "transfer" not in s.actor.grants:
            state, diff = "blocked", ["access_changed"]
        t["diff"] = diff
        save(s, t, state)
    return True


def cleanup(registry=engine):
    """Track erasure even after entitlement revocation. No user payload needed."""
    with connect() as db:
        db.execute(
            """UPDATE bindings SET cleanup='pending' WHERE cleanup='retained' AND NOT active AND retained_until<now()"""
        )
        db.execute("""UPDATE evidence SET payload='{}',proof=NULL WHERE expires<now()
            AND NOT EXISTS (SELECT FROM outbox WHERE outbox.op=evidence.op)
            AND (proof IS NOT NULL OR payload<>'{}'::jsonb)""")
        db.execute("""UPDATE bindings b SET cleanup='pending',active=false FROM accounts a
            WHERE (b.app_id,b.tenant_id,b.subject_id)=(a.app_id,a.tenant_id,a.subject_id)
            AND a.revoked AND b.cleanup IS DISTINCT FROM 'erased'""")
        row = db.execute("""SELECT app_id,tenant_id,subject_id,eid,generation,adapter FROM bindings
              WHERE cleanup='pending' AND NOT active ORDER BY random() LIMIT 1""").fetchone()
        if not row:
            return False
    *owner, eid, gen, route = row
    for action in ("revoke", "erase"):
        cmd = command(
            owner,
            {"enrollmentId": eid, "generation": gen, "version": 0},
            digest([row, action]),
            action,
            {},
        )
        if registry(route).execute(cmd).state != "confirmed":
            return False
    with connect() as db:
        db.execute(
            f"UPDATE bindings SET cleanup='erased' WHERE {E} AND generation=%s AND NOT active",
            (*owner, eid, gen),
        )
    return True
