import json
import os

import pytest

from services.courses.contracts import CONTRACTS, Failure
from services.courses.engine.reference import make_engine
from services.courses.http.auth import login, resolve
from services.courses.pilot import seed
from services.courses.storage import J, Store, connect, uid
from services.courses.storage.commands import accept
from services.courses.worker import claim, dispatch, finish

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_QUEUE_TEST") != "1", reason="requires idle dedicated queue"
)


def test_lost_ack(tmp_path):
    m = json.loads((CONTRACTS / "manifest.a1.json").read_text())
    token = seed()["a-pilot"]
    ed, eid, key = uid(), uid(), uid()
    with connect() as db:
        actor = resolve(db, login(db, token))
        db.execute(
            "INSERT INTO editions VALUES (%s,%s,%s,%s,'1','x',%s,DEFAULT)",
            (*actor.scope, ed, ed, J(m)),
        )
        db.execute(
            "INSERT INTO materials VALUES(%s,%s,%s,'test',false,1,'v1')",
            (*actor.scope, ed),
        )
        db.execute(
            "INSERT INTO enrollments VALUES (%s,%s,%s,%s,%s,0,1,%s)",
            (
                *actor.owner,
                eid,
                ed,
                J(
                    {
                        "enrollmentId": eid,
                        "generation": 1,
                        "version": 0,
                        "editionId": ed,
                    }
                ),
            ),
        )
        db.execute(
            "INSERT INTO bindings VALUES(%s,%s,%s,%s,1,'reference',true,NULL)",
            (*actor.owner, eid),
        )

        def handler(s, e, op, b):
            s.enqueue(op, e, "bindEnrollment", {"manifest": m})
            s.save(e, "accepted", op)
            return {"operationId": op, "state": "accepted"}

        def submit(k=key, body=None):
            body = body or {}
            return accept(Store(db, actor), k, "bind", 0, body, "learn", handler, eid)

        receipt = submit()
        assert submit() == receipt
        with pytest.raises(Failure, match="key_reused"):
            submit(body={"a": 1})
        with pytest.raises(Failure, match="stale_version"):
            submit(uid())
    old = claim()
    assert old.eid == eid and claim() is None
    registry = lambda _: make_engine(tmp_path)
    result = dispatch(old, registry)
    assert result.state == "confirmed"
    with connect() as db:
        db.execute("UPDATE outbox SET available=now() WHERE op=%s", (old.op,))
    new = claim()
    assert new.tries == 2 and dispatch(new, registry) == result

    def apply(s, e, l, r, data):
        assert l == new
        return {"operationId": l.op, "state": "confirmed"}

    finish(old, result, apply)
    finish(new, result, apply)
    finish(new, result, apply)
    with connect() as db:
        assert submit()["state"] == "confirmed"
        assert db.execute(
            "SELECT count(*) FROM inbox WHERE op=%s", (old.op,)
        ).fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM events WHERE op=%s", (old.op,)
        ).fetchone() == (2,)
