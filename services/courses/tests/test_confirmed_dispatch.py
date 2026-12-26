"""Isolated PostgreSQL checks for confirmed predecessor dispatch."""
import os
import threading
import time

from fastapi.testclient import TestClient
from services.courses.http import create_app
from services.courses.http.assessment_dispatch import AssessmentDispatch

import pytest

from services.courses.tests.test_course_message_races import prepare
from services.courses.tests.test_feedback_delivery import patch_turn_pump
from services.courses.interaction import dispatch, messages
from services.courses.http.auth import resolve
from services.courses.interaction import session
from services.courses.storage import Store, connect, digest, uid


class Memory:
    version = 0
    writes = []
    contexts = []
    entered = None
    release = None
    invalidate = 0
    revoked = []

    def __init__(self, *args):
        pass

    @staticmethod
    def enabled(app):
        return True

    def write(self, source_id, role, **kwargs):
        if self.entered and role == "agent":
            self.entered.set()
            assert self.release.wait(4)
        type(self).writes.append((source_id, role))
        type(self).version += 1
        return {"source": {"id": source_id, "rev": 1}}

    def revoke(self, source):
        type(self).revoked.append(source)

    def context(self, query):
        cls = type(self)
        packet = {"packet_id": "p" + str(cls.version), "coverage": {"semantic": "ready"}}
        cls.contexts.append(cls.version)
        if cls.invalidate:
            cls.invalidate -= 1
            cls.version += 1
        return packet

    def valid(self, packet):
        return packet == "p" + str(type(self).version)

    def check_reference(self):
        return {"id": "synthetic"}


pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_FEEDBACK_TEST") != "1", reason="requires isolated Courses PostgreSQL"
)


@pytest.fixture
def setup(monkeypatch, request):
    Memory.version, Memory.writes, Memory.contexts = 0, [], []
    Memory.entered = Memory.release = None
    Memory.invalidate = 0
    Memory.revoked = []
    monkeypatch.setattr(dispatch, "Companion", Memory)
    monkeypatch.setattr(messages, "contact", lambda *a: Memory())
    monkeypatch.setattr(messages, "_style", lambda *a: None)
    generated = []
    monkeypatch.setattr(messages, "generate",
                        lambda *a, **kw: (generated.append(a[3]) or "Synthetic reply", None))
    c, path, token, version, body = prepare(monkeypatch, True)
    monkeypatch.setenv("COURSES_CONFIRMED_PREDECESSOR_DISPATCH",
                       "1" if getattr(request, "param", True) else "0")
    monkeypatch.delenv("COURSES_ASSESSMENT_EARLY_DISPATCH", raising=False)
    previous = c.c
    with TestClient(create_app(), base_url=os.environ["COURSES_ORIGIN"]) as live:
        live.headers.update(previous.headers)
        live.cookies.update(previous.cookies)
        c.c = live
        yield c, path, version, body, generated
    c.c = previous


def enqueue_fragment(c, path):
    eid = path.rsplit("/", 1)[-1]
    source = digest(["synthetic-fragment", uid()])
    with connect() as db:
        actor = resolve(db, c.c.cookies["courses_session"])
        store = Store(db, actor)
        enrollment = store.load(eid, lock=True)
        current = session(store, enrollment)
        assert dispatch.enqueue(store, enrollment, current, source, "agent",
                                "Confirmed prefix", modality="voice", confirmed="played",
                                complete=False) == "pending"
    return source


@pytest.mark.parametrize("setup", [False], indirect=True)
@pytest.mark.parametrize("leased", [False, True])
def test_fragment_blocks_next_user_until_ordered_delivery(setup, leased):
    c, path, version, body, generated = setup
    source = enqueue_fragment(c, path)
    key = uid()
    worker = None
    try:
        if leased:
            Memory.entered, Memory.release = threading.Event(), threading.Event()
            worker = threading.Thread(target=dispatch.pump, args=(source,))
            worker.start()
            assert Memory.entered.wait(2)
        c.post(path + "/lesson/messages", body, version, key, status=503)
        assert not Memory.contexts and not generated
    finally:
        if worker:
            Memory.release.set()
            worker.join(4)
            assert not worker.is_alive()
    if not leased:
        assert dispatch.pump(source)
    reply = c.post(path + "/lesson/messages", body, version, key)
    assert reply["memoryState"] == "ready"
    assert [role for _, role in Memory.writes] == ["agent", "user"]
    assert Memory.writes[0][0] == source
    assert len(Memory.contexts) == len(generated) == 1
    assert generated[0]["packet_id"] == "p2"


@pytest.mark.parametrize("invalidations", [1, 2])
def test_revision_during_context_retries_then_falls_back(setup, invalidations):
    c, path, version, body, generated = setup
    Memory.invalidate = invalidations
    reply = c.post(path + "/lesson/messages", body, version, uid())
    assert len(Memory.contexts) == 2
    assert [role for _, role in Memory.writes] == ["user"]
    assert len(generated) == 1
    if invalidations == 1:
        assert reply["memoryState"] == "ready"
        assert generated[0]["packet_id"] == "p2"
    else:
        assert reply["memoryState"] == "unavailable"
        assert generated[0] == {}



@pytest.fixture
def proposed_pool(setup):
    return setup[0].c.app.state.assessment_dispatch


def test_delivers_confirmed_prefix_then_user(setup, proposed_pool):
    c, path, version, body, generated = setup
    source = enqueue_fragment(c, path)
    reply = c.post(path + "/lesson/messages", body, version, uid())
    assert reply["memoryState"] == "ready"
    assert [role for _, role in Memory.writes] == ["agent", "user"]
    assert Memory.writes[0][0] == source
    assert len(generated) == len(Memory.contexts) == 1


def test_timeout_never_duplicates(setup, proposed_pool):
    c, path, version, body, generated = setup
    source = enqueue_fragment(c, path)
    Memory.entered, Memory.release = threading.Event(), threading.Event()
    key = uid()
    try:
        c.post(path + "/lesson/messages", body, version, key, status=503)
        assert Memory.entered.is_set()
        assert not generated and not Memory.contexts
    finally:
        Memory.release.set()
    import time
    deadline = time.monotonic() + 3
    while not Memory.writes and time.monotonic() < deadline:
        time.sleep(.01)
    assert Memory.writes == [(source, "agent")]
    reply = c.post(path + "/lesson/messages", body, version, key)
    assert reply["memoryState"] == "ready"
    assert [role for _, role in Memory.writes] == ["agent", "user"]


def drain(pool):
    assert pool.slots.acquire(timeout=3)
    assert pool.slots.acquire(timeout=3)
    pool.slots.release()
    pool.slots.release()


def test_rejects_wrong_role(setup, proposed_pool):
    c, path, _, _, _ = setup
    source = enqueue_fragment(c, path)
    eid = path.rsplit("/", 1)[-1]
    proposed_pool.offer_confirmed(("a", "demo", _subject(source), eid, source), "user", time.monotonic() + 3)
    drain(proposed_pool)
    assert not Memory.writes and not Memory.revoked


def test_rechecks_revoked_owner(setup, proposed_pool):
    c, path, _, _, _ = setup
    source = enqueue_fragment(c, path)
    eid = path.rsplit("/", 1)[-1]
    subject = _subject(source)
    with connect() as db:
        db.execute("UPDATE accounts SET revoked=true WHERE subject_id=%s", (subject,))
    proposed_pool.offer_confirmed(("a", "demo", subject, eid, source), "agent", time.monotonic() + 3)
    drain(proposed_pool)
    assert not Memory.writes
    assert Memory.revoked == [source]


def _subject(source):
    with connect() as db:
        return db.execute("SELECT subject_id FROM memory_dispatch WHERE source_id=%s",
                          (source,)).fetchone()[0]


def test_disappearing_predecessor(setup, proposed_pool, monkeypatch):
    c, path, version, body, generated = setup
    source = enqueue_fragment(c, path)

    def raced_pump(current):
        assert dispatch.pump(source)
        return False

    patch_turn_pump(monkeypatch, messages, raced_pump)
    reply = c.post(path + "/lesson/messages", body, version, uid())
    assert reply["memoryState"] == "ready"
    assert [role for _, role in Memory.writes] == ["agent", "user"]
    assert len(generated) == 1


def test_rejects_two_predecessors(setup, proposed_pool):
    c, path, version, body, generated = setup
    enqueue_fragment(c, path)
    enqueue_fragment(c, path)
    c.post(path + "/lesson/messages", body, version, uid(), status=503)
    assert not Memory.writes and not generated


def test_rejects_foreign_predecessor(setup, proposed_pool):
    c, path, version, body, generated = setup
    source = enqueue_fragment(c, path)
    with connect() as db:
        db.execute("UPDATE memory_dispatch SET lesson_id='foreign' WHERE source_id=%s", (source,))
    c.post(path + "/lesson/messages", body, version, uid(), status=503)
    assert not Memory.writes and not generated


def test_saturated_and_closed_pool_fail_fast(setup, proposed_pool):
    c, path, version, body, generated = setup
    enqueue_fragment(c, path)
    assert proposed_pool.slots.acquire(False)
    assert proposed_pool.slots.acquire(False)
    try:
        c.post(path + "/lesson/messages", body, version, uid(), status=503)
    finally:
        proposed_pool.slots.release()
        proposed_pool.slots.release()
    proposed_pool.close()
    c.post(path + "/lesson/messages", body, version, uid(), status=503)
    assert not Memory.writes and not generated


def test_flag_off_preserves_guard(setup, proposed_pool):
    assert not proposed_pool.offer(("a", "demo", "u", "e", "tutor", "assessment-x", "s"))
    proposed_pool.confirmed_enabled = False
    assert not proposed_pool.offer_confirmed(("a", "demo", "u", "e", "s"), "agent", time.monotonic() + 3)



@pytest.mark.parametrize("assessment,confirmed", [(False, False), (True, False),
                                                   (False, True), (True, True)])
def test_lifespan_feature_matrix(monkeypatch, assessment, confirmed):
    monkeypatch.setenv("COURSES_ASSESSMENT_EARLY_DISPATCH", "1" if assessment else "0")
    monkeypatch.setenv("COURSES_CONFIRMED_PREDECESSOR_DISPATCH", "1" if confirmed else "0")
    app = create_app()
    with TestClient(app, base_url=os.environ["COURSES_ORIGIN"]):
        pool = app.state.assessment_dispatch
        if assessment or confirmed:
            assert isinstance(pool, AssessmentDispatch)
            assert (pool.assessment_enabled, pool.confirmed_enabled) == (assessment, confirmed)
        else:
            assert pool is None
    assert app.state.assessment_dispatch is None
