"""Only a verified screen or contiguous playback can confirm a teacher action."""

import json
import os
import time

from ..companion_client import CompanionError
from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import E, digest
from . import card, key, row
from .dispatch import contact, enqueue, pump, unseal


def basis(packet, own=None):
    """Canonical evidence before our own display event. Never hash just text."""
    groups = {}
    found = False
    for group in ("history", "facts", "commitments"):
        refs = []
        for item in packet.get(group, []):
            if (
                own
                and item.get("source") == own
                and (group == "commitments" or item.get("role") == "agent")
            ):
                found = True
                continue
            if group == "commitments":
                item = dict(item)
                item.pop("current", None)
                evidence = item.get("evidence", [])
                previous = [r for r in evidence if not own or r["source"] != own]
                found |= len(previous) != len(evidence)
                item.update(evidence=previous, fulfilled=len(previous))
            refs.append(digest(item))
        groups[group] = sorted(refs)
    if own and not found:
        return None
    return digest([groups, packet.get("disputed", [])])


def _check_packet(client, m, content, receipt, *, released=None):
    ref = content.get("memory_ref")
    valid = (
        client.validate_reference(ref, m["packet_id"])
        if ref
        else client.valid(m["packet_id"])
    )
    if valid:
        return m["packet_id"]
    # The shown message, delivery and turn_end advance Memory's version.
    # Reauthorize only if the current projection proves the same sources
    # plus exactly our own confirmed message in this session.
    if not receipt and released is not None:
        # The owner may have committed the display while the first permission
        # was in flight. Read only this source and never wait with a lock.
        deadline = time.monotonic() + 0.45
        while True:
            current = released.q(
                """SELECT m.shown_at,d.state,d.remote_receipt FROM lesson_messages m
                JOIN memory_dispatch d ON d.source_id=m.message_id AND d.eid=m.eid
                WHERE m.message_id=%s AND m.eid=%s AND m.shown_at IS NOT NULL""",
                (m["message_id"], m["eid"]),
            ).fetchone()
            released.db.commit()
            if not current:
                break
            if current[1] == "committed":
                m["shown_at"] = current[0]
                receipt = (current[2],)
                break
            if current[1] != "sent_unknown" or time.monotonic() >= deadline:
                break
            time.sleep(0.015)
    if not m["shown_at"] or not content.get("basis"):
        raise Failure(412, "stale_version")
    if not receipt or not receipt[0]:
        raise Failure(412, "stale_version")
    try:
        fresh = client.context(
            "Check delivery",
            4096,
            recheck={
                "packet_id": m["packet_id"],
                "source_id": receipt[0]["id"],
                **({"proof_only": True} if content.get("frozen_projection") else {}),
            },
        )
        if content.get("frozen_projection"):
            matches = fresh.get("renewed_from") == m["packet_id"]
        else:
            matches = (
                not fresh.get("omitted")
                and basis(fresh, {k: receipt[0][k] for k in ("id", "rev")})
                == content["basis"]
            )
        if not matches or not client.valid(fresh["packet_id"]):
            raise Failure(412, "stale_version")
    except CompanionError:
        raise Failure(412, "stale_version") from None
    return fresh["packet_id"]


def _receipt(s, m):
    if not m["shown_at"]:
        return None
    receipt = s.q(
        """SELECT remote_receipt FROM memory_dispatch
           WHERE source_id=%s AND eid=%s AND state='committed'""",
        (m["message_id"], m["eid"]),
    ).fetchone()
    return receipt


def validate_reply(s, l, m, content):
    packet = _check_packet(contact(s, l), m, content, _receipt(s, m))
    if packet != m["packet_id"]:
        s.q(
            "UPDATE lesson_messages SET packet_id=%s WHERE message_id=%s",
            (packet, m["message_id"]),
        )


def _settle_shown(s, m, receipt):
    # Only an independently confirmed screen can have a queued full message.
    # Claim that exact source before streaming, so its own Memory revision
    # does not normally change halfway through the next 100 ms packet.
    if receipt or not m["shown_at"]:
        return receipt
    pump(m["message_id"])
    committed = _receipt(s, m)
    s.db.commit()
    return committed


def protected_grant(s, e, l, g, event, kind):
    """Release local locks for remote Memory. Recheck authority before disclosure."""
    mid = event["deliveryId"]
    m = row(
        s,
        f"""SELECT * FROM lesson_messages WHERE {E} AND message_id=%s
        AND session_hash=%s AND scope_rev=%s AND generation=%s
        AND expires_at>clock_timestamp() AND ciphertext IS NOT NULL""",
        (*key(s, e), mid, g["session_hash"], l["scope_rev"], e["generation"]),
    )
    if not m or not m["packet_id"]:
        return
    # Incomplete cursor writes only record monotonic sample positions. They
    # neither disclose content nor confirm actions. An interruption or final
    # cursor must revalidate before confirming any previously unshown prefix.
    if kind != "speak" and (
        m["shown_at"] or (kind == "playback" and not event["complete"])
    ):
        return
    if event["contentRev"] != m["content_digest"]:
        raise Failure(412, "stale_version")
    content = unseal(s.u[0], mid, m["ciphertext"])
    if content["version"] != e["version"]:
        raise Failure(412, "stale_version")
    receipt = _receipt(s, m)
    s.db.commit()
    before = time.monotonic()
    try:
        if kind == "speak":
            receipt = _settle_shown(s, m, receipt)
        packet = _check_packet(contact(s, l), m, content, receipt, released=s)
    except CompanionError:
        raise Failure(412, "stale_version") from None

    if os.getenv("COURSES_TIMINGS") == "1":
        print(
            "course authority ms", round((time.monotonic() - before) * 1000), flush=True
        )
    binding = s.q(
        """SELECT app_id,tenant_id,subject_id,revision FROM sessions
        WHERE session_hash=%s AND expires>clock_timestamp() FOR SHARE""",
        (g["session_hash"],),
    ).fetchone()
    if not binding or authorize(s.db, *binding) != s.actor:
        raise Failure(403, "action_denied")
    require(s.actor, "learn")
    current = s.load(e["enrollmentId"], lock=True)
    if (
        current["version"] != e["version"]
        or current["generation"] != e["generation"]
        or current.get("transferId")
        or current["paused"]
        or not s.accessible(e["editionId"])
    ):
        raise Failure(412, "stale_version")
    if not s.q(
        f"""SELECT 1 FROM lesson_sessions JOIN call_grants USING(app_id,tenant_id,subject_id,eid,scope_rev)
        JOIN course_playback_requests USING(call_id)
        WHERE {E} AND call_id=%s AND scope_rev=%s AND opened AND NOT revoked
        AND expires_at>clock_timestamp() AND request_id=%s AND terminal=%s
        FOR UPDATE""",
        (
            *key(s, e),
            g["call_id"],
            l["scope_rev"],
            event["requestId"],
            kind == "interrupted",
        ),
    ).fetchone():
        raise Failure(412, "stale_version")
    if not s.q(
        """UPDATE lesson_messages SET packet_id=%s WHERE message_id=%s
        AND packet_id IN (%s,%s) AND content_digest=%s AND ciphertext IS NOT NULL AND expires_at>clock_timestamp()""",
        (packet, mid, m["packet_id"], packet, m["content_digest"]),
    ).rowcount:
        raise Failure(412, "stale_version")


def load_message(s, e, l, mid, sh, validate=True):
    m = row(
        s,
        f"""SELECT * FROM lesson_messages WHERE {E} AND message_id=%s AND session_hash=%s AND scope_rev=%s
              AND generation=%s AND expires_at>clock_timestamp() AND ciphertext IS NOT NULL FOR UPDATE""",
        (*key(s, e), mid, sh, l["scope_rev"], e["generation"]),
    )
    if not m:
        raise Failure(412, "stale_version")
    content = unseal(s.u[0], mid, m["ciphertext"])
    if not isinstance(content, dict) or content.get("version") != e["version"]:
        raise Failure(412, "stale_version")
    if validate and m["packet_id"]:
        validate_reply(s, l, m, content)
    m["text"] = content["text"]
    return m


def confirm(s, e, l, m, played=None):
    if m["shown_at"]:
        return
    text = m["text"]
    full = played is None or played == len(text)
    if played == 0:
        return
    if full:
        s.q(
            "UPDATE lesson_messages SET shown_at=now() WHERE message_id=%s",
            (m["message_id"],),
        )
    source = m["message_id"] if full else digest([m["message_id"], played])
    enqueue(
        s,
        e,
        l,
        source,
        "agent",
        text[:played],
        modality="text" if played is None else "voice",
        confirmed="shown" if played is None else "played",
        complete=full,
        turn_id=m["message_id"] if full else source,
        unit_id=m["unit_id"] if full else None,
    )


def shown(s, e, l, mid, sh, body):
    m = load_message(s, e, l, mid, sh, False)
    if body["contentRev"] != 1 or m["content_digest"] != body["digest"]:
        raise Failure(412, "stale_version")
    if not m["shown_at"] and m["packet_id"] and not contact(s, l).valid(m["packet_id"]):
        raise Failure(412, "stale_version")
    confirm(s, e, l, m)
    return {"status": "shown"}


def external_grant(owner, purpose):
    # Explicit synthetic cohort of the isolated pilot, provisioned by the
    # server operator. Never infer consent from a demo tenant or memory state.
    if purpose not in ("card", "feedback", "personal", "role"):
        return {}
    allowed = False
    if os.getenv("COURSES_TTS_PILOT") == "synthetic":
        try:
            cohort = json.loads(os.environ["COURSES_TTS_SUBJECTS"])
            allowed = isinstance(cohort, list) and list(owner) in cohort
        except (KeyError, ValueError, RecursionError):
            pass
    return {"externalTts": {"version": 1, "allowed": allowed, "purpose": purpose}}


def deliver(s, e, l, event, kind, g, *, checked=False, negotiate=False):
    did = event["deliveryId"]
    cid = g["call_id"]
    feedback = None
    if g.get("protocol") == "course.v2":
        from .feedback import load_feedback

        feedback = load_feedback(s, e, l, g, event)
    if kind == "interrupted":
        pid = event["playbackId"]
        s.q(
            "INSERT INTO stopped_playbacks VALUES (%s,%s) ON CONFLICT DO NOTHING",
            (cid, pid),
        )
        if not feedback and did != card(e).get("deliveryId"):
            m = load_message(
                s,
                e,
                l,
                did,
                g["session_hash"],
                validate=not checked,
            )
            span = s.q(
                "SELECT max(span_end) FROM delivery_parts WHERE call_id=%s AND playback_id=%s AND delivery=%s",
                (cid, pid, did),
            ).fetchone()[0]
            if span and not m["shown_at"]:
                confirm(s, e, l, m, span)
        return {"status": "accepted"}
    m = None
    c = card(e)
    if feedback:
        text = " ".join(part["text"] for part in feedback["parts_json"])
        rev = feedback["content_rev"]
    elif c.get("deliveryId") == did:
        # Assistance is sticky for grading. The delivery selects what to say.
        delivery = s.q(
            f"SELECT kind FROM deliveries WHERE {E} AND aid=%s AND delivery=%s AND digest=%s",
            (*key(s, e), c["attemptId"], did, c["digest"]),
        ).fetchone()
        if not delivery:
            raise Failure(412, "stale_version")
        field = {"hint": "hint", "explain": "explanation"}.get(delivery[0], "cue")
        text = c[field]
        rev = c["digest"]
    else:
        m = load_message(s, e, l, did, g["session_hash"], validate=not checked)
        rev = m["content_digest"]
        text = m["text"]
    if kind == "speak":
        grant = {}
        if negotiate and g.get("protocol") == "course.v2":
            purpose = "feedback" if feedback else l["scope"] if m else "card"
            grant = external_grant(s.u, purpose)
        return {
            **grant,
            "status": "accepted",
            "text": text,
            "contentRev": rev,
            "protected": bool(feedback or (m and m["packet_id"])),
            **({"parts": feedback["parts_json"]} if feedback else {}),
        }
    pid = event["playbackId"]
    if (
        rev != event["contentRev"]
        or s.q(
            "SELECT 1 FROM stopped_playbacks WHERE call_id=%s AND playback_id=%s",
            (cid, pid),
        ).fetchone()
    ):
        return {"status": "stale"}
    segment, played, total, rate, start, end = [
        event[k]
        for k in (
            "segment",
            "playedSamples",
            "totalSamples",
            "sampleRate",
            "spanStart",
            "spanEnd",
        )
    ]
    if not (0 < played <= total and 0 <= start <= end <= len(text)) or (
        played < total and end != start
    ):
        return {"status": "stale"}
    last = row(
        s,
        "SELECT * FROM delivery_parts WHERE call_id=%s AND playback_id=%s ORDER BY segment DESC LIMIT 1",
        (cid, pid),
    )
    if not last:
        if segment or start:
            return {"status": "stale"}
    else:
        if last["delivery"] != did or last["content_rev"] != rev or last["complete"]:
            return {"status": "stale"}
        if segment == last["segment"]:
            if (
                last["played"] >= played
                or total != last["total"]
                or rate != last["rate"]
                or last["span_start"] != start
            ):
                return {"status": "duplicate"}
        elif (
            segment != last["segment"] + 1
            or last["played"] != last["total"]
            or last["span_end"] != start
        ):
            return {"status": "stale"}
    if event["complete"] and (end != len(text) or played != total):
        return {"status": "stale"}
    s.q(
        """INSERT INTO delivery_parts VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
       ON CONFLICT(app_id,tenant_id,subject_id,eid,delivery,content_rev,playback_id,segment)
       DO UPDATE SET played=excluded.played,span_end=excluded.span_end,complete=excluded.complete
       WHERE delivery_parts.call_id=excluded.call_id""",
        (
            *key(s, e),
            did,
            rev,
            pid,
            segment,
            played,
            total,
            rate,
            event["complete"],
            start,
            end,
            cid,
        ),
    )
    if event["complete"] and m:
        confirm(s, e, l, m, end)
    return {"status": "accepted"}
