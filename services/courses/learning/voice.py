"""Dictation for a learning attempt. No implicit assessment, TTS or dialogue."""

import os
from secrets import compare_digest

from ..contracts import Failure
from ..http.auth import authorize, hashed, resolve
from ..interaction import ticket, voice_url
from ..storage import connect, uid
from .work import check, one, owner


def current(db, actor, eid):
    e = owner(db, actor, eid)
    check(e["stage"] == "answer" and not e["frozen"])
    check(
        db.execute(
            "SELECT 1 FROM learning_attempts WHERE enrollment=%s AND id=%s AND NOT closed",
            (eid, e["state"]["attempt"]),
        ).fetchone()
    )
    return e


def issue(token, eid, expected, key, body):
    if os.getenv("COURSES_LEARNING_READONLY") == "1":
        raise Failure(409, "paused")
    if not os.getenv("COURSES_VOICE_SECRET"):
        raise Failure(503, "unavailable")
    sh = hashed(token)
    with connect() as db:
        e = current(db, resolve(db, token), eid)
        check(
            e["state"]["attempt"] == body["attemptId"]
            and e["generation"] == body["generation"]
        )
        check(expected == e["version"])
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s, 14))", (sh + key,)
        )
        existing = db.execute(
            """SELECT call_id,enrollment,attempt,generation,version,expires,
            NOT closed AND NOT opened AND expires>now() FROM learning_voice_grants
            WHERE session_hash=%s AND request_key=%s""",
            (sh, key),
        ).fetchone()
        if existing:
            cid, enrollment, aid, generation, version, expires, usable = existing
            if (eid, body["attemptId"], body["generation"], e["version"]) != (
                enrollment,
                aid,
                generation,
                version,
            ):
                raise Failure(409, "key_conflict")
            check(usable)
        else:
            db.execute(
                "UPDATE learning_voice_grants SET closed=true WHERE enrollment=%s AND NOT closed",
                (eid,),
            )
            cid = "learning-" + uid()
            expires = db.execute(
                """INSERT INTO learning_voice_grants
                (call_id,enrollment,attempt,session_hash,request_key,ticket_hash,generation,version)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING expires""",
                (
                    cid,
                    eid,
                    body["attemptId"],
                    sh,
                    key,
                    hashed(ticket(cid)),
                    body["generation"],
                    e["version"],
                ),
            ).fetchone()[0]
        return {
            "callId": cid,
            "url": voice_url(),
            "ticket": ticket(cid),
            "expiresAt": expires.isoformat(),
        }


def receive(event):
    """Called only after the shared course.v1 bearer and schema checks."""
    if os.getenv("COURSES_LEARNING_READONLY") == "1":
        raise Failure(409, "paused")
    cid = event["callId"]
    with connect() as db:
        binding = one(
            db,
            """SELECT s.app_id,s.tenant_id,s.subject_id,s.revision,g.enrollment
            FROM learning_voice_grants g JOIN sessions s USING(session_hash)
            WHERE g.call_id=%s AND s.expires>now() FOR SHARE OF s""",
            (cid,),
        )
        actor = authorize(
            db,
            binding["app_id"],
            binding["tenant_id"],
            binding["subject_id"],
            binding["revision"],
        )
        e = current(db, actor, binding["enrollment"])
        g = one(
            db,
            """SELECT * FROM learning_voice_grants
            WHERE call_id=%s AND NOT closed AND expires>clock_timestamp() FOR UPDATE""",
            (cid,),
        )
        check(
            (g["generation"], g["version"], g["attempt"])
            == (e["generation"], e["version"], e["state"]["attempt"])
        )
        lease = {
            "status": "accepted",
            "generation": g["generation"],
            "scopeRev": cid,
            "deliveryId": g["attempt"],
        }
        kind = event["type"].split(".")[-1]
        if kind == "open":
            if g["opened"] or not compare_digest(
                g["ticket_hash"], hashed(event["ticket"])
            ):
                raise Failure(403, "action_denied")
            db.execute(
                "UPDATE learning_voice_grants SET opened=true,expires=now()+interval '5 minutes' WHERE call_id=%s",
                (cid,),
            )
            return lease
        check(
            g["opened"]
            and all(
                event[k] == lease[k] for k in ("scopeRev", "generation", "deliveryId")
            )
        )
        check(event["seq"] == g["seq"] + 1)
        turn, rev = event["turnId"], event["inputRev"]
        active, input_rev = g["active_turn"], g["input_rev"]
        result = lease
        if kind == "start":
            check(active is None and rev == 0)
            active, input_rev = turn, 0
        elif kind in {"partial", "final"}:
            check(active == turn and rev == input_rev + 1)
            input_rev = rev
            if kind == "final":
                active = None
                intent = "ignore"
                if event["author"] == "verified" and event["text"].strip():
                    uncertain = event["end"] != "complete"
                    intent = "clarify" if uncertain else "answer"
                    check(
                        db.execute(
                            """INSERT INTO learning_voice_drafts
                        (call_id,turn_id,input_rev,transcript,uncertain) VALUES(%s,%s,%s,%s,%s)
                        ON CONFLICT DO NOTHING""",
                            (cid, turn, rev, event["text"], uncertain),
                        ).rowcount
                    )
                result = {
                    "status": "review",
                    "intent": intent,
                    "turnId": turn,
                    "inputRev": rev,
                }
        elif kind not in {"closed", "lease"}:
            raise Failure(403, "action_denied")
        db.execute(
            """UPDATE learning_voice_grants SET seq=%s,active_turn=%s,input_rev=%s,closed=%s
            WHERE call_id=%s""",
            (event["seq"], active, input_rev, kind == "closed", cid),
        )
        return result


def mount(app):
    app.state.learning_voice = receive


def draft(db, actor, eid):
    e = current(db, actor, eid)
    latest = db.execute(
        """SELECT d.transcript,d.uncertain,d.turn_id FROM learning_voice_drafts d
        JOIN learning_voice_grants g USING(call_id) WHERE g.enrollment=%s AND g.attempt=%s
        AND g.generation=%s AND g.version=%s ORDER BY d.created DESC LIMIT 1""",
        (eid, e["state"]["attempt"], e["generation"], e["version"]),
    ).fetchone()
    return {
        "draft": {
            "text": latest[0],
            "uncertain": latest[1],
            "turnId": latest[2],
        }
        if latest
        else None
    }
