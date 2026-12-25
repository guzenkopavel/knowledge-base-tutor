"""Transfers exercise both independent executors on an isolated PostgreSQL lab."""

import os

import pytest

from scripts.learning_lab.bootstrap import bootstrap
from services.courses.contracts import Failure
from services.courses.learning import assessment, executor, session, transfer, work
from services.courses.storage import connect, uid

from .test_learning_session import action, answer, start


@pytest.fixture(scope="module")
def lab():
    if os.getenv("LEARNING_LAB_TEST") != "1":
        pytest.skip("Requires Docker lab")
    env = os.environ.copy()
    try:
        bootstrap("transfer-v2-tests")
        yield
    finally:
        os.environ.clear()
        os.environ.update(env)


def setup(program="physics-intro"):
    p, actor, eid = start(program)
    p.inspect = lambda placements: {k: p.active for k in placements}
    with pytest.raises(Failure):
        transfer.prepare(actor, eid, 1, "portable", uid(), access=p.gateway)
    with connect() as db:
        db.execute(
            """UPDATE accounts SET grants='{learn,transfer}'
            WHERE app_id=%s AND tenant_id=%s AND subject_id=%s""",
            actor.owner,
        )
    return p, actor, eid


def current(actor, eid):
    with connect() as db:
        return work.owner(db, actor, eid)


def test_immediate_return(lab):
    p, actor, eid = setup("mobile-appsec")
    initial = current(actor, eid)
    target = transfer.prepare(
        actor, eid, initial["version"], "portable", uid(), access=p.gateway
    )
    assert target["state"] == "prepared"
    transfer.finish(actor, eid, target["id"], access=p.gateway)
    revert = transfer.prepare(
        actor,
        eid,
        initial["version"] + 1,
        "native",
        uid(),
        rollback_of=target["id"],
        access=p.gateway,
    )
    assert revert["report"]["delta"] is False
    transfer.finish(actor, eid, revert["id"], access=p.gateway)
    e = current(actor, eid)
    assert (
        e["generation"] == 3
        and e["executor"] == "native"
        and e["state"] == initial["state"]
    )


class Lossy(transfer.Adapter):
    def restore(self, source, manifest):
        source.attempts[-1].criteria.pop()
        return source


def test_reconcile_and_switch(lab, monkeypatch):
    p, actor, eid = setup()
    with connect() as db:
        _, _, a, _ = session.context(db, actor, eid)
        work.assist(db, a, ["stop"], "hint")
    answer(actor, eid, {"stop": "1–2 с", "distance": "3 м"})
    with connect() as db:
        lease = assessment.claim(db)
    with pytest.raises(Failure, match="paused"):
        executor.run(
            lease, access=p.gateway, after_execute=lambda: setattr(p, "active", False)
        )
    before = current(actor, eid)
    with pytest.raises(Failure, match="paused"):
        transfer.prepare(
            actor, eid, before["version"], "portable", uid(), access=p.gateway
        )
    with connect() as db:
        db.execute(
            "UPDATE outbox_v2 SET expires=now() WHERE operation=%s",
            (lease.command.operationId,),
        )
    p.active = True
    assert executor.tick(access=p.gateway)
    v = current(actor, eid)["version"]

    def move(key, **kw):
        return transfer.prepare(actor, eid, v, "portable", key, access=p.gateway, **kw)

    failure = move(uid(), adapter=Lossy())
    assert failure["state"] == "rejected" and failure["report"]["mismatch"] == [
        "attempts"
    ]
    retry = move(uid())
    with pytest.raises(Failure):
        action(actor, eid, "next")
    assert (
        transfer.finish(actor, eid, retry["id"], cancel=True, access=p.gateway)["state"]
        == "cancelled"
    )
    assert current(actor, eid)["generation"] == 1
    key = uid()
    target = move(key)
    assert move(key)["id"] == target["id"]
    p.active = False
    with pytest.raises(Failure, match="paused"):
        transfer.finish(actor, eid, target["id"], access=p.gateway)
    p.active = True
    with connect() as db:
        original = transfer.snapshot(db, actor, eid)
        assert original.decisions and original.deliveries
        assert {
            c.criterionId: c.assistance for c in original.attempts[-1].criteria
        } == {"stop": ["hint"], "distance": []}
    for _ in range(2):
        result = transfer.finish(actor, eid, target["id"], access=p.gateway)
        assert result["state"] == "switched"
    assert move(key)["state"] == "switched"
    with connect() as db:
        transferred = transfer.snapshot(db, actor, eid)
        exclude = {"generation", "lastSeq", "stateVersion"}
        assert transferred.model_dump(exclude=exclude) == original.model_dump(
            exclude=exclude
        )
    with pytest.raises(Failure):
        executor.run(lease, access=p.gateway)
    monkeypatch.setattr(executor, "native", lambda *_: pytest.fail("previous engine"))
    action(actor, eid, "next")
    action(actor, eid, "start")
    answer(actor, eid, {"stop": "1–2 с", "distance": "3 м"})
    assert executor.tick(access=p.gateway)
    with connect() as db:
        delta = transfer.snapshot(db, actor, eid)
        assert len(delta.decisions) > len(original.decisions)
        assert db.execute(
            "SELECT count(*) FROM learning_executor_results WHERE binding=%s",
            (work.owner(db, actor, eid)["executor_binding"],),
        ).fetchone() == (1,)
    rollback = transfer.prepare(
        actor,
        eid,
        delta.stateVersion,
        "native",
        uid(),
        rollback_of=target["id"],
        adapter=Lossy(),
        access=p.gateway,
    )
    assert rollback["state"] == "paused" and current(actor, eid)["frozen"]
    with pytest.raises(Failure, match="paused"):
        transfer.finish(actor, eid, rollback["id"], cancel=True, access=p.gateway)
    assert (
        transfer.finish(actor, eid, rollback["id"], access=p.gateway)["state"]
        == "switched"
    )
    with connect() as db:
        restored = transfer.snapshot(db, actor, eid)
        assert restored.generation == 3
        assert restored.model_dump(exclude=exclude) == delta.model_dump(exclude=exclude)
