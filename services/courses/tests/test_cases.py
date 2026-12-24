"""Synthetic pilot only. Requires the published A1 v1 and a running worker."""

import json
import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from services.courses.contracts import CONTRACTS
from services.courses.http.auth import hashed
from services.courses.storage import connect, uid

from .client import Client

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_CASES") != "1", reason="Requires isolated pilot and queue"
)

ROUTES = [
    ("A04", "A05", "A06", "A09"),
    ("A02", "A07"),
    ("A01", "A05", "A10"),
    ("A03", "A05", "A08"),
    ("A11",),
]


def run_route(names):
    token = secrets.token_urlsafe(32)
    fixture = next(
        (CONTRACTS.parents[1] / "KnowledgeBase/SDD").rglob(
            "*persea-courses-core/inputs/a1-v1.json"
        )
    )
    cases = {x["id"]: x for x in json.loads(fixture.read_text())["cases"]}
    with connect() as db:
        db.execute(
            "INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES ('a','demo',%s,%s,%s)",
            (uid(), ["learn"], hashed(token)),
        )
    c = Client(token)
    view = c.post("/enrollments", {"course": "english-foundations", "edition": "1"})
    path = "/enrollments/" + view["enrollmentId"]

    def read():
        stop = time.monotonic() + 240
        while True:
            row = c.get(path)
            if not row["pendingOperation"]:
                return row
            if time.monotonic() >= stop:
                raise TimeoutError(row["pendingOperation"])
            time.sleep(0.35)

    def action(name):
        c.post(path + "/actions", {"action": name}, read()["version"])

    def ack(status="shown"):
        v = read()
        card = v["current"]
        c.post(
            path + "/deliveries/" + card["deliveryId"] + "/ack",
            {
                "attemptId": card["attemptId"],
                "digest": card["digest"],
                "status": status,
            },
            v["version"],
        )

    assert read()["state"] == "ready"
    print(os.environ["COURSES_ENGINE"], names[0], view["editionId"], flush=True)
    for i, name in enumerate(names):
        case = cases[name]
        action("next" if i else "start")
        assert read()["current"]["activity"] == case["activity"]
        ack()
        if case.get("shownExample"):
            action("hint")
            ack("interrupted")
            action("repeat")
            ack()
            action("pause")
            action("resume")
        v = read()
        aid = v["current"]["attemptId"]
        endpoint = path + "/attempts/" + aid + "/submissions"
        body = (
            {"action": "answer", "text": case["answer"]}
            if "answer" in case
            else {"action": "skip"}
        )
        key = uid()
        first = c.post(endpoint, body, v["version"], key)
        by_key = c.get("/operations/by-key/" + key)
        assert by_key["operationId"] == first["operationId"]
        after = read()
        receipt = c.post(endpoint, body, v["version"], key)
        assert (
            receipt["state"] == "confirmed"
            and receipt["operationId"] == first["operationId"]
            and read() == after
        )
        result = after["feedback"]
        assert (
            result["criteria"] == case["criteria"]
            and result["credit"] == case["credit"]
        )
        assert result["assistance"] == (
            "example" if case.get("shownExample") else "none"
        )
        with connect() as db:
            proof = db.execute(
                "SELECT proof FROM evidence WHERE op=%s", (receipt["operationId"],)
            ).fetchone()[0]["data"]
        assert ("native" in proof) == (os.environ["COURSES_ENGINE"] == "deeptutor")
        assert (
            proof["criteria"] == case["criteria"] and proof["credit"] == case["credit"]
        )
        print(
            names[0],
            name,
            result["criteria"],
            result["credit"],
            after["state"],
            proof.get("native"),
            flush=True,
        )
    if names[-1] in {"A07", "A09"}:
        assert after["state"] == "completed"
    return view["editionId"]


def test_cases():
    route = os.environ["COURSES_TEST_ENGINE"]
    assert route in ("reference", "deeptutor")
    os.environ["COURSES_ENGINE"] = route
    with ThreadPoolExecutor(max_workers=3) as pool:
        editions = set(pool.map(run_route, ROUTES))
    assert len(editions) == 1
