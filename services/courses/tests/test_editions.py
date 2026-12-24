"""Acceptance using the real router and a disposable database, never a live queue."""

import os
import socket
import sys
from copy import deepcopy
from urllib.parse import urlsplit

import pytest

from services.courses import lesson, worker
from services.courses.pilot import seed
from services.courses.storage import connect, uid

from .client import PREFIX, Client, fixture

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_FAULT_TEST") != "1",
    reason="requires an isolated synthetic database",
)


def guard(monkeypatch):
    database = urlsplit(os.environ["COURSES_DSN"])
    if (database.hostname, database.port) != ("127.0.0.1", 18552) or database.query:
        pytest.fail("Use the isolated faults database on loopback port 18552")

    assert not any(key.startswith(("DEEPTUTOR_", "OPENROUTER_")) for key in os.environ)
    assert os.environ.get("COURSES_ROUTES", "reference") == "reference"
    assert os.environ.get("COURSES_ENGINE", "reference") == "reference"
    assert "services.courses.engine.deeptutor" not in sys.modules
    original = socket.socket.connect

    def restricted(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            assert address[0] == "127.0.0.1" and address[1] in (18552, 18572)
        return original(sock, address)

    monkeypatch.setattr(socket.socket, "connect", restricted)
    with connect() as db:
        assert not db.execute(
            "SELECT 1 FROM outbox WHERE available IS NOT NULL"
        ).fetchone()
    return seed()


def course():
    m = fixture()
    m["course"] = "synthetic-" + uid()
    return m


def enroll(c, m):
    e = c.post("/enrollments", {"course": m["course"]})
    path = "/enrollments/" + e["enrollmentId"]
    assert worker.tick(lesson.apply)
    assert c.get(path)["state"] == "ready"
    return path


def act(c, path, name, *, key=None):
    r = c.post(path + "/actions", {"action": name}, c.get(path)["version"], key)
    if r["state"] == "accepted":
        assert worker.tick(lesson.apply)
    return c.get(path)


def ack(c, path, status="shown"):
    v = c.get(path)
    card = v["current"]
    c.post(
        path + "/deliveries/" + card["deliveryId"] + "/ack",
        {"attemptId": card["attemptId"], "digest": card["digest"], "status": status},
        v["version"],
    )
    return c.get(path)


def submissions(path, v):
    return path + "/attempts/" + v["current"]["attemptId"] + "/submissions"


def answer(c, path, text):
    v = c.get(path)
    r = c.post(
        submissions(path, v),
        {"action": "answer", "text": text},
        v["version"],
        status=202,
    )
    assert worker.tick(lesson.apply)
    assert c.get("/operations/" + r["operationId"])["state"] == "confirmed"
    return c.get(path)


def test_versions_and_revocation(monkeypatch):
    tokens = guard(monkeypatch)
    author, first, second = [
        Client(tokens["a-" + role]) for role in ("author", "student", "other")
    ]
    m = course()
    eid = author.publish(m)
    path = enroll(first, m)
    act(first, path, "start")
    v = ack(first, path)
    m["edition"] = "2"
    m["lessons"][0]["source"].update(version="2", text="Hot drinks and water.")
    assert author.post("/previews", {"manifest": m}, status=422)["field"].endswith(
        ".source.text"
    )
    m["lessons"][0]["source"]["text"] = "Our menu: tea, water and coffee."
    new_id = author.publish(m)
    assert new_id != eid and first.get(path) == v
    path2 = enroll(second, m)
    assert second.get(path2)["editionId"] == new_id
    link = f"/editions/{eid}/materials/menu"
    assert (
        first.get(link)["text"]
        != second.get(f"/editions/{new_id}/materials/menu")["text"]
    )
    before = first.get("/catalog")
    m["edition"] = "3"
    m["lessons"][0]["activities"][0]["goals"] = ["unregistered"]
    assert author.post("/previews", {"manifest": m}, status=422)["field"].endswith(
        ".goals"
    )
    assert first.get("/catalog") == before
    with connect() as db:
        db.execute(
            "UPDATE materials SET revoked=true WHERE edition_id=%s AND source='menu'",
            (eid,),
        )
    first.get(link, 404)
    assert first.get(path, 403)["code"] == "material_revoked"
    first.post(submissions(path, v), {"action": "skip"}, v["version"], status=404)
    assert second.get(path2)["editionId"] == new_id


def test_new_subjects_and_codes(monkeypatch):
    tokens = guard(monkeypatch)
    m = course()
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    m["edition"] = "2"
    m["title"] = "На рынке"
    m["goals"] = {"purchase": "Вежливо попросить фрукт"}
    m["criteria"] = {"purchase": m["criteria"]["polite-request"]}
    market = deepcopy(m["lessons"][0])
    m["lessons"] = [market]
    market.update(
        id="market",
        scene="market",
        title="Фруктовая лавка",
        next=None,
        source={
            "id": "stall",
            "text": "Fruit: apple, pear, orange.",
            "fragment": "today",
            "version": "1",
            "access": "published",
        },
    )
    for task, fruit, ru in zip(
        market["activities"],
        ("apple", "pear", "orange"),
        ("яблоко", "грушу", "апельсин"),
        strict=True,
    ):
        article = "a" if fruit == "pear" else "an"
        task.update(
            id="fruit." + fruit,
            goals=["purchase"],
            prompt=f"Вежливо попроси {ru}.",
            cue="Which fruit would you like?",
            example=f"Can I have {article} {fruit}, please?",
            rule={"items": [fruit], "quantity": None},
        )
    Client(tokens["a-author"]).publish(m)
    c = Client(tokens["a-student"])
    path = enroll(c, m)
    assert act(c, path, "start")["current"]["activity"] == "fruit.apple"
    ack(c, path)
    act(c, path, "hint")
    ack(c, path)
    assert not answer(c, path, "Can I have an apple, please?")["feedback"]["credit"]
    assert act(c, path, "next")["current"]["activity"] == "fruit.pear"
    ack(c, path)
    final = answer(c, path, "May I get a pear, please?")
    assert final["state"] == "completed" and final["feedback"]["credit"] == ["purchase"]
    last = c.c.get(
        PREFIX + path + "/progress", headers={"X-Course-Protocol": "course.v2"}
    ).json()["attempts"][-1]
    session = c.get(path + "/lesson")
    report = c.post(
        path + "/lesson/feedback-deliveries",
        {
            "attemptId": last["attemptId"],
            "operationId": last["operationId"],
            "locale": "ru",
            "scopeRev": session["scopeRev"],
            "generation": session["generation"],
        },
        final["version"],
    )
    assert [part["kind"] for part in report["parts"]] == ["achievement", "completion"]
    assert "предмет" in report["parts"][0]["text"]


def test_foreign_resources_and_logout(monkeypatch):
    t = guard(monkeypatch)
    m = course()
    author = Client(t["a-author"])
    ed = author.publish(m)
    c = Client(t["a-student"])
    path = enroll(c, m)
    key = uid()
    act(c, path, "start", key=key)
    view = ack(c, path)
    source = f"/editions/{ed}/materials/menu"
    lookup = "/operations/by-key/" + key
    op = "/operations/" + c.get(lookup)["operationId"]
    author.get(path + "/progress", 403)
    assert c.get(source)["text"]
    for account in ("a-other", "b-student"):
        foreign = Client(t[account])
        foreign.c.headers.update({"x-subject-id": "student", "x-app-id": "a"})
        for location in (path, path + "/progress", lookup, op):
            assert foreign.get(location, 404) == foreign.get(
                "/enrollments/" + uid(), 404
            )
        foreign.post(
            submissions(path, view), {"action": "skip"}, view["version"], status=404
        )
        foreign.post(
            path + "/transfers", {"target": "reference"}, view["version"], status=403
        )
        foreign.get("/transfers/" + uid(), 403)
        if account == "b-student":
            foreign.get(source, 404)
        else:
            # Shared edition text is public within the authorized product.
            assert foreign.get(source) == c.get(source)
            own = enroll(foreign, m)
            act(foreign, own, "start")
            local = ack(foreign, own)
            foreign.post(
                submissions(own, view), {"action": "skip"}, local["version"], status=404
            )
    assert c.get(path) == view
    for name in ("a-pilot", "b-pilot"):
        operator = Client(t[name])
        operator.post(
            path + "/transfers", {"target": "reference"}, view["version"], status=404
        )
        operator.get(path + "/progress", 404)
    cookie = c.c.cookies.get("courses_session")
    assert (
        c.c.delete(PREFIX + "/session", headers={"idempotency-key": uid()}).status_code
        == 204
    )
    c.c.cookies.set("courses_session", cookie)
    for location in (path, path + "/progress", lookup, op, source):
        c.get(location, 401)
    c.post(submissions(path, view), {"action": "skip"}, view["version"], status=401)
    c.post(path + "/transfers", {"target": "reference"}, view["version"], status=401)
    with connect() as db:
        assert db.execute(
            "SELECT count(*) FROM outbox WHERE available IS NOT NULL"
        ).fetchone() == (0,)
