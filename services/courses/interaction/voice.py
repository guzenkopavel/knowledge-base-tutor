"""Only the local voice provider may call this ingress."""

import json
import os
import re
import time
from secrets import compare_digest

from fastapi import Request
from jsonschema import Draft202012Validator
from starlette.concurrency import run_in_threadpool

from ..contracts import CONTRACTS, Failure
from ..http.auth import authorize, hashed, require
from ..rules import POLICIES
from ..storage import Store, connect, digest
from . import card, key, lesson, live_enabled, resolve_turn, revoke, row, session

schema = Draft202012Validator(
    json.loads((CONTRACTS.parent / "voice-protocol/course-v1.schema.json").read_text())
)


schema_v2 = Draft202012Validator(
    json.loads((CONTRACTS.parent / "voice-protocol/course-v2.schema.json").read_text())
)


async def ingress(request: Request):
    return await _ingress(request, schema)


async def ingress_v2(request: Request):
    return await _ingress(request, schema_v2)


async def _ingress(request, validator):
    secret = os.getenv("COURSES_VOICE_SECRET")
    if not secret or not compare_digest(
        request.headers.get("authorization", "").encode(), ("Bearer " + secret).encode()
    ):
        raise Failure(403, "action_denied")
    raw = bytearray()
    async for part in request.stream():
        raw.extend(part)
        if len(raw) > 65536:
            raise Failure(413, "invalid_input")
    try:
        event = json.loads(raw)
    except (ValueError, RecursionError):
        raise Failure(422, "invalid_input")
    if not validator.is_valid(event):
        raise Failure(422, "invalid_input")
    if validator is schema_v2 and event["callId"].startswith(("mastery-", "intent-")):
        from ..learning.voice_mastery import receive as mastery_voice

        return await run_in_threadpool(mastery_voice, event)
    learning = getattr(request.app.state, "learning_voice", None)
    if learning and validator is schema and event["callId"].startswith("learning-"):
        return await run_in_threadpool(learning, event)
    negotiate = (
        validator is schema_v2
        and event["type"] == "course.v2.speak"
        and request.headers.getlist("x-course-tts") == ["1"]
    )
    media = getattr(request.app.state, "media", None)
    if (
        media
        and validator is schema_v2
        and event["type"].split(".")[-1]
        in (
            "speak",
            "playback",
            "interrupted",
            "lease",
        )
    ):
        start = time.monotonic()
        try:
            return await run_in_threadpool(receive, event, media.connection, negotiate)
        finally:
            elapsed = time.monotonic() - start
            if elapsed >= 0.08 and os.getenv("COURSES_TIMINGS") == "1":
                print(
                    "media_ms",
                    event["type"],
                    round(1000 * elapsed),
                    round(time.time() * 1000),
                    flush=True,
                )
    return await run_in_threadpool(receive, event, None, negotiate)


def receive(event, acquire=None, negotiate=False):
    with (acquire or connect)() as db:
        cid = event["callId"]
        v2 = event["type"].startswith("course.v2.")
        if v2 and not live_enabled():
            raise Failure(403, "action_denied")
        binding = db.execute(
            """SELECT a.app_id,a.tenant_id,a.subject_id,a.revision,g.eid FROM sessions a
            JOIN call_grants g USING(session_hash,app_id,tenant_id,subject_id)
            WHERE call_id=%s AND g.protocol=%s AND a.expires>now() AND NOT revoked FOR SHARE OF a""",
            (cid, event["type"].rsplit(".", 1)[0]),
        ).fetchone()
        if not binding:
            raise Failure(403, "action_denied")
        actor = authorize(db, *binding[:4])
        require(actor, "learn")
        s = Store(db, actor)
        e = s.load(binding[4], lock=True)
        if e["paused"] or e.get("transferId") or not s.accessible(e["editionId"]):
            raise Failure(403, "action_denied")
        l = session(s, e)
        g = row(
            s,
            "SELECT * FROM call_grants WHERE call_id=%s AND NOT revoked AND expires_at>clock_timestamp() FOR UPDATE",
            (cid,),
        )
        if (
            not g
            or g["scope_rev"] != l["scope_rev"]
            or g["generation"] != e["generation"]
        ):
            raise Failure(403, "action_denied")
        kind = event["type"].split(".")[-1]
        delivery = card(e).get("deliveryId") or l["lesson_id"]
        lease = {
            "status": "accepted",
            "generation": e["generation"],
            "scopeRev": l["scope_rev"],
            "deliveryId": delivery,
        }
        if kind == "open":
            if g["opened"] or not compare_digest(
                g["ticket_hash"], hashed(event["ticket"])
            ):
                raise Failure(403, "action_denied")
            s.q(
                "UPDATE call_grants SET opened=true,expires_at=now()+interval '30 minutes' WHERE call_id=%s",
                (cid,),
            )
            return lease
        if (
            not g["opened"]
            or event["scopeRev"] != l["scope_rev"]
            or event["generation"] != e["generation"]
        ):
            raise Failure(403, "action_denied")
        if kind == "closed":
            revoke(s, e, cid)
            return {"status": "accepted"}
        if v2 and kind in ("speak", "playback", "interrupted"):
            from .playback import output

            return output(s, e, l, event, kind, g, negotiate=negotiate)
        if event["seq"] <= g["last_seq"]:
            return {"status": "duplicate"}
        if v2 and event["seq"] != g["last_seq"] + 1:
            return {"status": "stale"}
        s.q("UPDATE call_grants SET last_seq=%s WHERE call_id=%s", (event["seq"], cid))
        if kind == "lease":
            return lease
        if kind in ("speak", "playback", "interrupted"):
            from .delivery import deliver

            return deliver(s, e, l, event, kind, g)
        if event["deliveryId"] != delivery:
            return {"status": "stale"}
        turn = event["turnId"]
        if kind == "start":
            created = s.q(
                """INSERT INTO input_turns(app_id,tenant_id,subject_id,eid,turn_id,call_id,session_hash,generation,scope_rev,
               aid,delivery,expected,mode,mode_rev,input_rev,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'recording')
               ON CONFLICT DO NOTHING""",
                (
                    *key(s, e),
                    turn,
                    cid,
                    g["session_hash"],
                    e["generation"],
                    l["scope_rev"],
                    card(e).get("attemptId"),
                    delivery,
                    e["version"],
                    l["mode"],
                    g["mode_rev"] or 0,
                    event["inputRev"],
                ),
            ).rowcount
            return {"status": "accepted" if created else "duplicate"}
        t = row(
            s,
            "SELECT * FROM input_turns WHERE turn_id=%s AND call_id=%s FOR UPDATE",
            (turn, cid),
        )
        if not t or t["delivery"] != delivery:
            return {"status": "stale"}
        if t["status"] != "recording" or event["inputRev"] < t["input_rev"]:
            return {
                "status": "duplicate",
                **({"operationId": t["op"]} if t["op"] else {}),
            }
        if kind == "partial":
            s.q(
                "UPDATE input_turns SET input_rev=%s WHERE turn_id=%s",
                (event["inputRev"], turn),
            )
            return {"status": "accepted"}
        text = event["text"].strip()
        if event["author"] != "verified" or not text:
            s.q("UPDATE input_turns SET status='discarded' WHERE turn_id=%s", (turn,))
            return {"status": "review", "intent": "ignore"}
        s.q(
            "UPDATE input_turns SET status='review',input_rev=%s,transcript_hash=%s WHERE turn_id=%s",
            (event["inputRev"], digest(text), turn),
        )
        intent = classify(text, l, card(e).get("type"))
        result = {
            "status": "review",
            "intent": intent,
            "turnId": turn,
            "inputRev": event["inputRev"],
            "text": text,
        }
        if (
            t["mode"] == "auto"
            and t["mode_rev"] == l["mode_rev"]
            and t["expected"] == e["version"]
            and intent == "answer"
            and event["end"] == "complete"
            and "answer" in lesson._allowed(e)
            and len(text) <= 4096
        ):
            body = {
                "inputRev": event["inputRev"],
                "decision": "confirmAnswer",
                "text": text,
            }
            reply = resolve_turn(
                s,
                e,
                l,
                g["session_hash"],
                turn,
                body,
                e["version"],
                "voice-" + digest([cid, turn]),
                g["protocol"] + ".auto/" + turn,
                True,
            )
            result.update(status="accepted", operationId=reply["operationId"])
        return result


def classify(text, l, activity_type):
    if l["conversation"]:
        return "personal"
    normalized = " ".join(text.lower().strip(" .!?").split())
    # Resolve control utterances before the open vocabulary noun policy.
    control = " ".join(re.sub(r"[,;:!.?—-]", " ", normalized).split())
    if re.fullmatch(
        r"(?:(?:could you|can you|would you) )?(?:(?:please|пожалуйста) )?"
        r"(?:стоп|отмена|отмени|пауза|останови|остановись|stop|cancel|pause|hold on|wait)"
        r"(?: (?:it|this|the lesson|the exercise|урок|задание))?(?: (?:please|пожалуйста))?",
        control,
    ):
        return "ignore"
    for intent, pattern in (
        ("dispute", r"я (?:же )?сказал|вы услышали|i said|you heard"),
        ("repeat", r"^(?:повтори|повторите|repeat|say again)\b"),
        ("sample", r"пример|подскажи|образец|example|hint"),
        ("explain", r"объясни|как (?:сказать|будет)|переведи|how (?:to|do)|explain"),
    ):
        if re.search(pattern, normalized):
            return intent
    policy = POLICIES.get(activity_type)
    return policy.intent(text) if policy else "clarify"
