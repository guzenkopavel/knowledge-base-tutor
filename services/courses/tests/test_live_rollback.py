"""Opt-in rollback checks on a disposable socket-only PostgreSQL 17 cluster.

Set ROLLBACK_STUDY_ISOLATED=1 and ROLLBACK_STUDY_ROOT to an owner-only
directory containing marker and s/. Both disposable databases must contain
rollback_study_guard with the same per-run token. See the SDD conformance log.
All model, semantic search, and playback outputs are synthetic.
"""
import hashlib
import os
import socket
import stat
from contextlib import contextmanager
from pathlib import Path

import pytest

if os.getenv("ROLLBACK_STUDY_ISOLATED") != "1":
    pytest.skip("requires private rollback-study runner", allow_module_level=True)

import psycopg
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict

from services.common.migrate import migrate
from services.common.register import register
from services.common.python_app import create_app as memory_app
from services.memory.register_contact import register_contact
from services.courses.http import create_app as courses_app
from services.courses import pilot
from services.courses.tests.client import fixture
from services.courses.tests.test_course_message_races import prepare
from services.courses.http.auth import hashed, resolve
from services.courses.storage import Store, connect, digest, uid
from services.courses.interaction import dispatch, messages, delivery, session
from services.courses.companion_client import Companion, CompanionError
from services.memory.hindsight import Hindsight

ROOT = Path(os.environ["ROLLBACK_STUDY_ROOT"]) if "ROLLBACK_STUDY_ROOT" in os.environ else Path("/nonexistent-rollback-study")
TOKEN = "synthetic-rollback-study-only"
FLAGS = ("MEMORY_COURSE_PARALLEL_READ", "COURSES_LIVE_PREPARE",
         "VITE_COURSES_LIVE_PREPARE", "MEMORY_ENGINE_WAKEUP", "MEMORY_COURSE_COLD_BANK_WAIT",
         "COURSES_ASSESSMENT_EARLY_DISPATCH", "COURSES_CONFIRMED_PREDECESSOR_DISPATCH")
MODES = {"A": (0, 0, 0, 0, 0, 0, 0), "B": (1, 0, 0, 0, 0, 0, 0),
         "C": (0, 1, 1, 0, 0, 0, 0), "D": (1, 1, 1, 1, 1, 1, 1)}


def memory_db():
    return psycopg.connect(os.environ["DATABASE_URL"])


@pytest.fixture
def isolated(monkeypatch):
    assert ROOT.is_absolute() and ROOT.resolve(strict=True) == ROOT
    assert ROOT.stat().st_uid == os.getuid() and ROOT.stat().st_mode & 0o077 == 0
    sock_dir = ROOT / "s"
    assert sock_dir.resolve(strict=True) == sock_dir
    assert sock_dir.stat().st_uid == os.getuid() and sock_dir.stat().st_mode & 0o077 == 0
    sock = (sock_dir / ".s.PGSQL.20609").lstat()
    assert stat.S_ISSOCK(sock.st_mode) and sock.st_uid == os.getuid()
    marker_path = ROOT / "marker"
    assert marker_path.resolve(strict=True) == marker_path and marker_path.is_file()
    assert marker_path.stat().st_uid == os.getuid() and marker_path.stat().st_mode & 0o077 == 0
    marker = marker_path.read_text().strip()
    for key, name in (("COURSES_DSN", "companion_courses"),
                      ("DATABASE_URL", "companion_memory")):
        args = conninfo_to_dict(os.environ[key])
        assert args == {"host": str(ROOT / "s"), "port": "20609",
                        "dbname": name, "user": name}
        with psycopg.connect(os.environ[key]) as db:
            assert db.execute("SELECT current_database(),current_user,inet_server_addr()").fetchone() == (name, name, None)
            assert db.execute("SELECT token FROM rollback_study_guard").fetchone() == (marker,)
    def deny_network(*args, **kwargs):
        raise AssertionError("network disabled in rollback study")
    monkeypatch.setattr(socket.socket, "connect", deny_network)
    for name in FLAGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HINDSIGHT_API_URL", "synthetic://no-network")
    monkeypatch.setattr(Hindsight, "recall_document_ids", lambda self, bank, query: [])
    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    monkeypatch.setenv("MEMORY_READ_POOL_SIZE", "8")
    monkeypatch.setenv("MEMORY_COURSE_POOL_SIZE", "4")
    with memory_db() as db:
        migrate(db, "memory")
        register(db, {"app_id": "a", "config_revision": 1,
            "config": {"memory_mode": "standard", "agent_actions": True,
                       "semantic_search": True, "profile_integration": False},
            "tenants": ["demo"], "credential": {
                "sha256": hashlib.sha256(TOKEN.encode()).hexdigest(),
                "principal": "backend", "tenants": ["demo"],
                "permissions": ["session.open", "session.read", "event.write",
                    "memory.context", "context.read", "memory.search",
                    "memory.write_explicit", "owner.manage", "product.policy"]}})
    pilot.seed()
    pilot.install(fixture())
    return monkeypatch


class Bridge(Companion):
    client = None

    @staticmethod
    def enabled(app):
        return True

    def __init__(self, app, tenant, subject, agent_id="tutor", scene=None, session="default"):
        from services.courses.companion_client import _id
        self.cfg = {"tenant": tenant}
        self.scope = {"user": subject, "persona": agent_id, "channel": "web", "audience": "private"}
        if scene is not None:
            self.scope["scene"] = scene
        self.key = _id(app, tenant, subject, agent_id, scene, session)
        self.opened = None

    def _post(self, name, path, body, key=None, timeout=15):
        if name == "operator" and path == "/bind":
            return {}
        assert name == "memory" and path.startswith("/v1/")
        headers = {"Authorization": "Bearer " + TOKEN}
        if key:
            headers["Idempotency-Key"] = key
        response = self.client.post(path, json=body, headers=headers)
        if response.status_code != 200:
            raise CompanionError(response.status_code)
        return response.json()


@contextmanager
def mode(monkeypatch, name, course):
    for flag, value in zip(FLAGS, MODES[name]):
        monkeypatch.setenv(flag, str(value))
    previous = course.c
    with TestClient(memory_app()) as memory:
        Bridge.client = memory
        try:
            with TestClient(courses_app(), base_url=os.environ["COURSES_ORIGIN"]) as live:
                live.headers.update(previous.headers)
                live.cookies.update(previous.cookies)
                course.c = live
                yield
        finally:
            course.c = previous
            Bridge.client = None


def subject_for(token):
    with connect() as db:
        return db.execute("SELECT subject_id FROM accounts WHERE login_hash=%s",
                          (hashed(token),)).fetchone()[0]


def enroll_memory(subject):
    with memory_db() as db:
        register_contact(db, {"app_id": "a", "tenant": "demo", "principal": "backend",
            "user": subject, "persona": "tutor", "relation": "study-" + subject,
            "channel": "web", "audience": "private",
            "speakers": [{"role": "user", "id": subject}, {"role": "agent", "id": "tutor"}]})


def confirm(course, path, mid, played=None):
    with connect() as db:
        actor = resolve(db, course.c.cookies["courses_session"])
        store = Store(db, actor)
        e = store.load(path.rsplit("/", 1)[-1], lock=True)
        l = session(store, e)
        m = delivery.load_message(store, e, l, mid, hashed(course.c.cookies["courses_session"]), False)
        delivery.confirm(store, e, l, m, played)


def snapshot(subject):
    with connect() as db:
        spool = db.execute("""SELECT source_id,state FROM memory_dispatch
            WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s ORDER BY source_id""", (subject,)).fetchall()
        grading = db.execute("""SELECT count(*) FROM operations
            WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s""", (subject,)).fetchone()[0]
        messages_count = db.execute("""SELECT count(*) FROM lesson_messages
            WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s""", (subject,)).fetchone()[0]
        generations = db.execute("""SELECT generation FROM enrollments
            WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s ORDER BY eid""", (subject,)).fetchall()
    with memory_db() as db:
        version = db.execute("""SELECT version FROM memory_subject_versions
            WHERE app_id='a' AND tenant_id='demo' AND user_id=%s""", (subject,)).fetchone()
        events = db.execute("""SELECT count(*) FROM memory_event_sources
            WHERE app_id='a' AND tenant_id='demo' AND user_id=%s AND revoked_at IS NULL""", (subject,)).fetchone()[0]
    return spool, grading, messages_count, version, events, generations


@pytest.mark.parametrize("initial", ["A", "B", "C", "D"])
def test_flag_rollback_keeps_order_and_idempotence(isolated, initial):
    mp = isolated
    mp.setattr(dispatch, "Companion", Bridge)
    mp.setattr(messages, "_style", lambda *args: None)
    generated = []
    def generate(*args, **kwargs):
        if kwargs.get("authorize") and args[3]:
            kwargs["authorize"]()
        generated.append(args[3])
        return ("After the task I will give two examples." if len(generated) == 1 else "Understood.", None)
    mp.setattr(messages, "generate", generate)
    c, path, token, version, body = prepare(mp, True)
    body = dict(body, text="I play the viola.")
    subject = subject_for(token)
    enroll_memory(subject)
    key = uid()
    with mode(mp, initial, c):
        first = c.post(path + "/lesson/messages", body, version, key)
        assert first["memoryState"] == "ready"
        assert c.post(path + "/lesson/messages", body, version, key) == first
        assert len(generated) == 1
        mid = first["messageId"]
        # The partial cursor is synthetic. No audio is synthesized or played.
        confirm(c, path, mid, 5)
        partial = digest([mid, 5])
        assert dispatch.pump(partial)
        confirm(c, path, mid)
        before = snapshot(subject)
        assert any(state == "queued" for _, state in before[0])
    with mode(mp, "A", c):
        assert snapshot(subject) == before
        confirm(c, path, mid)
        assert snapshot(subject) == before
        # Simulate a lost acknowledgement after Memory has accepted the event.
        original_write = Bridge.write
        lost = []
        def lose_ack(self, *args, **kwargs):
            receipt = original_write(self, *args, **kwargs)
            if not lost:
                lost.append(True)
                raise CompanionError(503)
            return receipt
        mp.setattr(Bridge, "write", lose_ack)
        assert dispatch.pump(mid)
        uncertain = snapshot(subject)
        assert (mid, "sent_unknown") in uncertain[0]
        with connect() as db:
            db.execute("UPDATE memory_dispatch SET next_try=now() WHERE source_id=%s", (mid,))
        assert dispatch.pump(mid)
        after = snapshot(subject)
        assert after[3:] == uncertain[3:]
        assert after[1:3] == before[1:3] and after[5] == before[5]
        assert after[3][0] > before[3][0] and after[4] > before[4]
        assert c.post(path + "/lesson/messages", body, version, key, status=412)["code"] == "stale_version"
        assert len(generated) == 1
    with mode(mp, "D", c):
        stable = snapshot(subject)
        assert c.post(path + "/lesson/messages", body, version, key, status=412)["code"] == "stale_version"
        assert snapshot(subject) == stable and len(generated) == 1
        second = c.post(path + "/lesson/messages", dict(body, text="I also play guitar."), version, uid())
        assert second["memoryState"] == "ready"
        assert len(generated) == 2
        assert generated[1].get("packet_id")
        packet = generated[1]
        assert any(x.get("role") == "agent" for x in packet.get("history", []))
        assert {x["value"] for x in packet["facts"] if x["field"] == "music.instrument"} == {"viola", "guitar"}
        assert len(packet["commitments"]) == 1
        assert (packet["commitments"][0]["promised"], packet["commitments"][0]["fulfilled"]) == (2, 0)
        assert snapshot(subject)[1] == before[1]


@pytest.mark.parametrize("mode_name", ["A", "B", "C", "D"])
def test_legacy_and_expiry_fail_closed(isolated, mode_name):
    mp = isolated
    mp.setattr(dispatch, "Companion", Bridge)
    c, path, token, _, _ = prepare(mp, True)
    subject = subject_for(token)
    enroll_memory(subject)
    with mode(mp, mode_name, c):
        client = Bridge("a", "demo", subject, "tutor")
        packet = client.context("Synthetic lesson")
        pid = packet["packet_id"]
        assert client.valid(pid)
        with memory_db() as db:
            row = db.execute("""SELECT extract(epoch FROM expires_at-as_of),course_evidence
                FROM memory_context_packets WHERE packet_id=%s""", (pid,)).fetchone()
            assert 89.9 <= row[0] <= 90.1 and row[1]
            from services.common.identity import PostgresCredentialRegistry
            from services.memory.packets import grant_fingerprint
            identity = PostgresCredentialRegistry(memory_db).authenticate("Bearer " + TOKEN)
            scope = ("a", "demo", subject, "tutor")
            legacy_fp = grant_fingerprint(db, identity, scope)
            db.execute("""UPDATE memory_context_packets SET grant_fingerprint=%s
                WHERE packet_id=%s""", (legacy_fp, pid))
        assert not client.valid(pid)
        fresh = client.context("Synthetic lesson")["packet_id"]
        assert client.valid(fresh)
        with memory_db() as db:
            db.execute("""UPDATE memory_context_packets SET as_of=clock_timestamp()-interval '92 seconds', expires_at=clock_timestamp()-interval '2 seconds'
                WHERE packet_id=%s""", (fresh,))
        assert not client.valid(fresh)


@pytest.mark.parametrize("mode_name", ["A", "B", "C", "D"])
def test_prepare_gate_keeps_existing_grants(isolated, mode_name):
    mp = isolated
    mp.setenv("COURSES_VOICE_SECRET", "synthetic-local-signing-key")
    c, path, _, version, _ = prepare(mp, False)
    with mode(mp, mode_name, c):
        lesson = c.get(path + "/lesson")
        body = {k: lesson[k] for k in ("generation", "modeRev", "scopeRev", "lessonId")}
        body["protocol"] = "course.v2"
        endpoint = path + "/lesson/live-call-preparations"
        if mode_name in ("A", "B"):
            c.post(endpoint, body, version, status=404)
        else:
            key = uid()
            grant = c.post(endpoint, body, version, key)
            assert c.post(endpoint, body, version, key) == grant
            assert c.post(endpoint, body, version, status=409)["code"] == "call_busy"


def test_scope_and_speaker_generation_across_rollback(isolated):
    mp = isolated
    c, path, token, _, _ = prepare(mp, True)
    subject = subject_for(token)
    enroll_memory(subject)
    other = "other-" + uid()
    enroll_memory(other)
    with mode(mp, "D", c):
        client = Bridge("a", "demo", subject, "tutor")
        pid = client.context("Synthetic lesson")["packet_id"]
        assert client.valid(pid)
        assert not Bridge("a", "demo", other, "tutor").valid(pid)
    with mode(mp, "A", c):
        with memory_db() as db:
            before = db.execute("""SELECT grant_generation FROM memory_speaker_grants
                WHERE app_id='a' AND tenant_id='demo' AND user_id=%s
                AND persona_id='tutor' AND principal='backend' AND role='agent'
                FOR UPDATE""", (subject,)).fetchone()[0]
            db.execute("""DELETE FROM memory_speaker_grants WHERE app_id='a'
                AND tenant_id='demo' AND user_id=%s AND persona_id='tutor'
                AND principal='backend' AND role='agent'""", (subject,))
        assert not client.valid(pid)
        enroll_memory(subject)
        with memory_db() as db:
            after = db.execute("""SELECT grant_generation FROM memory_speaker_grants
                WHERE app_id='a' AND tenant_id='demo' AND user_id=%s
                AND persona_id='tutor' AND principal='backend' AND role='agent'""",
                (subject,)).fetchone()[0]
        assert before != after and not client.valid(pid)
    with mode(mp, "D", c):
        assert not client.valid(pid)
        assert client.valid(client.context("Synthetic lesson")["packet_id"])


def test_optional_frozen_control_checksum():
    """Verify an explicitly supplied external reference without importing it."""
    path = os.environ.get("ROLLBACK_LEGACY_CONTROL")
    expected = os.environ.get("ROLLBACK_LEGACY_SHA256")
    if not path and not expected:
        pytest.skip("no external frozen control supplied")
    import hmac
    import re
    assert path and expected and re.fullmatch(r"[0-9a-f]{64}", expected)
    control = Path(path)
    assert control.is_absolute() and control.resolve(strict=True) == control
    assert control.parent.stat().st_uid == os.getuid()
    assert control.parent.stat().st_mode & 0o022 == 0
    fd = os.open(control, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as file:
        st = os.fstat(file.fileno())
        assert stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and st.st_mode & 0o022 == 0
        assert 0 < st.st_size <= 1024 * 1024
        data = file.read(1024 * 1024 + 1)
        assert len(data) <= 1024 * 1024
    assert hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected)
