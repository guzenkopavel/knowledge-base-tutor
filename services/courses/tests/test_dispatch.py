"""Durable handoff with a deliberately lost response, without a running dispatcher."""

import os

import pytest

from ..companion_client import Companion, CompanionError
from ..http.auth import resolve
from ..interaction import session
from ..interaction.dispatch import enqueue, memory_state, pump, revoke_pending
from ..storage import Store, connect, uid
from .test_transfer import Journey

pytestmark = pytest.mark.skipif(
    os.environ.get("COURSES_DISPATCH_TEST") != "1",
    reason="isolated database and no workers",
)


def test_delivery_retry(monkeypatch):
    monkeypatch.setattr(Companion, "enabled", staticmethod(lambda app: True))
    monkeypatch.setattr(Companion, "__init__", lambda self, *args: None)
    j = Journey(monkeypatch)
    calls = []

    def lost(self, **body):
        calls.append(body)
        if len(calls) == 1:
            raise CompanionError(503)
        return {"source": {"id": uid(), "rev": 1}}

    monkeypatch.setattr(Companion, "write", lost)
    first, second, third = uid(), uid(), uid()

    def load(db):
        actor = resolve(db, j.client.c.cookies.get("courses_session"))
        s = Store(db, actor)
        e = s.load(j.eid, lock=True)
        return s, e, session(s, e)

    with connect() as db:
        s, e, l = load(db)
        for source in [first, first, second]:
            assert (
                enqueue(s, e, l, source, "user", "SYNTHETIC_UNIT_MESSAGE") == "pending"
            )
        assert memory_state(s, l) == "pending"
    assert pump(first)
    assert not pump(second)
    with connect() as db:
        s, e, l = load(db)
        record = db.execute(
            "select ciphertext,state from memory_dispatch where source_id=%s", (first,)
        ).fetchone()
        assert (
            b"SYNTHETIC_UNIT_MESSAGE" not in record[0] and record[1] == "sent_unknown"
        )
        db.execute(
            "update memory_dispatch set next_try=now() where source_id=%s", (first,)
        )
    assert pump(first) and calls[0] == calls[1]
    assert not pump(first)
    with connect() as db:
        s, e, l = load(db)
        revoke_pending(s, e)
        l["memory_enabled"] = False
        assert enqueue(s, e, l, third, "user", "SYNTHETIC_UNIT_MESSAGE") == "off"
        assert db.execute(
            "SELECT state,ciphertext IS NULL FROM memory_dispatch WHERE eid=%s ORDER BY created_at",
            (j.eid,),
        ).fetchall() == [("committed", True), ("revoked", True)]
    assert not pump(second) and not pump(third)


def test_live_revocation_after_lost_response(monkeypatch):
    if not os.getenv("COURSES_MESSAGES_LIVE"):
        pytest.skip("requires live Memory")
    j = Journey(monkeypatch)
    source = uid()
    with connect() as db:
        s = Store(db, resolve(db, j.client.c.cookies.get("courses_session")))
        e = s.load(j.eid, lock=True)
        l = session(s, e)
        assert (
            enqueue(s, e, l, source, "user", "This is a temporary synthetic scene.")
            == "pending"
        )
    real = Companion.write

    def lost(self, **kw):
        result = real(self, **kw)
        assert result["source"]
        raise CompanionError(503)

    with monkeypatch.context() as patch:
        patch.setattr(Companion, "write", lost)
        assert pump(source)
    with connect() as db:
        s = Store(db, resolve(db, j.client.c.cookies.get("courses_session")))
        e = s.load(j.eid, lock=True)
        assert memory_state(s, l) == "pending"
        revoke_pending(s, e)
    assert pump(source)
    with connect() as db:
        assert db.execute(
            "SELECT state,ciphertext IS NULL FROM memory_dispatch WHERE source_id=%s",
            (source,),
        ).fetchone() == ("revoked", True)
    c = Companion(*s.u, "tutor", l["scene_id"], l["lesson_id"])
    assert not c.context("temporary synthetic scene")["history"]


def test_only_confirmed_screen_can_flush_before_audio(monkeypatch):
    from types import SimpleNamespace

    from ..interaction import delivery

    actions = []
    s = SimpleNamespace(db=SimpleNamespace(commit=lambda: actions.append("commit")))
    m = {"message_id": uid(), "shown_at": None}
    receipt = ({"id": uid()},)
    monkeypatch.setattr(delivery, "pump", actions.append)
    monkeypatch.setattr(delivery, "_receipt", lambda s, m: receipt)
    assert delivery._settle_shown(s, m, None) is None
    assert actions == []
    m["shown_at"] = True
    assert delivery._settle_shown(s, m, None) == receipt
    assert delivery._settle_shown(s, m, receipt) == receipt
    assert actions == [m["message_id"], "commit"]
