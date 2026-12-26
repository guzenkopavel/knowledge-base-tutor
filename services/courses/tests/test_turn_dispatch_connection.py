"""Opt-in D3 checks against a newly created, Unix-only PostgreSQL 17."""
import os
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus

from services.courses.companion_client import CompanionError
from services.courses.contracts import Failure
from services.courses.interaction import dispatch
from services.courses.storage import uid

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_TURN_DISPATCH_TEST") != "1",
    reason="requires the isolated D3 PostgreSQL harness",
)


@pytest.fixture(scope="module")
def isolated():
    root = Path(os.environ["BENCH_RUN"]).resolve(strict=True)
    assert root.parent == Path("/tmp").resolve() and root.name.startswith("dd3.")
    dsn = os.environ["COURSES_DSN"]
    assert conninfo_to_dict(dsn) == {
        "host": str(root / "s"), "port": "20680",
        "dbname": "companion_courses", "user": "companion_courses",
    }
    with psycopg.connect(dsn) as db:
        user, name, addr, data, version = db.execute(
            "SELECT current_user,current_database(),inet_server_addr(),"
            "current_setting(%s),current_setting(%s)",
            ("data_directory", "server_version_num"),
        ).fetchone()
        assert (user, name, addr) == ("companion_courses", "companion_courses", None)
        assert Path(data).resolve() == root / "data" and 170000 <= int(version) < 180000
    original = socket.socket.connect

    def unix_only(sock, address):
        if sock.family != socket.AF_UNIX:
            raise RuntimeError("Network disabled in D3 checks")
        return original(sock, address)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", unix_only)
        from services.courses.pilot import seed, install
        from .client import fixture

        seed()
        install(fixture())
        with psycopg.connect(dsn) as db:
            db.execute(
                "INSERT INTO editions(app_id,tenant_id,edition_id,course,revision,digest,manifest) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s)",
                ("a", "demo", "bench-ed", "bench", "1", "bench", "{}"),
            )
            db.execute(
                "INSERT INTO enrollments(app_id,tenant_id,subject_id,eid,edition_id,doc) "
                "VALUES(%s,%s,%s,%s,%s,%s)",
                ("a", "demo", "student", "bench-en", "bench-ed", "{}"),
            )
            db.execute(
                "INSERT INTO lesson_sessions(app_id,tenant_id,subject_id,eid,lesson_id,"
                "role_ref,scope_rev,scene_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                ("a", "demo", "student", "bench-en", "lesson", "role", "rev", "bench-scene"),
            )
        yield dsn


def insert(dsn, scene=None):
    source = uid()
    scene = scene or uid()
    with psycopg.connect(dsn) as db:
        db.execute(
            """INSERT INTO memory_dispatch(app_id,tenant_id,subject_id,eid,source_id,
               purpose,agent_id,scene_id,lesson_id,actor_rev,ciphertext)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            ("a", "demo", "student", "bench-en", source, "role", "tutor", scene,
             "lesson", 1, dispatch.seal("a", source, {"source_id": source})),
        )
    return source, scene


def state(dsn, source):
    with psycopg.connect(dsn) as db:
        return db.execute(
            "SELECT state,lease,tries,remote_receipt FROM memory_dispatch WHERE source_id=%s",
            (source,),
        ).fetchone()


@pytest.mark.parametrize("reuse", [False, True])
def test_delivery_transactions_and_connections(isolated, monkeypatch, reuse):
    source, _ = insert(isolated)
    opened, writes, phases = [], [], []
    request = psycopg.connect(isolated)

    def connect():
        db = psycopg.connect(isolated)
        opened.append(db)
        return db

    claim, receipt = dispatch._claim, dispatch._receipt

    def checked_claim(db, src):
        result = claim(db, src)
        phases.append(("claim", db.info.transaction_status))
        return result

    def checked_receipt(db, *args):
        result = receipt(db, *args)
        phases.append(("receipt", db.info.transaction_status))
        return result

    class Memory:
        def __init__(self, *args):
            pass

        def write(self, **payload):
            assert request.info.transaction_status == TransactionStatus.IDLE
            assert all(db.closed for db in opened)
            writes.append(payload["source_id"])
            return {"source": {"id": source, "rev": 1}}

    monkeypatch.setattr(dispatch, "connect", connect)
    monkeypatch.setattr(dispatch, "_claim", checked_claim)
    monkeypatch.setattr(dispatch, "_receipt", checked_receipt)
    monkeypatch.setattr(dispatch, "Companion", Memory)
    try:
        assert (dispatch._pump_turn(source, request) if reuse else dispatch.pump(source))
        assert request.info.transaction_status == TransactionStatus.IDLE
        assert len(opened) == (0 if reuse else 2)
        assert writes == [source]
        assert phases == [("claim", TransactionStatus.INTRANS), ("receipt", TransactionStatus.INTRANS)]
        assert state(isolated, source) == ("committed", None, 1, {"id": source, "rev": 1})
    finally:
        request.close()


def test_order_and_revocation(isolated, monkeypatch):
    first, scene = insert(isolated)
    second, _ = insert(isolated, scene)
    calls = []

    class Memory:
        def __init__(self, *args):
            pass

        def write(self, **payload):
            calls.append(payload["source_id"])
            return {"source": {"id": payload["source_id"], "rev": 1}}

        def revoke(self, source):
            calls.append("revoked")

    monkeypatch.setattr(dispatch, "Companion", Memory)
    with psycopg.connect(isolated) as request:
        assert not dispatch._pump_turn(second, request)
        assert dispatch._pump_turn(first, request)
        assert dispatch._pump_turn(second, request)
        assert calls == [first, second]
        third, _ = insert(isolated)
        with psycopg.connect(isolated) as db:
            db.execute("UPDATE accounts SET revoked=true WHERE app_id=%s AND tenant_id=%s AND subject_id=%s", ("a", "demo", "student"))
        try:
            assert dispatch._pump_turn(third, request)
            assert state(isolated, third)[0] == "revoked"
            assert calls[-1] == "revoked"
        finally:
            with psycopg.connect(isolated) as db:
                db.execute("UPDATE accounts SET revoked=false WHERE app_id=%s AND tenant_id=%s AND subject_id=%s", ("a", "demo", "student"))


@pytest.mark.parametrize("failure,expected", [
    ("retryable", "sent_unknown"), ("denied", "revoking"),
    ("lease", "revoking"), ("receipt", "sent_unknown"),
])
def test_uncertain_and_lost_lease(isolated, monkeypatch, failure, expected):
    source, _ = insert(isolated)
    calls = []
    class Memory:
        def __init__(self, *args):
            pass

        def write(self, **payload):
            assert request.info.transaction_status == TransactionStatus.IDLE
            calls.append(source)
            if failure == "retryable":
                raise CompanionError(503)
            if failure == "denied":
                raise CompanionError(403)
            if failure == "lease":
                with psycopg.connect(isolated) as db:
                    db.execute("UPDATE memory_dispatch SET state=%s,lease=NULL WHERE source_id=%s", ("revoking", source))
            return {"source": {"id": source, "rev": 1}}

    monkeypatch.setattr(dispatch, "Companion", Memory)
    if failure == "receipt":
        def fail_receipt(*args):
            raise psycopg.OperationalError("synthetic receipt failure")
        monkeypatch.setattr(dispatch, "_receipt", fail_receipt)
    with psycopg.connect(isolated) as request:
        if failure == "receipt":
            with pytest.raises(psycopg.OperationalError):
                dispatch._pump_turn(source, request)
        else:
            assert dispatch._pump_turn(source, request)
        assert request.info.transaction_status == TransactionStatus.IDLE
        assert state(isolated, source)[0] == expected
        assert not dispatch._pump_turn(source, request) if failure != "lease" else True
    assert calls == [source]


def test_nonidle_and_autocommit_are_rejected(isolated):
    source, _ = insert(isolated)
    with psycopg.connect(isolated) as db:
        db.execute("SELECT 1")
        with pytest.raises(Failure):
            dispatch._pump_turn(source, db)
        db.rollback()
        db.autocommit = True
        with pytest.raises(Failure):
            dispatch._pump_turn(source, db)
    assert state(isolated, source)[0] == "queued"


def test_claim_rollback_does_not_send(isolated, monkeypatch):
    source, _ = insert(isolated)
    claim = dispatch._claim
    calls = []

    def failing_claim(db, src):
        assert claim(db, src)
        raise psycopg.OperationalError("synthetic claim failure")

    monkeypatch.setattr(dispatch, "_claim", failing_claim)
    monkeypatch.setattr(dispatch, "Companion", lambda *args: calls.append(args))
    with psycopg.connect(isolated) as request:
        with pytest.raises(psycopg.OperationalError):
            dispatch._pump_turn(source, request)
        assert request.info.transaction_status == TransactionStatus.IDLE
    assert not calls and state(isolated, source)[:3] == ("queued", None, 0)


def test_concurrent_claim_is_single(isolated, monkeypatch):
    source, _ = insert(isolated)
    barrier = threading.Barrier(2)
    calls = []

    class Memory:
        def __init__(self, *args):
            pass

        def write(self, **payload):
            calls.append(payload["source_id"])
            return {"source": {"id": source, "rev": 1}}

    def run():
        with psycopg.connect(isolated) as request:
            barrier.wait(timeout=5)
            return dispatch._pump_turn(source, request)

    monkeypatch.setattr(dispatch, "Companion", Memory)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(run) for _ in range(2)]
        assert sorted(f.result() for f in futures) == [False, True]
    assert calls == [source] and state(isolated, source)[0] == "committed"


@pytest.mark.parametrize("reuse", [False, True])
def test_real_message_routes_to_selected_dispatch(isolated, monkeypatch, reuse):
    from services.courses.interaction import messages
    from .test_feedback_delivery import grade

    monkeypatch.setenv("COURSES_ORIGIN", "http://localhost")
    monkeypatch.setenv("COURSES_TURN_DISPATCH_REUSE", "1" if reuse else "0")
    monkeypatch.delenv("COURSES_DISPATCH_ASYNC", raising=False)
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    c, path, _, _ = grade(False)
    monkeypatch.delenv("COURSES_LIVE_DIALOGUE", raising=False)
    lesson = path + "/lesson"
    settings = c.get(lesson)
    version = c.get(path)["version"]
    settings = c.post(lesson + "/settings", {
        "scope": "personal", "scopeRev": settings["scopeRev"], "memory": True,
    }, version)
    calls = []

    class Memory:
        @staticmethod
        def enabled(app):
            return True

        def __init__(self, *args):
            pass

        def write(self, **payload):
            calls.append("write")
            return {"source": {"id": payload["source_id"], "rev": 1}}

        def context(self, text):
            raise CompanionError(503)

    turn, old = messages._pump_turn, messages.pump

    def selected_turn(source, db):
        assert db.info.transaction_status == TransactionStatus.IDLE
        calls.append("turn")
        return turn(source, db)

    def selected_old(source):
        calls.append("old")
        return old(source)

    monkeypatch.setattr(dispatch, "Companion", Memory)
    monkeypatch.setattr(messages, "contact", lambda *args: Memory())
    monkeypatch.setattr(messages, "_style", lambda *args: None)
    monkeypatch.setattr(messages, "generate", lambda *args, **kwargs: ("Synthetic reply", None))
    monkeypatch.setattr(messages, "_pump_turn", selected_turn)
    monkeypatch.setattr(messages, "pump", selected_old)
    reply = c.post(lesson + "/messages", {
        "scopeRev": settings["scopeRev"], "text": "Synthetic input", "modality": "text",
    }, version)
    assert reply["text"] == "Synthetic reply"
    assert calls == (["turn", "write"] if reuse else ["old", "write"])
