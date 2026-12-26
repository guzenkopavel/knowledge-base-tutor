"""Check the browser counters and read the corrected fact in a new session."""

import json
import os
import sys

from services.courses.companion_client import Companion
from services.courses.storage import connect, uid


def verify(report, subject):
    if report["stage"] != "ok":
        raise ValueError("incomplete browser run")
    if not (
        report["connections"] == 1 and report["windows"] >= 1 and report["ends"] == 2
    ):
        raise ValueError("incomplete pair")
    with connect() as db:
        if db.info.host != "127.0.0.1" or db.info.port != 19549:
            raise ValueError("isolated Courses required")
        rows = db.execute(
            """SELECT sum(played), sum(complete::int), min(rate), max(rate),
                      min(call_id), max(call_id), min(delivery), max(delivery)
                 FROM delivery_parts WHERE subject_id=%s AND app_id='a' AND tenant_id='demo'
                GROUP BY playback_id""",
            (subject,),
        ).fetchall()
        if (
            len(rows) != 2
            or len({r[4] for r in rows}) != 1
            or len({r[6] for r in rows}) != 2
            or any(
                r[1:4] != (1, 24000, 24000) or r[4] != r[5] or r[6] != r[7]
                for r in rows
            )
            or sorted(r[0] for r in rows)
            != sorted(item["samples"] for item in report["results"])
        ):
            raise ValueError("playback evidence mismatch")
        if db.execute(
            "SELECT 1 FROM verdicts WHERE subject_id=%s", (subject,)
        ).fetchone():
            raise ValueError("unexpected grading")
    client = Companion("a", "demo", subject, "tutor", None, uid())
    packet = client.context("Which instrument do I play now?", 4096)
    values = [
        f["value"].lower() for f in packet["facts"] if f["field"] == "music.instrument"
    ]
    status = packet["coverage"]["semantic"]
    if status not in ("ready", "empty", "unavailable", "disabled"):
        raise ValueError("unknown search coverage")
    return {
        "dbComplete": len(rows),
        "freshSessionSemantic": status,
        "correctedFact": values == ["альте"],
    }


if __name__ == "__main__":
    if (
        os.environ.get("COURSES_TTS_ISOLATED") != "1"
        or os.environ.get("COURSES_MV_TEST") != "1"
    ):
        raise SystemExit("isolated pilot required")
    checks = verify(json.load(sys.stdin), os.environ["PILOT_NEW_SUBJECT"])
    print(json.dumps(checks))
    if not checks["correctedFact"]:
        raise SystemExit(1)
