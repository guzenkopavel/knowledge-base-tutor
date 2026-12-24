"""Run alone against a private, idle pilot. No external workers."""

import os

import pytest

from ..contracts import Failure
from ..engine.routes import engine
from ..storage import connect, uid
from .test_interaction import Session
from .test_transfer import Journey

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_MV_TRANSFER") != "1", reason="requires private idle pilot"
)


def test_voice_cutover(monkeypatch):
    j = Journey(monkeypatch, "deeptutor")
    j.action("start")
    j.client.get(j.path + "/lesson")
    j.action("hint")
    x = Session.__new__(Session)
    x.c = j.client
    x.eid = j.eid
    x.p = j.path
    x.l = x.p + "/lesson"
    x.secret = uid()
    monkeypatch.setenv("COURSES_VOICE_SECRET", x.secret)
    x.state = x.c.get(x.l)
    x.mode("auto")
    x.v = j.view()["version"]
    x.call()
    x.event("start")
    before = j.view()["current"]

    def sources():
        with connect() as db:
            return db.execute(
                "SELECT source_id FROM memory_dispatch WHERE eid=%s ORDER BY source_id",
                (j.eid,),
            ).fetchall()

    initial = sources()
    assert initial
    state = x.c.get(x.l)
    j.complete(j.begin("reference"))
    assert j.view()["current"] == before
    x.event("final", expected=403)
    with monkeypatch.context() as only:
        engine.cache_clear()
        only.setenv("COURSES_ROUTES", "reference")
        only.setenv("COURSES_ENGINE", "reference")
        only.delenv("COURSES_ROUTER_ENV", raising=False)
        with pytest.raises(Failure):
            engine("deeptutor")
        x.state = x.c.get(x.l)
        assert x.state["mode"] == "auto"
        assert x.state["generation"] > state["generation"]
        assert x.state["sceneId"] == state["sceneId"] and sources() == initial
        x.mode("review")
        x.mode("auto")
        x.v = j.view()["version"]
        x.call()
        x.event("start")
        r = x.event("final", text="Can I have tea, please?")
        assert r["status"] == "accepted"
        j.wait()
        assert j.view()["feedback"]["credit"] == []
        assert j.view()["feedback"]["assistance"] == "example"
        j.action("next")
        j.submit("May I have some water, please?")
        assert j.view()["state"] == "between_lessons"
    final = j.stats()
    after = sources()
    j.complete(j.begin("deeptutor"))
    assert j.stats() == final and sources() == after
    assert x.c.get(x.l)["mode"] == "auto"
    x.event("final", expected=403)
    j.action("next")
    j.submit("Can I have two towels, please?")
    assert j.view()["state"] == "completed"
