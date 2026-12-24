"""Provider-backed grading matrix. Ingress events here complement the real audio test."""

import json
import os
from time import monotonic

import pytest

from ..contracts import CONTRACTS
from ..storage import connect, uid
from .client import Client
from .test_cases import ROUTES
from .test_interaction import Session

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_MATRIX") != "1",
    reason="dedicated published pilot and real worker",
)


@pytest.mark.parametrize("auto", [False, True], ids=["review", "auto"])
@pytest.mark.parametrize("route", ROUTES, ids=[r[0] for r in ROUTES])
def test_voice_matrix(monkeypatch, auto, route):
    cases = {
        r["id"]: r
        for r in json.loads(
            next(
                (CONTRACTS.parents[1] / "KnowledgeBase/SDD").rglob(
                    "*persea-courses-memory-voice/inputs/a1-v1.json"
                )
            ).read_text()
        )["cases"]
    }
    x = Session(monkeypatch, auto)
    for i, name in enumerate(route):
        if i:
            if name == "A07":
                # Reauthenticate without a local draft, as after returning on another day.
                x.c = Client(x.login_token)
            x.c.post(x.p + "/actions", {"action": "next"}, x.wait()["version"])
            x.ack()
        case = cases[name]
        if case.get("shownExample"):
            x.c.post(x.p + "/actions", {"action": "hint"}, x.v)
            v = x.wait()
            c = v["current"]
            x.c.post(
                x.p + "/deliveries/" + c["deliveryId"] + "/ack",
                {
                    "attemptId": c["attemptId"],
                    "digest": c["digest"],
                    "status": "interrupted",
                },
                v["version"],
            )
            for action in ["repeat", "pause", "resume"]:
                x.c.post(x.p + "/actions", {"action": action}, x.wait()["version"])
                if action == "repeat":
                    x.ack()
        v = x.wait()
        assert v["current"]["activity"] == case["activity"]
        x.v = v["version"]
        x.state = x.c.get(x.l)
        if auto and x.state["mode"] != "auto":
            x.mode("auto")
        x.call()
        assert x.event("start")["status"] == "accepted"
        skip = case.get("action") == "skip"
        text = case.get("answer", "Пропустить")
        start = monotonic()
        r = x.event("final", text=text)
        if auto and not skip:
            assert r["status"] == "accepted"
        else:
            assert r["status"] == "review"
            body = (
                {"inputRev": 1, "decision": "explicitSkip"}
                if skip
                else {"inputRev": 1, "decision": "confirmAnswer", "text": text}
            )
            k = uid()
            p = x.l + "/turns/" + x.turn + "/resolve"
            r = x.c.post(p, body, x.v, k)
            assert x.c.post(p, body, x.v, k)["operationId"] == r["operationId"]
        accepted = monotonic()
        after = x.wait()
        elapsed = monotonic() - accepted
        assert x.c.get(x.l + "/turns/" + x.turn)["operationId"] == r["operationId"]
        assert x.c.get("/operations/" + r["operationId"])["state"] == "confirmed"
        result = after["feedback"]
        assert (result["credit"], result["criteria"]) == (
            case["credit"],
            case["criteria"],
        )
        assert result["assistance"] == (
            "example" if case.get("shownExample") else "none"
        )
        with connect() as db:
            proof = db.execute(
                "SELECT proof FROM evidence WHERE op=%s", (r["operationId"],)
            ).fetchone()[0]["data"]
            assert ("native" in proof) == (os.environ["COURSES_ENGINE"] == "deeptutor")
            assert db.execute(
                "SELECT count(*) FROM verdicts WHERE eid=%s", (x.eid,)
            ).fetchone() == (i + 1,)
        print(
            os.environ["COURSES_ENGINE"],
            auto,
            name,
            "receipt",
            round(accepted - start, 3),
            "verdict",
            round(elapsed, 3),
            flush=True,
        )
    if route[-1] in {"A07", "A09"}:
        assert after["state"] == "completed"
