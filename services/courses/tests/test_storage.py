import os

import psycopg
import pytest

from services.courses.contracts import Failure
from services.courses.http.auth import hashed, login, require, resolve
from services.courses.pilot import seed
from services.courses.storage import Store, connect, uid

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_PILOT") != "1", reason="requires disposable pilot"
)


def test_isolation():
    tokens = seed()
    seed()
    with connect() as db:

        def session(name):
            return resolve(db, login(db, tokens[name]))

        a, b, other = session("a-student"), session("b-student"), session("a-other")
        assert a.subject == b.subject and a.app != b.app
        with pytest.raises(Failure):
            require(session("a-author"), "learn")
        with pytest.raises(Failure):
            require(a, "transfer")
        ed, e = uid(), uid()
        db.execute(
            "INSERT INTO editions VALUES (%s,%s,%s,%s,'1','x','{}',DEFAULT)",
            (*a.scope, ed, ed),
        )
        db.execute(
            "INSERT INTO enrollments VALUES (%s,%s,%s,%s,%s,0,1,'{}')",
            (*a.owner, e, ed),
        )
        for actor in (b, other):
            with pytest.raises(Failure):
                Store(db, actor).load(e)
            with pytest.raises(psycopg.errors.ForeignKeyViolation), db.transaction():
                db.execute(
                    "INSERT INTO attempts VALUES(%s,%s,%s,%s,'1','x','open','{}')",
                    (*actor.owner, e),
                )
        db.execute(
            "INSERT INTO attempts VALUES(%s,%s,%s,%s,'1','x','open','{}')",
            (*a.owner, e),
        )
        with pytest.raises(psycopg.errors.UniqueViolation), db.transaction():
            db.execute(
                "INSERT INTO attempts VALUES(%s,%s,%s,%s,'2','x','open','{}')",
                (*a.owner, e),
            )
        for statement in [
            "DELETE FROM sessions WHERE session_hash=%s",
            "UPDATE sessions SET expires=now() WHERE session_hash=%s",
            "UPDATE accounts SET revoked=true WHERE login_hash=%s",
        ]:
            token = login(db, tokens["a-student"])
            db.execute(
                statement,
                (hashed(tokens["a-student"] if "accounts" in statement else token),),
            )
            with pytest.raises(Failure):
                resolve(db, token)
        db.rollback()
