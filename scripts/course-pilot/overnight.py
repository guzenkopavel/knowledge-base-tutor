"""Two real local calendar dates for synthetic learners, without changing a clock."""

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from services.courses.http.auth import hashed
from services.courses.storage import connect, uid
from services.courses.tests.client import PREFIX, Client
from services.courses.tests.test_interaction import Session

zone = ZoneInfo(os.environ.get("COURSES_CALENDAR_ZONE", "Australia/Darwin"))
home = Path(os.environ["COURSES_HOME"]) / "calendar"
home.mkdir(exist_ok=True, mode=0o700)


def now():
    return datetime.now(UTC).astimezone(zone)


def save(path, data):
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w"
    ) as f:
        json.dump(data, f)


def run(engine, mode, phase):
    os.environ["COURSES_ENGINE"] = engine
    path = home / (engine + "-" + mode + ".json")
    if phase == "start":
        if path.exists():
            raise RuntimeError("existing calendar run")
        token = uid() + uid()
        with connect() as db:
            db.execute(
                "INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES ('a','demo',%s,%s,%s)",
                (uid(), ["learn"], hashed(token)),
            )
        c = Client(token)
        eid = c.post("/enrollments", {"course": "english-foundations", "edition": "1"})[
            "enrollmentId"
        ]
        data = {"token": token, "eid": eid}
        save(path, data)
    else:
        data = json.loads(path.read_text())
        assert now().date() > datetime.fromisoformat(data["logout"]).date()
        c = Client(data["token"])
        eid = data["eid"]
    x = Session.__new__(Session)
    x.c = c
    x.eid = eid
    x.p = "/enrollments/" + eid
    x.l = x.p + "/lesson"
    x.secret = os.environ["COURSES_VOICE_SECRET"] = uid() + uid()
    v = x.wait()
    first = phase == "start"
    assert v["state"] == ("ready" if first else "between_lessons")
    if not first:
        assert len(c.get(x.p + "/progress")["attempts"]) == 1
        assert x.c.get(x.l)["mode"] == mode
    c.post(x.p + "/actions", {"action": "start" if first else "next"}, v["version"])
    x.ack()
    x.state = x.c.get(x.l)
    if x.state["mode"] != mode:
        x.mode(mode)
    x.call()
    x.event("start")
    if not first:
        x.event("partial", text="Can I have one towel?", inputRev=1)
    text = (
        "Could I get a cup of tea, please?"
        if first
        else "Can I have two towels, please?"
    )
    r = x.event("final", text=text, inputRev=2)
    if mode == "review":
        assert r["status"] == "review"
        c.post(
            x.l + "/turns/" + x.turn + "/resolve",
            {"inputRev": 2, "decision": "confirmAnswer", "text": text},
            x.v,
        )
    else:
        assert r["status"] == "accepted"
    result = x.wait()
    assert result["state"] == ("between_lessons" if first else "completed")
    assert set(result["feedback"]["credit"]) == (
        {"polite-request"} if first else {"polite-request", "quantity"}
    )
    count = len(c.get(x.p + "/progress")["attempts"])
    assert count == (1 if first else 2)
    assert (
        c.c.delete(PREFIX + "/session", headers={"idempotency-key": uid()}).status_code
        == 204
    )
    stamp = now()
    print(
        engine,
        mode,
        phase,
        stamp.isoformat(),
        stamp.astimezone(UTC).isoformat(),
        count,
        result["state"],
        flush=True,
    )
    if first:
        save(path, dict(data, logout=stamp.isoformat()))
    else:
        save(
            path, {"eid": eid, "logout": data["logout"], "completed": stamp.isoformat()}
        )


for engine in ["reference", "deeptutor"]:
    for mode in ["review", "auto"]:
        run(engine, mode, sys.argv[1])
