"""Reusable synthetic Courses exercises and payload-free observations for local pilots."""
from collections import Counter
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import time
from uuid import uuid4, uuid5, UUID

import httpx
import psycopg

TEXT = {
    "personal": "Я играю на гитаре. Объясняй по-русски.",
    "role": "Could I get a cup of tea, please?",
}


def configuration(flag):
    """The complete experimental bundle. It cannot isolate individual effects."""
    if flag not in ("0", "1"):
        raise ValueError("Invalid rehearsal configuration")
    return {
        "MEMORY_ENGINE_WAKEUP": flag,
        "MEMORY_COURSE_COLD_BANK_WAIT": flag,
        "COURSES_ASSESSMENT_EARLY_DISPATCH": flag,
    }


def schedule(run):
    seed = UUID(run)
    rows = []
    # Counterbalance order within each scope and keep every subject independent.
    for kind, flags in (("personal", (0, 1)), ("role", (1, 0)),
                        ("personal", (1, 0)), ("role", (0, 1))):
        for flag in flags:
            slot = uuid5(seed, f"wakeup/{len(rows)}/{kind}/{flag}")
            rows.append(dict(slot=str(slot), subject=str(uuid5(slot, "subject")),
                             kind=kind, wakeup=flag))
    return rows



def request(client, method, path, body=None, headers=None):
    response = client.request(method,path,json=body,headers=headers)
    if not response.is_success:
        raise RuntimeError("HTTP "+str(response.status_code))
    return response.json()


def exercise(row, runtime, report, between=None, drain_seconds=2):
    from services.courses.http.auth import hashed
    token = secrets.token_urlsafe(32)
    dsn = json.loads(Path(runtime["dsnFile"]).read_text())["dsn"]
    with psycopg.connect(dsn) as db:
        db.execute("""INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash)
            VALUES ('a','demo',%s,%s,%s)""",(row["subject"],["learn","review","transfer"],hashed(token)))
    origin = runtime["origin"]
    salt = Path(runtime["traceSaltFile"]).read_text()
    if len(salt.encode()) < 32:
        raise ValueError("Missing trace salt")
    with httpx.Client(base_url=origin,timeout=90,trust_env=False,follow_redirects=False,
                      transport=httpx.HTTPTransport(retries=0)) as client:
        login = request(client,"POST","/v1/courses/session",{"token":token},{"Origin":origin})
        def post(path,body,version=None,trace_id=None):
            h = {"Origin":origin,"X-CSRF-Token":login["csrf"],"Idempotency-Key":str(uuid4())}
            if version is not None:
                h["If-Match"] = f'"{version}"'
            if trace_id is not None:
                trace_id["trace"] = hmac.new(salt.encode(),h["Idempotency-Key"].encode(),hashlib.sha256).hexdigest()[:32]
            return request(client,"POST",path,body,h)
        prefix = "/v1/courses"
        e = post(prefix+"/enrollments",{"course":"english-foundations","edition":"2"})
        path = prefix+"/enrollments/"+e["enrollmentId"]
        deadline = time.monotonic()+60
        def current(started=False):
            while True:
                value = request(client,"GET",path)
                if not value.get("pendingOperation") and (not started or value.get("state") != "provisioning"):
                    return value
                if time.monotonic() >= deadline:
                    raise RuntimeError("Enrollment provisioning timed out")
                time.sleep(.1)
        e = current()
        if "start" in e["allowedActions"]:
            post(path+"/actions",{"action":"start"},e["version"])
            e = current(True)
        lesson = request(client,"GET",path+"/lesson")
        lesson = post(path+"/lesson/settings",{"scope":row["kind"],"conversation":True,
                      "scopeRev":lesson["scopeRev"]},e["version"])
        def turn(text, result):
            e = current(True)
            start = time.monotonic()
            reply = post(path+"/lesson/messages",{"text":text,"modality":"text",
                         "scopeRev":lesson["scopeRev"]},e["version"],result)
            result["replyMs"] = round((time.monotonic()-start)*1000,1)
            result["memory"] = reply.get("memoryState")
            if reply.get("memoryState") != "ready" or not isinstance(reply.get("text"),str) or not reply["text"].strip():
                raise RuntimeError("Unproven reply")
            e = current(True)
            shown = post(path+"/lesson/messages/"+reply["messageId"]+"/shown",
                         {"contentRev":reply["contentRev"],"digest":reply["digest"]},e["version"])
            if shown.get("status") != "shown":
                raise RuntimeError("Unconfirmed delivery")
            result["shown"] = True
            from services.courses.storage import digest as source_digest
            mid = reply["messageId"]
            sources = (source_digest([mid,"user"]),mid)
            deadline = time.monotonic()+drain_seconds
            with psycopg.connect(dsn,autocommit=True,options="-c default_transaction_read_only=on") as db:
                while True:
                    rows = db.execute("""SELECT source_id,state FROM memory_dispatch
                        WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s AND eid=%s
                        AND source_id=ANY(%s)""",
                        (row["subject"],e["enrollmentId"],list(sources))).fetchall()
                    if len(rows)==2 and all(state=="committed" for _,state in rows):
                        result["committed"] = True
                        break
                    if time.monotonic() >= deadline or any(state in ("revoked","revoking") for _,state in rows):
                        result["committed"] = False
                        result["dispatchStates"] = dict(Counter(state for _,state in rows))
                        break
                    time.sleep(.05)
        turn(row.get("text",TEXT[row["kind"]]),report)
        if between:
            if not report.get("committed"):
                raise RuntimeError("First turn not committed")
            between(report)
            follow = {}
            turn(row.get("follow","Расскажи подробнее." if row["kind"]=="personal" else "Thank you."),follow)
            report["second"] = follow
    return report


def observations(runtime, trace, status_start):
    spans = []
    for line in Path(runtime["spans"]).read_text().splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if item.get("trace") == trace:
            spans.append({k:item[k] for k in ("service","stage","ok","offset_us","duration_us") if k in item})
    counts = Counter()
    with Path(runtime["hindsightStatus"]).open("rb") as f:
        f.seek(status_start)
        for line in f.read().splitlines():
            match = re.fullmatch(rb"[0-9]+ ([1-5][0-9][0-9]|timeout|connection|error) ([0-9a-f]{32}|-)",line)
            if not match:
                raise ValueError("Invalid Hindsight observation")
            if match[2].decode() == trace:
                counts[match[1].decode()] += 1
    semantic = [x["stage"][9:] for x in spans if x.get("stage","").startswith("semantic_")]
    return dict(spans=spans,hindsight=dict(counts),semantic=semantic[-1] if semantic else "unknown")


