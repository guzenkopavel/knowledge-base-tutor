"""An ordered encrypted spool. Only Memory owns durable conversation text."""

import hashlib
import json
import os
import time
from datetime import UTC, datetime

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg.rows import dict_row

from ..companion_client import Companion, CompanionError
from ..contracts import Failure
from ..http.auth import authorize, require, server
from ..storage import E, J, U, connect, digest, uid
from . import key


def cipher(app):
    # Local synthetic pilot uses the product secret with domain separation.
    key_bytes = hashlib.sha256(
        b"courses/temporary-payload/v1\0" + server(app).encode()
    ).digest()
    return AESGCM(key_bytes)


def seal(app, source, data):
    iv = os.urandom(12)
    return iv + cipher(app).encrypt(iv, json.dumps(data).encode(), source.encode())


def unseal(app, source, data):
    return json.loads(cipher(app).decrypt(data[:12], data[12:], source.encode()))


def contact(s, l):
    return Companion(
        *s.u,
        l["agent_id"],
        l["scene_id"] if l["scope"] == "role" else None,
        l["lesson_id"],
    )


def memory_state(s, l):
    if not l["memory_enabled"]:
        return "off"
    if not Companion.enabled(s.u[0]):
        return "unavailable"
    pending = s.q(
        f"""SELECT state FROM memory_dispatch WHERE {U} AND agent_id=%s
                   AND scene_id IS NOT DISTINCT FROM %s AND state NOT IN ('committed','revoked')
                   ORDER BY created_at LIMIT 1""",
        (*s.u, l["agent_id"], l["scene_id"] if l["scope"] == "role" else None),
    ).fetchone()
    if not pending:
        return "ready"
    return "pending" if pending[0] in ("sent_unknown", "queued") else "unavailable"


def enqueue(
    s,
    e,
    l,
    source,
    role,
    text,
    modality="text",
    confirmed="shown",
    complete=True,
    unit_id=None,
    turn_id=None,
    end=True,
    only_new=False,
):
    if not l["memory_enabled"]:
        return "off"
    if not Companion.enabled(s.u[0]):
        return "unavailable"
    payload = {
        "source_id": source,
        "turn_id": turn_id or source,
        "end": end,
        "role": role,
        "text": text,
        "at": datetime.now(UTC).isoformat(),
        "modality": modality,
        "confirmed": confirmed,
        "complete": complete,
        "unit_id": unit_id,
    }
    try:
        with s.db.transaction():
            inserted = s.q(
                """INSERT INTO memory_dispatch(app_id,tenant_id,subject_id,eid,source_id,purpose,agent_id,scene_id,
                   lesson_id,actor_rev,ciphertext) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT(source_id) DO NOTHING RETURNING source_id""",
                (
                    *key(s, e),
                    source,
                    l["scope"],
                    l["agent_id"],
                    l["scene_id"] if l["scope"] == "role" else None,
                    l["lesson_id"],
                    s.actor.revision,
                    seal(s.u[0], source, payload),
                ),
            ).fetchone()
    except (psycopg.Error, ValueError, KeyError, Failure):
        return "unavailable"
    return "existing" if only_new and not inserted else "pending"


def revoke_pending(s, e):
    s.q(
        f"""UPDATE memory_dispatch SET state=CASE WHEN tries=0 THEN 'revoked' ELSE 'revoking' END,
            ciphertext=NULL,lease=NULL,next_try=now() WHERE {E} AND state IN ('queued','sent_unknown')""",
        key(s, e),
    )


def teaching_event(s, e):
    """Record a shown course action once, without learner text or a verdict."""
    l = (
        s.db.cursor(row_factory=dict_row)
        .execute(f"SELECT * FROM lesson_sessions WHERE {E}", key(s, e))
        .fetchone()
    )
    if not l or not l["memory_enabled"] or l["role_ref"] != e.get("lessonId"):
        return
    current = e["current"]
    code = "example.shown" if current.get("assistance") == "example" else "task.shown"
    l.update(scope="role", scene_id="assessment-" + l["scene_id"])
    logical = digest([key(s, e), l["agent_id"], current["attemptId"], code])
    if enqueue(s, e, l, logical, "agent", code, modality="structured", only_new=True) == "pending":
        # Internal hint only. The durable row is committed with the shown ACK.
        return (*key(s, e), l["agent_id"], l["scene_id"], logical)
    return None


def _claim(db, source):
    query = """SELECT d.* FROM memory_dispatch d
        WHERE state IN ('queued','sent_unknown','revoking') AND next_try<=now() AND (%s::text IS NOT NULL OR created_at<now()-interval '0.5 seconds')
        AND (%s::text IS NULL OR source_id=%s)
        AND NOT EXISTS (SELECT FROM memory_dispatch p WHERE
         (p.app_id,p.tenant_id,p.subject_id,p.agent_id)=(d.app_id,d.tenant_id,d.subject_id,d.agent_id)
         AND p.scene_id IS NOT DISTINCT FROM d.scene_id AND p.state IN ('queued','sent_unknown','revoking')
         AND (p.created_at,p.source_id)<(d.created_at,d.source_id))
        ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED"""
    r = db.cursor(row_factory=dict_row).execute(query, (source, source, source)).fetchone()
    if not r:
        return None
    owner = (r["app_id"], r["tenant_id"], r["subject_id"])
    try:
        require(authorize(db, *owner, r["actor_rev"]), "learn")
    except Failure:
        r["state"] = "revoking"
    if r["expires_at"] <= datetime.now(UTC):
        r["state"] = "revoking"
    r["lease"] = uid()
    db.execute(
        """UPDATE memory_dispatch SET state=%s,lease=%s,tries=tries+1,next_try=now()+interval '120 seconds',
        ciphertext=CASE WHEN %s THEN NULL ELSE ciphertext END WHERE source_id=%s""",
        (
            "revoking" if r["state"] == "revoking" else "sent_unknown",
            r["lease"],
            r["state"] == "revoking",
            r["source_id"],
        ),
    )
    return r


def claim(source=None):
    with connect() as db:
        return _claim(db, source)


def pump(source=None):
    return _pump(source)


def _pump_turn(source, db):
    """Synchronous request-thread only. The caller owns the idle connection."""
    if (not source or db.closed or db.autocommit
            or db.info.transaction_status != psycopg.pq.TransactionStatus.IDLE):
        raise Failure(503, "unavailable")
    return _pump(source, db)


def _pump(source, turn_db=None):
    if turn_db is None:
        r = claim(source)
    else:
        with turn_db.transaction():
            r = _claim(turn_db, source)
    if not r:
        return False
    source = r["source_id"]
    revoking = r["state"] == "revoking"
    ref = None
    try:
        client = Companion(
            r["app_id"],
            r["tenant_id"],
            r["subject_id"],
            r["agent_id"],
            r["scene_id"],
            r["lesson_id"],
        )
        if revoking:
            client.revoke(source)
            state = "revoked"
        else:
            result = client.write(**unseal(r["app_id"], source, r["ciphertext"]))
            ref = result["source"]
            state = "committed"
    except CompanionError as exc:
        state = (
            "revoking"
            if revoking
            else ("sent_unknown" if exc.retryable else "revoking")
        )
    except (InvalidTag, ValueError, KeyError, TypeError):
        state = "revoking"
    if turn_db is not None:
        with turn_db.transaction():
            _receipt(turn_db, r, state, ref)
    else:
        with connect() as db:
            _receipt(db, r, state, ref)
    return True


def _receipt(db, r, state, ref):
    db.execute(
        """UPDATE memory_dispatch SET state=%s,remote_receipt=%s,lease=NULL,
        ciphertext=CASE WHEN %s THEN ciphertext ELSE NULL END,
        next_try=now()+%s*interval '1 second' WHERE source_id=%s AND lease=%s""",
        (
            state,
            J(ref),
            state == "sent_unknown",
            min(60, 2 ** min(6, r["tries"])),
            r["source_id"],
            r["lease"],
        ),
    )


def run():
    last = 0
    while True:
        try:
            if time.monotonic() - last > 60:
                with connect() as db:
                    db.execute("DELETE FROM lesson_messages WHERE expires_at<now()")
                    db.execute("DELETE FROM sessions WHERE expires<now()")
                    db.execute("""UPDATE memory_dispatch SET ciphertext=NULL,state='revoking',lease=NULL,next_try=now()
                               WHERE expires_at<now() AND ciphertext IS NOT NULL""")
                last = time.monotonic()
            if not pump():
                time.sleep(0.75)
        except (psycopg.Error, OSError):
            time.sleep(3)


if __name__ == "__main__":
    run()
