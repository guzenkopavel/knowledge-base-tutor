"""One-shot Courses API setup for the isolated diagnostic continuation."""
import json
import os
import secrets
import time
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from latency_block import LL, load_env

STIMULI = ("Я играю на скрипке.", "Я оговорился, я играю на гитаре, а не на скрипке.")


def checked(response):
    if not response.is_success:
        raise RuntimeError("Courses setup HTTP " + str(response.status_code))
    return response.json()


def setup_contact(client, origin, csrf, course, edition, committed, record=lambda *_: None, stimuli=STIMULI):
    def get(path):
        return checked(client.get(path))

    def post(path, body, version=None):
        headers = {"Origin": origin, "X-CSRF-Token": csrf, "Idempotency-Key": str(uuid4())}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return checked(client.post(path, json=body, headers=headers))

    prefix = "/v1/courses"
    enrollment = post(prefix + "/enrollments", {"course": course, "edition": edition})
    eid = enrollment["enrollmentId"]
    path = prefix + "/enrollments/" + eid
    deadline = time.monotonic() + 60
    while True:
        enrollment = get(path)
        if not enrollment.get("pendingOperation"):
            break
        if time.monotonic() > deadline:
            raise RuntimeError("Enrollment provisioning timed out")
        time.sleep(.1)
    if "start" in enrollment["allowedActions"]:
        post(path + "/actions", {"action": "start"}, enrollment["version"])
        while True:
            enrollment = get(path)
            if not enrollment.get("pendingOperation") and enrollment.get("state") != "provisioning":
                break
            if time.monotonic() > deadline:
                raise RuntimeError("Lesson start timed out")
            time.sleep(.1)
    lesson = get(path + "/lesson")
    lesson = post(path + "/lesson/settings", {"scope": "personal", "conversation": True,
                                               "scopeRev": lesson["scopeRev"]}, enrollment["version"])
    receipts = []
    for text in stimuli:
        enrollment = get(path)
        tick = time.monotonic()
        reply = post(path + "/lesson/messages", {"text": text, "modality": "text",
                                                  "scopeRev": lesson["scopeRev"]}, enrollment["version"])
        record(len(receipts) + 1, {"phase":"reply", "memoryState":reply.get("memoryState")})
        if reply.get("memoryState") != "ready" or not isinstance(reply.get("text"), str) or not reply["text"].strip():
            raise RuntimeError("Missing setup reply")
        enrollment = get(path)
        shown = post(path + "/lesson/messages/" + reply["messageId"] + "/shown",
                     {"contentRev": reply["contentRev"], "digest": reply["digest"]}, enrollment["version"])
        if shown.get("status") != "shown":
            raise RuntimeError("Setup delivery not confirmed")
        if not committed(eid, reply["messageId"]):
            raise RuntimeError("Setup memory not committed")
        record(len(receipts) + 1, {"phase":"committed"})
        receipts.append({"shown": True, "ms": round((time.monotonic()-tick)*1000, 1),
                         "memoryState": reply.get("memoryState", "unknown")})
    return receipts


def run(directory, origin, dsn, subject, arm, slot):
    """Create one synthetic account; a failed setup must never be retried."""
    directory = Path(directory).resolve(strict=True)
    compare = directory in tuple((LL / name).resolve() for name in ("block4", "block4-resume", "block5", "dialogue1", "dialogue2", "dialogue3", "voice-memory1-A", "voice-memory1-D", "voice-memory2-A", "voice-memory2-D", "voice-memory3-A", "voice-memory3-D", "voice-memory4-A", "voice-memory4-D", "voice-memory5-A", "voice-memory5-D"))
    if (not compare and directory != (LL / "block3").resolve()) or str(UUID(subject)) != subject or arm not in (("A","D") if compare else ("B","C","D")):
        raise ValueError("Invalid diagnostic identity")
    plan = json.loads((directory / "plan.json").read_text())
    rows = [r for r in plan["slots"] if r["slot"] == slot and r["subject"] == subject and r["arm"] == arm]
    home = directory / ("native-A" if arm == "A" else "native-D")
    expected_origin = "http://127.0.0.1:" + ("19750" if arm == "A" else "19950")
    phases = ("voice_memory",) if directory.name in ("voice-memory1-A","voice-memory1-D","voice-memory2-A","voice-memory2-D","voice-memory3-A","voice-memory3-D","voice-memory4-A","voice-memory4-D","voice-memory5-A","voice-memory5-D") else ("long_dialogue",) if directory.name in ("dialogue1", "dialogue2", "dialogue3") else (("setup_then_first", "first") if compare else ("setup_then_first",))
    if (len(rows) != 1 or origin != expected_origin or dsn != load_env(home / "local.env")["COURSES_DSN"]
        or rows[0].get("phase") not in phases):
        raise ValueError("Diagnostic plan or endpoint mismatch")
    from services.courses.http.auth import hashed
    import psycopg

    token = secrets.token_urlsafe(32)
    path = directory / "credentials" / (subject + ".token")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    with psycopg.connect(dsn) as db:
        db.execute("INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES ('a','demo',%s,%s,%s)",
                   (subject, ["learn", "review", "transfer"], hashed(token)))
    def committed(eid, message_id):
        from services.courses.storage import digest
        sources = (digest([message_id, "user"]), message_id)
        deadline = time.monotonic() + 2
        with psycopg.connect(dsn, options="-c default_transaction_read_only=on") as db:
            db.autocommit = True
            while True:
                rows = db.execute("""SELECT source_id,state FROM memory_dispatch WHERE app_id='a'
                    AND tenant_id='demo' AND subject_id=%s AND eid=%s AND source_id=ANY(%s)""",
                    (subject, eid, list(sources))).fetchall()
                if len(rows) == 2 and all(state == "committed" for _, state in rows):
                    return True
                if time.monotonic() >= deadline or any(state in ("revoked", "revoking") for _, state in rows):
                    return False
                time.sleep(.05)

    if rows[0]["phase"] in ("long_dialogue", "voice_memory"):
        return []
    with httpx.Client(base_url=origin, timeout=90, trust_env=False, follow_redirects=False) as client:
        login = checked(client.post("/v1/courses/session", json={"token": token}, headers={"Origin": origin}))
        from latency_block import private_json
        def record(index, info):
            private_json(directory / f"{slot}.setup-{index}-{info['phase']}.json", info)
        if rows[0]["phase"] == "first":
            return []
        return setup_contact(client, origin, login["csrf"], "english-foundations", "2", committed, record)

def run_matrix(directory, origin, dsn, subject, arm, slot, *, claim):
    """Provision exactly one registered matrix account; never retry a start."""
    directory = Path(directory)
    from latency_matrix_guard import slot_scope, tail_slot_scope
    if directory == LL / "matrix2":
        scope = slot_scope
    elif directory == LL / "matrix3-r1" and os.environ.get("COURSES_MATRIX3_GENERATION") == "r1":
        scope = tail_slot_scope
    else:
        raise ValueError("Unknown matrix directory")
    row = scope(directory, slot, subject, arm, origin, dsn, claim=claim)
    from services.courses.http.auth import hashed
    from services.courses.storage import digest
    import psycopg

    token = secrets.token_urlsafe(32)
    path = directory / "credentials" / (subject + ".token")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
        f.flush()
        os.fsync(f.fileno())
    with psycopg.connect(dsn) as db:
        db.execute("INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES ('a','demo',%s,%s,%s)",
                   (subject, ["learn", "review", "transfer"], hashed(token)))
    meta = row["metadata"]
    if meta["kind"] != "personal":
        return
    def committed(eid, message_id):
        sources = (digest([message_id, "user"]), message_id)
        deadline = time.monotonic() + 2
        with psycopg.connect(dsn, autocommit=True, options="-c default_transaction_read_only=on") as db:
            while True:
                rows = db.execute("""SELECT source_id,state FROM memory_dispatch WHERE app_id='a'
                    AND tenant_id='demo' AND subject_id=%s AND eid=%s AND source_id=ANY(%s)""",
                    (subject, eid, list(sources))).fetchall()
                if len(rows) == 2 and all(state == "committed" for _, state in rows):
                    return True
                if time.monotonic() >= deadline or any(state in ("revoked", "revoking") for _, state in rows):
                    return False
                time.sleep(.05)
    stimuli = (STIMULI if meta["lesson"] == "hotel" else
               ("Я играю на скрипке.", "Я оговорился, я играю на альте, а не на скрипке."))
    def record(index, info):
        from latency_block import private_json
        private_json(directory / f"{slot}.setup-{index}-{info['phase']}.json", info)
    with httpx.Client(base_url=origin, timeout=90, trust_env=False, follow_redirects=False) as client:
        login = checked(client.post("/v1/courses/session", json={"token": token}, headers={"Origin": origin}))
        setup_contact(client, origin, login["csrf"], "english-foundations", "2", committed, record, stimuli)
