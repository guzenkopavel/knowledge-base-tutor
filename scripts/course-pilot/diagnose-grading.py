"""Preliminary C3 only. Run with PYTHONPATH set to the frozen pilot root and a dedicated worker."""

import json
import os
import sys
from pathlib import Path
from time import monotonic

from pytest import MonkeyPatch

from services.courses.storage import connect
from services.courses.tests.test_interaction import Session


def measure(case, auto):
    with MonkeyPatch.context() as env:
        x = Session(env, auto)
        assert x.event("start")["status"] == "accepted"
        result = x.event("final", text=case["answer"])
        if not auto:
            assert result["status"] == "review"
            result = x.c.post(
                x.l + "/turns/" + x.turn + "/resolve",
                {"decision": "confirmAnswer", "inputRev": 1, "text": case["answer"]},
                x.v,
            )
        received = monotonic()
        op = result["operationId"]
        view = x.wait()
        elapsed = monotonic() - received
        assert x.c.get("/operations/" + op)["state"] == "confirmed"
        for key in ("criteria", "credit"):
            assert view["feedback"][key] == case[key]
        with connect() as db:
            proof = db.execute(
                "SELECT proof FROM evidence WHERE op=%s", (op,)
            ).fetchone()[0]
            assert ("native" in proof["data"]) == (
                os.environ["COURSES_ENGINE"] == "deeptutor"
            )
        return elapsed


if __name__ == "__main__":
    if os.environ.get("COURSES_ORIGIN") != "http://127.0.0.1:18750":
        raise SystemExit("Requires isolated baseline")
    cases = json.loads(Path(sys.argv[1]).read_text())["cases"]
    case = next(c for c in cases if c["id"] == "A02")
    for engine in ("reference", "deeptutor"):
        os.environ["COURSES_ENGINE"] = engine
        for i in range(5):
            for auto in (False, True):
                print(engine, i, "auto" if auto else "review", "start", flush=True)
                print("confirmed", measure(case, auto), flush=True)
