import os

import pytest

from services.courses.pilot import seed
from services.courses.storage import connect, uid

from .client import PREFIX, Client, fixture

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_PILOT") != "1", reason="local PostgreSQL"
)


def test_catalog_permissions():
    t = seed()
    a = Client(t["a-author"])
    m = fixture()
    m["course"] = "pilot-" + uid()
    ed = a.publish(m)
    m["requiredCapabilities"].append("unavailable")
    a.post("/previews", {"manifest": m}, status=422)
    a.get("/enrollments/" + uid(), 403)
    student = Client(t["a-student"])
    user = Client(t["b-student"])
    path = f"/editions/{ed}/materials/menu"
    assert student.get(path)["text"] == m["lessons"][0]["source"]["text"]
    user.get(path, 404)
    student.post("/previews", {"manifest": m}, status=403)
    with connect() as db:
        db.execute("UPDATE materials SET revoked=true WHERE edition_id=%s", (ed,))
    student.get(path, 404)
    h = student.c.headers
    h["origin"] = "https://invalid.example"
    student.post("/enrollments", {"course": m["course"]}, status=403)
    h["origin"] = os.environ["COURSES_ORIGIN"]
    h["idempotency-key"] = uid()
    assert student.c.delete(PREFIX + "/session").status_code == 204
    student.get("/catalog", 401)


def test_foreign_key_and_session():
    t = seed()
    author = Client(t["a-author"])
    key = uid()
    author.post("/previews", {"manifest": fixture()}, key=key)
    assert author.get("/operations/by-key/" + key)["state"] == "confirmed"
    author.get("/operations/" + uid(), 404)
    for subject in ("a-other", "b-student"):
        c = Client(t[subject])
        c.get("/operations/by-key/" + key, 404)
        c.post(
            "/enrollments/" + uid() + "/attempts/" + uid() + "/submissions",
            {"action": "skip"},
            1,
            status=404,
        )
        c.post("/enrollments", {"course": "x", "subject": "pilot"}, status=422)
        c.post(
            "/enrollments/" + uid() + "/actions", {"action": "future"}, 1, status=422
        )
        c.c.headers["x-csrf-token"] = "forged"
        c.post("/enrollments", {"course": "x"}, status=403)
    token = author.c.cookies.get("courses_session")
    author.c.headers["idempotency-key"] = uid()
    assert author.c.delete(PREFIX + "/session").status_code == 204
    author.c.cookies.set("courses_session", token)
    author.get("/operations/by-key/" + key, 401)
