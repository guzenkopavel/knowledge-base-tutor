"""Recheck the owning enrollment under its lock even for idempotent replays."""

from ..contracts import Failure
from ..rules.feedback import RENDER_REV, render_feedback
from ..storage import E, J, digest, uid
from ..storage.commands import version
from . import key, row


def _source(s, e, aid, op):
    if (
        e.get("transferId")
        or e.get("pendingOperation")
        or e.get("blocked")
        or e["paused"]
    ):
        raise Failure(412, "stale_version")
    for i, a in enumerate(e["attempts"]):
        if a["attemptId"] == aid:
            break
    else:
        raise Failure(412, "stale_version")
    if a["state"] not in ("confirmed", "skipped") or a["op"] != op:
        raise Failure(412, "stale_version")
    data = s.q(
        f"""SELECT v.result->'result',receipt->'next'->>'action' FROM verdicts v JOIN operations USING(app_id,tenant_id,subject_id,eid,op)
        WHERE {E} AND aid=%s AND revision=%s AND op=%s AND state='confirmed'""",
        (*key(s, e), aid, a["revision"], op),
    ).fetchone()
    if not data or data[0] != a["result"]:
        raise Failure(412, "stale_version")
    return i, a, data[1]


def _hash(parts, locale):
    return digest([parts, locale, RENDER_REV])


def issue(s, e, l, body, expected, sh, request_key, fp, old):
    version(e["version"], expected)
    if body["scopeRev"] != l["scope_rev"] or body["generation"] != e["generation"]:
        raise Failure(412, "stale_version")
    aid, op, locale = body["attemptId"], body["operationId"], body["locale"]
    i, a, original_action = _source(s, e, aid, op)
    next_action = "none"
    if (
        i == len(e["attempts"]) - 1
        and not e.get("current")
        and e.get("feedback") == a["result"]
        and not l["conversation"]
    ):
        next_action = (e.get("next") or {}).get("action", "none")

    k = (*key(s, e), aid, a["revision"], locale, RENDER_REV)
    select = f"""SELECT * FROM course_feedback_deliveries WHERE {E} AND attempt_id=%s
        AND result_rev=%s AND locale=%s AND render_rev=%s"""
    record = row(s, select, k)
    if not record and not old:
        # Persist only the timeless explanation. Read the next action afresh.
        parts = render_feedback(
            s.edition(e["editionId"]), a, e["attempts"][:i], original_action, locale
        )
        s.q(
            """INSERT INTO course_feedback_deliveries
           (app_id,tenant_id,subject_id,eid,attempt_id,result_rev,locale,render_rev,operation_id,delivery_id,parts_json,content_rev)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (*k, op, uid(), J(parts), _hash(parts, locale)),
        )
        record = row(s, select, k)
    if (
        not record
        or record["operation_id"] != op
        or _hash(record["parts_json"], locale) != record["content_rev"]
    ):
        raise Failure(412, "stale_version")

    # Only a reference is persisted with the idempotency key. It grants no
    # continuing access after a change of scope, session, version or generation.
    binding = {
        "feedback": record["delivery_id"],
        "generation": e["generation"],
        "version": expected,
    }
    if old:
        if binding != old["result"]:
            raise Failure(412, "stale_version")
    else:
        s.q(
            "INSERT INTO lesson_writes VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (*key(s, e), digest(request_key), fp, sh, l["scope_rev"], J(binding)),
        )
    return {
        "deliveryId": record["delivery_id"],
        "contentRev": record["content_rev"],
        "resultRev": record["result_rev"],
        "parts": record["parts_json"],
        "nextAction": next_action,
    }


def load_feedback(s, e, l, g, event):
    record = row(
        s,
        f"SELECT * FROM course_feedback_deliveries WHERE {E} AND delivery_id=%s",
        (*key(s, e), event["deliveryId"]),
    )
    if not record:
        return None
    _, a, _ = _source(s, e, record["attempt_id"], record["operation_id"])
    if (
        a["revision"] != record["result_rev"]
        or record["render_rev"] != RENDER_REV
        or record["content_rev"] != event["contentRev"]
        or _hash(record["parts_json"], record["locale"]) != record["content_rev"]
        or not s.q(
            f"""SELECT 1 FROM lesson_writes WHERE {E} AND session_hash=%s
            AND scope_rev=%s AND result=%s LIMIT 1""",
            (
                *key(s, e),
                g["session_hash"],
                l["scope_rev"],
                J(
                    {
                        "feedback": record["delivery_id"],
                        "generation": e["generation"],
                        "version": e["version"],
                    }
                ),
            ),
        ).fetchone()
    ):
        raise Failure(412, "stale_version")
    return record
