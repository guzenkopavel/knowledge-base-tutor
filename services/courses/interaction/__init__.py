"""Course session transitions run under the enrollment row lock."""

import hashlib
import hmac
import os
from datetime import UTC, datetime, timedelta

from psycopg.rows import dict_row

from .. import lesson
from ..companion_client import Companion
from ..contracts import Failure
from ..http.auth import hashed
from ..storage import E, J, U, digest, uid
from ..storage.commands import accept, receipt, version


def row(s, sql, args):
    return s.db.cursor(row_factory=dict_row).execute(sql, args).fetchone()


def key(s, e):
    return (*s.u, e["enrollmentId"])


def card(e):
    return e.get("current") or {}


def revoke(s, e, call_id=None):
    # Under the enrollment lock a final was either committed or can no
    # longer arrive. Preserve review drafts and accepted operation receipts.
    scope = E if call_id is None else f"{E} AND call_id=%s"
    args = key(s, e) if call_id is None else (*key(s, e), call_id)
    s.q(f"UPDATE call_grants SET revoked=true WHERE {scope} AND NOT revoked", args)
    s.q(
        f"UPDATE input_turns SET status='discarded' WHERE {scope} AND status='recording'",
        args,
    )


def scene(s, e, role, agent, resume=False):
    k = key(s, e)
    if resume:
        old = s.q(
            f"SELECT scene_id FROM scene_instances WHERE {E} AND role_ref=%s AND agent_id=%s ORDER BY created_at DESC LIMIT 1",
            (*k, role, agent),
        ).fetchone()
        if old:
            return old[0]
    scene_id = uid()
    s.q(
        "INSERT INTO scene_instances(app_id,tenant_id,subject_id,eid,scene_id,role_ref,agent_id) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (*k, scene_id, role, agent),
    )
    return scene_id


def session(s, e):
    k = key(s, e)
    role = e.get("lessonId") or s.edition(e["editionId"])["lessons"][0]["id"]
    current = row(s, f"SELECT * FROM lesson_sessions WHERE {E} FOR UPDATE", k)
    if current and current["role_ref"] == role:
        return current
    if not current:
        s.q(
            """INSERT INTO lesson_sessions(app_id,tenant_id,subject_id,eid,lesson_id,role_ref,scope_rev,scene_id)
              VALUES(%s,%s,%s,%s,%s,%s,%s,'')""",
            (*k, uid(), role, uid()),
        )
    revoke(s, e)
    sid = scene(s, e, role, current["agent_id"] if current else "tutor", True)
    return row(
        s,
        f"""UPDATE lesson_sessions SET role_ref=%s, lesson_id=%s, scene_id=%s, scope_rev=%s,
                  scope='role',conversation=false, mode='review', mode_rev=mode_rev+1 WHERE {E} RETURNING *""",
        (role, uid(), sid, uid(), *k),
    )


def voice_url():
    return os.environ.get("COURSES_VOICE_URL", "ws://127.0.0.1:18562/course.v1")


def live_enabled():
    return os.getenv("COURSES_LIVE_DIALOGUE") == "1"


def live_url():
    # Same origin as the configured Voice provider, also enforced in CSP.
    return voice_url().removesuffix("/course.v1") + "/course.v2"


def available_scenes(s, e, l, *, include_ref=False):
    labels = {l["id"]: l["title"] for l in s.edition(e["editionId"])["lessons"]}
    return [
        {"sceneId": i, "role": labels[r], **({"roleRef": r} if include_ref else {})}
        for i, r in s.q(
            f"SELECT scene_id,role_ref FROM scene_instances WHERE {E} AND agent_id=%s ORDER BY created_at",
            (*key(s, e), l["agent_id"]),
        ).fetchall()
        if r in labels
    ]


def view(s, e, l):
    from .dispatch import memory_state

    scenes = available_scenes(s, e, l)
    memory = Companion.enabled(s.u[0])
    accepted = lesson.accepted_answer(s, e)
    return {
        "lessonId": l["lesson_id"],
        "mode": l["mode"],
        "modeRev": l["mode_rev"],
        "generation": e["generation"],
        "role": next(r["role"] for r in scenes if r["sceneId"] == l["scene_id"]),
        "scenes": scenes,
        "agentId": l["agent_id"],
        "agents": ["tutor", "mentor"],
        "scope": l["scope"],
        "scopeRev": l["scope_rev"],
        "conversation": l["conversation"],
        "sceneId": l["scene_id"] if l["scope"] == "role" else None,
        "capabilities": {
            "voice": bool(os.getenv("COURSES_VOICE_SECRET")),
            "memory": memory,
        },
        "memoryEnabled": l["memory_enabled"],
        "memoryState": memory_state(s, l),
        "pendingOp": e.get("pendingOperation"),
        "acceptedText": accepted["text"] if accepted else None,
    }


def settings(s, e, l, body):
    if l["memory_enabled"] and body.get("memory") is False:
        from .dispatch import revoke_pending

        revoke_pending(s, e)
    scope = body.get("scope", l["scope"])
    agent = body.get("agentId", l["agent_id"])
    if agent not in ("tutor", "mentor"):
        raise Failure(403, "action_denied")
    sid = l["scene_id"]
    if "sceneId" in body:
        if (
            agent != l["agent_id"]
            or "scene" in body
            or scope != "role"
            or not body.get("conversation")
        ):
            raise Failure(422, "invalid_input")
        sid = body["sceneId"]
        if sid not in {r["sceneId"] for r in available_scenes(s, e, l)}:
            raise Failure(403, "action_denied")
    elif agent != l["agent_id"] or "scene" in body:
        sid = scene(s, e, l["role_ref"], agent, body.get("scene") == "resume")
    conversing = scope == "personal" or body.get(
        "conversation", scope == l["scope"] and l["conversation"]
    )
    if not conversing and "scene" not in body:
        sid = scene(s, e, l["role_ref"], agent, True)
    revoke(s, e)
    return row(
        s,
        f"""UPDATE lesson_sessions SET agent_id=%s,scope=%s,conversation=%s,scope_rev=%s,
              memory_enabled=%s,scene_id=%s WHERE {E} RETURNING *""",
        (
            agent,
            scope,
            conversing,
            uid(),
            body.get("memory", l["memory_enabled"]),
            sid,
            *key(s, e),
        ),
    )


def ticket(call_id):
    return hmac.new(
        os.environ["COURSES_VOICE_SECRET"].encode(),
        ("ticket:" + call_id).encode(),
        hashlib.sha256,
    ).hexdigest()


def open_call(s, e, l, body, sh, *, prepare=False):
    if not os.getenv("COURSES_VOICE_SECRET"):
        raise Failure(503, "unavailable")
    if (
        e["paused"]
        or e.get("transferId")
        or (body["generation"], body["modeRev"], body["lessonId"])
        != (e["generation"], l["mode_rev"], l["lesson_id"])
    ):
        raise Failure(412, "stale_version")
    protocol = body.get("protocol", "course.v1")
    if prepare:
        # handle holds the enrollment lock, also used by open and admission.
        # one_course_call includes expired rows. Retire only a dead grant,
        # never cancel a recording or replace an unconsumed valid ticket.
        if s.q(
            f"SELECT 1 FROM call_grants WHERE {E} AND NOT revoked AND expires_at>clock_timestamp()",
            key(s, e),
        ).fetchone():
            raise Failure(409, "call_busy")
        s.q(
            f"UPDATE call_grants SET revoked=true WHERE {E} AND NOT revoked AND expires_at<=clock_timestamp()",
            key(s, e),
        )
    else:
        revoke(s, e)
    call_id = uid()
    expires = datetime.now(UTC) + timedelta(seconds=45)
    s.q(
        """INSERT INTO call_grants(app_id,tenant_id,subject_id,eid,call_id,session_hash,generation,scope_rev,ticket_hash,expires_at,mode_rev,protocol)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            *key(s, e),
            call_id,
            sh,
            e["generation"],
            l["scope_rev"],
            hashed(ticket(call_id)),
            expires,
            l["mode_rev"],
            protocol,
        ),
    )
    return {
        "callId": call_id,
        "url": live_url() if protocol == "course.v2" else voice_url(),
        "expiresAt": expires.isoformat(),
    }


def handle(s, name, params, body, expected, request_key, sh, path):
    e = s.load(params["e"], lock=True)
    if not s.accessible(e["editionId"]):
        raise Failure(403, "material_revoked")
    if name == "liveCapabilities":
        live = live_enabled()
        voice = live and bool(os.getenv("COURSES_VOICE_SECRET"))
        return {
            "protocols": ["course.v1", "course.v2"] if voice else ["course.v1"],
            "feedback": live,
            "wait": live and os.getenv("COURSES_WAIT_DISABLED") != "1",
            "autoSpeak": voice,
        }
    prepare = name == "prepareLiveCall"
    if prepare and os.getenv("COURSES_LIVE_PREPARE") != "1":
        raise Failure()
    if (prepare or name in ("feedbackDelivery", "openLiveCall")) and not live_enabled():
        raise Failure()
    l = session(s, e)
    if name == "readLesson":
        return view(s, e, l)
    if name == "readLessonTurn":
        turn = row(
            s,
            f"SELECT status,input_rev,op FROM input_turns WHERE {E} AND turn_id=%s AND session_hash=%s",
            (*key(s, e), params["turn"], sh),
        )
        if not turn:
            raise Failure()
        return {
            "status": turn["status"],
            "inputRev": turn["input_rev"],
            **({"operationId": turn["op"]} if turn["op"] else {}),
        }
    fp = digest([path, expected, body])
    old = row(
        s,
        f"SELECT * FROM lesson_writes WHERE {U} AND key_hash=%s",
        (*s.u, digest(request_key)),
    )
    if old:
        if old["fingerprint"] != fp:
            raise Failure(409, "key_reused")
        if old["session_hash"] != sh or old["scope_rev"] != l["scope_rev"]:
            raise Failure(412, "stale_version")
    if name == "feedbackDelivery":
        from .feedback import issue

        return issue(s, e, l, body, expected, sh, request_key, fp, old)
    if old:
        result = old["result"]
        if prepare or name == "openLiveCall":
            version(e["version"], expected)
            if prepare and (e["paused"] or e.get("transferId") or body["lessonId"] != l["lesson_id"]):
                raise Failure(412, "stale_version")
            if (
                body["generation"] != e["generation"]
                or body["modeRev"] != l["mode_rev"]
                or not s.q(
                    f"SELECT 1 FROM call_grants WHERE {E} AND call_id=%s AND NOT revoked AND expires_at>clock_timestamp() AND protocol='course.v2' AND (NOT %s OR NOT opened)",
                    (*key(s, e), result["callId"], prepare),
                ).fetchone()
            ):
                raise Failure(412, "stale_version")
    else:
        if name == "resolveLessonTurn" and body["decision"] not in (
            "discard",
            "personal",
            "resumeRole",
        ):
            return resolve_turn(
                s, e, l, sh, params["turn"], body, expected, request_key, path
            )
        version(l["mode_rev"] if name == "setLessonMode" else e["version"], expected)
        if body.get("scopeRev", l["scope_rev"]) != l["scope_rev"]:
            raise Failure(412, "stale_version")
        if name == "setLessonMode":
            if body["mode"] != l["mode"]:
                s.q(
                    f"UPDATE lesson_sessions SET mode=%s,mode_rev=mode_rev+1 WHERE {E}",
                    (body["mode"], *key(s, e)),
                )
            l = session(s, e)
            result = {"mode": l["mode"], "modeRev": l["mode_rev"]}
        elif name == "resolveLessonTurn":
            result = resolve_turn(
                s, e, l, sh, params["turn"], body, expected, request_key, path
            )
            l = session(s, e)
        elif prepare or name in ("openLessonCall", "openLiveCall"):
            result = open_call(s, e, l, body, sh, prepare=prepare)
        elif name == "showLessonMessage":
            from .delivery import shown

            result = shown(s, e, l, params["id"], sh, body)
        elif name == "setLessonSettings":
            l = settings(s, e, l, body)
            result = {}
        else:
            raise Failure(503, "unavailable")
        s.q(
            "INSERT INTO lesson_writes VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (*key(s, e), digest(request_key), fp, sh, l["scope_rev"], J(result)),
        )
    if name == "setLessonSettings":
        return view(s, e, l)
    if prepare or name in ("openLessonCall", "openLiveCall"):
        return {**result, "ticket": ticket(result["callId"])}
    return result


def resolve_turn(
    s, e, l, sh, turn_id, body, expected, request_key, path, automatic=False
):
    t = row(
        s,
        f"SELECT * FROM input_turns WHERE {E} AND turn_id=%s FOR UPDATE",
        (*key(s, e), turn_id),
    )
    if not t or t["session_hash"] != sh:
        raise Failure()
    decision = body["decision"]
    if t["op"]:
        if s.q(
            "SELECT fingerprint,key_hash FROM operations WHERE op=%s", (t["op"],)
        ).fetchone() != (digest([path, expected, body]), digest(request_key)):
            raise Failure(409, "key_reused")
        return receipt(s, op=t["op"])
    if (
        t["generation"] != e["generation"]
        or t["scope_rev"] != l["scope_rev"]
        or t["input_rev"] != body["inputRev"]
        or t["status"] != "review"
    ):
        raise Failure(412, "stale_version")
    version(e["version"], expected)
    if decision in ("discard", "personal", "resumeRole"):
        s.q("UPDATE input_turns SET status='discarded' WHERE turn_id=%s", (turn_id,))
        if decision == "discard":
            return {"status": "discarded"}
        updated = settings(
            s,
            e,
            l,
            {
                "scope": "personal" if decision == "personal" else "role",
                "conversation": False,
            },
        )
        return {"status": updated["scope"]}
    if (
        l["conversation"]
        or t["delivery"] != card(e).get("deliveryId")
        or t["aid"] != card(e).get("attemptId")
    ):
        raise Failure(412, "stale_version")
    if automatic and (
        t["mode_rev"] != l["mode_rev"]
        or l["mode"] != "auto"
        or expected != t["expected"]
    ):
        raise Failure(412, "stale_version")

    def dispatch(store, enrollment, op, data):
        origin = None
        if decision in ("confirmAnswer", "explicitSkip"):
            payload = {"action": "skip"}
            if decision == "confirmAnswer":
                value = data.get("text", "").strip()
                if not value or len(value) > 4096:
                    raise Failure(422, "invalid_input")
                origin = (
                    "edited"
                    if data.get("edited") or digest(value) != t["transcript_hash"]
                    else "speech"
                )
                payload = {"action": "answer", "text": value}
            response = lesson.submit(store, enrollment, op, payload, t["aid"])
        else:
            action = {"repeat": "repeat", "explain": "explain", "sample": "hint"}[
                decision
            ]
            response = lesson.actions(
                store, enrollment, op, {"action": action, "attemptId": t["aid"]}
            )
        store.q(
            "UPDATE input_turns SET status='accepted',op=%s,origin=%s WHERE turn_id=%s",
            (op, origin, turn_id),
        )
        return response

    return accept(
        s, request_key, path, expected, body, "learn", dispatch, e["enrollmentId"]
    )
