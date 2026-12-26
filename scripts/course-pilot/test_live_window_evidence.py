"""Opt-in PostgreSQL tests on an explicitly isolated Unix-socket cluster."""
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import sys
from uuid import uuid4

import pytest

if os.getenv("WINDOW_EVIDENCE_TEST_ISOLATED") != "1":
    pytest.skip("requires an explicitly isolated disposable PostgreSQL cluster", allow_module_level=True)

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

sys.path.insert(0, str(Path(__file__).parent))
import latency_window_evidence as evidence
from services.common.identity import PostgresCredentialRegistry
from services.common.migrate import migrate
from services.common.register import register
from services.common.tests.engine_fixtures import pin_retain
from services.memory.engine_queue import register_outbox
from services.memory.engine_windows import capture_window
from services.memory.engine_window_worker import enqueue_window
from services.memory.events import append_event
from services.memory.register_contact import register_contact
from services.memory.sessions import open_session


def test_invalid_inputs_do_not_open_a_connection():
    with pytest.raises(ValueError):
        evidence.wait_window(None, None, subject="u", persona="p", scene="", source_id="s",
                             source_rev=True, value="альт")
    with pytest.raises(ValueError):
        evidence.wait_background("", "", timeout=0)


def test_deadline_limits_each_statement(monkeypatch):
    calls = []
    class DB:
        def execute(self, query, params=None):
            calls.append((query, params))
            return "result"
    clock = [10.0]
    monkeypatch.setattr(evidence.time, "monotonic", lambda: clock[0])
    db = evidence._Bound(DB(), 10.05)
    assert db.execute("SELECT 1") == "result"
    assert calls[0][0].startswith("SELECT set_config")
    clock[0] = 10.06
    with pytest.raises(TimeoutError):
        db.execute("SELECT 2")
    assert len(calls) == 2


def isolated():
    if os.getenv("WINDOW_EVIDENCE_TEST_ISOLATED") != "1":
        pytest.skip("requires an explicitly isolated disposable PostgreSQL cluster")
    root = Path(os.environ["WINDOW_EVIDENCE_TEST_ROOT"])
    if (not root.is_absolute() or root.resolve() != root or root.stat().st_uid != os.getuid()
            or root.stat().st_mode & 0o077):
        raise ValueError("Private test cluster required")
    pid = (root / "data/postmaster.pid").read_text().splitlines()
    if len(pid) < 2 or Path(pid[1]) != root / "data":
        raise ValueError("Unexpected test cluster")
    result = []
    for key, name in (("WINDOW_EVIDENCE_TEST_MEMORY_DSN", "companion_memory"),
                      ("WINDOW_EVIDENCE_TEST_PROFILE_DSN", "companion_user_profile")):
        dsn = os.environ[key]
        fields = conninfo_to_dict(dsn)
        if (set(fields) - {"host", "dbname", "user"} or fields.get("host") != str(root / "socket")
                or fields.get("dbname") != name or fields.get("user") != name):
            raise ValueError("Only the isolated local socket is allowed")
        result.append(dsn)
    return result


@pytest.fixture
def sample():
    memory_dsn, profile_dsn = isolated()
    app = "we-" + uuid4().hex
    token = uuid4().hex
    cfg = {"memory_mode": "standard", "profile_integration": True,
           "profile_evidence": {"enabled": True}, "profile_extraction": {"enabled": True},
           "consolidation": {"enabled": True, "threshold": 2, "window_size": 2}}
    manifest = {"app_id": app, "config_revision": 1, "config": cfg, "tenants": ["demo"],
                "credential": {"sha256": hashlib.sha256(token.encode()).hexdigest(),
                               "principal": "backend", "permissions": ["session.open", "event.write"],
                               "tenants": ["demo"]}}
    with psycopg.connect(memory_dsn, autocommit=True) as memory, \
         psycopg.connect(profile_dsn, autocommit=True) as profile:
        migrate(memory, "memory")
        migrate(profile, "user-profile")
        register(memory, manifest, guard=False)
        register(profile, manifest, guard=False)
        register_contact(memory, {"app_id": app, "tenant": "demo", "principal": "backend",
            "user": "synthetic", "persona": "tutor", "relation": "relation", "channel": "web",
            "audience": "private", "speakers": [{"role": "user", "id": "synthetic"}]})
        identity = PostgresCredentialRegistry(lambda: psycopg.connect(memory_dsn)).authenticate("Bearer " + token)
        session = open_session(memory, identity, {"client_session": "test", "select": {
            "user": "synthetic", "persona": "tutor", "channel": "web", "audience": "private"}}, "open")
        sources = []
        for i in range(4):
            receipt = append_event(memory, identity, session["session_id"], {
                "write_ref": session["write_ref"], "policy_epoch": session["stamp"]["policy_epoch"],
                "branch_rev": session["stamp"]["branch_rev"], "event": {
                    "meta": {"event_id": f"e{i}", "turn_id": f"t{i}", "source_id": f"s{i}",
                             "source_rev": 1, "speaker": "synthetic", "role": "user",
                             "origin": "conversation", "at": datetime.now(timezone.utc).isoformat(),
                             "modality": "text"},
                    "data": {"kind": "message", "stage": "final_input", "text": f"synthetic input {i}"}
                }}, f"event{i}")
            sources.append(receipt["source"]["id"])
        while register_outbox(memory):
            pass
        memory.execute("UPDATE memory_engine_jobs SET status='published' WHERE app_id=%s", (app,))
        for (job,) in memory.execute("SELECT job_id FROM memory_engine_jobs WHERE app_id=%s", (app,)):
            pin_retain(memory, job)
        bank, epoch = memory.execute("SELECT bank_id,policy_epoch FROM memory_engine_jobs WHERE app_id=%s LIMIT 1",
                                     (app,)).fetchone()
        scope = (app, "demo", "synthetic", "tutor")
        profile.execute("INSERT INTO user_profile_state(app_id,tenant_id,user_id,profile_version) VALUES (%s,'demo','synthetic',2)",
                        (app,))
        for n, value in enumerate(("альт", "гитара")):
            with memory.transaction():
                window = capture_window(memory, scope, bank, 2, unassigned=True, minimum=2)
                assert window and enqueue_window(memory, window)
                memory.execute("UPDATE memory_engine_window_runs SET status='summarized' WHERE window_id=%s", (window,))
                memory.execute("INSERT INTO memory_profile_extraction_jobs(window_id,status) VALUES (%s,'done')", (window,))
                selected = memory.execute("""SELECT j.source_id FROM memory_engine_window_members m
                    JOIN memory_engine_jobs j USING(job_id) WHERE m.window_id=%s ORDER BY j.created_at,j.job_id""",
                    (window,)).fetchall()
                source = selected[0][0]
                proof, claim = f"{app}-proof-{n}", f"{app}-claim-{n}"
                memory.execute("""INSERT INTO memory_profile_proofs
                    (proof_id,dependency_id,app_id,tenant_id,user_id,source_id,source_revision,source_epoch,value_hash)
                    VALUES (%s,%s,%s,'demo','synthetic',%s,1,0,%s)""",
                    (proof, f"{app}-dependency-{n}", app, source, b"x" * 32))
                receipt = {"claim_id": claim, "revision": 1, "profile_version": n + 1, "state": "active"}
                memory.execute("""INSERT INTO memory_profile_extraction_items
                    (window_id,ordinal,source_id,source_revision,field,start_offset,end_offset,proof_id,
                     owner_key,owner_version,receipt)
                    VALUES (%s,0,%s,1,'music.instrument',0,1,%s,%s,%s,%s)""",
                    (window, source, proof, f"{app}-key-{n}", n, Jsonb(receipt)))
            profile.execute("""INSERT INTO user_profile_claims
                (claim_id,app_id,tenant_id,user_id,current_revision) VALUES (%s,%s,'demo','synthetic',1)""",
                (claim, app))
            profile.execute("""INSERT INTO user_profile_claim_revisions
                (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
                VALUES (%s,1,%s,'active',%s,'{}',%s,'allow')""",
                (claim, n + 1, Jsonb({"field": "music.instrument", "value": value}),
                 Jsonb({"type": "memory", "proofs": [proof]})))
        yield memory, profile, memory_dsn, app


def test_two_scoped_windows_and_negative_evidence(sample, monkeypatch):
    memory, profile, dsn, app = sample
    rows = memory.execute("""SELECT i.source_id FROM memory_profile_extraction_items i
       JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s ORDER BY w.created_at""", (app,)).fetchall()
    assert len(rows) == 2
    kwargs = dict(app=app, tenant="demo", subject="synthetic", persona="tutor", scene="", branch="main", timeout=2)
    for (source,), value in zip(rows, ("альт", "гитар")):
        assert evidence.wait_window(memory, profile, source_id=source, source_rev=1, value=value, **kwargs) == {
            "confirmedWindows": 1, "profileClaims": 1}
        for changes in ({"scene": "other"}, {"branch": "other"}, {"persona": "other"}):
            with pytest.raises(ValueError):
                evidence.wait_window(memory, profile, source_id=source, source_rev=1, value=value, **(kwargs | changes))
        with pytest.raises(ValueError):
            evidence.wait_window(memory, profile, source_id=source, source_rev=2, value=value, **kwargs)
        with pytest.raises(ValueError):
            evidence.wait_window(memory, profile, source_id=source, source_rev=1, value="wrong", **kwargs)
    with memory.transaction(force_rollback=True):
        memory.execute("DELETE FROM memory_scope_grants WHERE app_id=%s", (app,))
        with pytest.raises(ValueError):
            evidence.wait_window(memory, profile, source_id=rows[0][0], source_rev=1, value="альт", **kwargs)
    with profile.transaction(force_rollback=True):
        profile.execute("""UPDATE user_profile_claim_revisions SET basis='{"type":"memory","proofs":[]}'
            WHERE claim_id=%s""", (f"{app}-claim-0",))
        with pytest.raises(ValueError):
            evidence.wait_window(memory, profile, source_id=rows[0][0], source_rev=1, value="альт", **kwargs)
    monkeypatch.setattr(evidence, "_pause", lambda deadline: None)
    assert evidence.wait_background(dsn, "synthetic", timeout=2, app=app)["confirmedWindows"] == 2
    memory.execute("UPDATE memory_profile_extraction_jobs SET status='conflict' WHERE window_id IN "
                   "(SELECT window_id FROM memory_engine_windows WHERE app_id=%s)", (app,))
    try:
        with pytest.raises(ValueError):
            evidence.wait_background(dsn, "synthetic", timeout=2, app=app)
    finally:
        memory.execute("UPDATE memory_profile_extraction_jobs SET status='done' WHERE window_id IN "
                       "(SELECT window_id FROM memory_engine_windows WHERE app_id=%s)", (app,))


def test_additional_basis_and_unconfirmed_deadline(sample, monkeypatch):
    memory, profile, _, app = sample
    window, primary, proof, claim = memory.execute("""SELECT i.window_id,i.source_id,i.proof_id,i.receipt->>'claim_id'
       FROM memory_profile_extraction_items i JOIN memory_engine_windows w USING(window_id)
       WHERE w.app_id=%s ORDER BY w.created_at LIMIT 1""", (app,)).fetchone()
    extra = memory.execute("""SELECT j.source_id FROM memory_engine_window_members m
       JOIN memory_engine_jobs j USING(job_id) WHERE m.window_id=%s AND j.source_id<>%s""",
       (window, primary)).fetchone()[0]
    extra_proof = app + "-extra"
    kwargs = dict(app=app, subject="synthetic", persona="tutor", scene="", source_rev=1, value="альт", timeout=2)
    with memory.transaction(force_rollback=True), profile.transaction(force_rollback=True):
        memory.execute("""INSERT INTO memory_profile_proofs
          (proof_id,dependency_id,app_id,tenant_id,user_id,source_id,source_revision,source_epoch,value_hash)
          VALUES (%s,%s,%s,'demo','synthetic',%s,1,0,%s)""",
          (extra_proof, app + "-extra-dep", app, extra, b"y" * 32))
        memory.execute("""INSERT INTO memory_profile_extraction_item_bases
          (window_id,ordinal,source_id,source_revision,start_offset,end_offset,proof_id)
          VALUES (%s,0,%s,1,0,1,%s)""", (window, extra, extra_proof))
        profile.execute("""UPDATE user_profile_claim_revisions
          SET basis=jsonb_set(basis,'{proofs}',%s) WHERE claim_id=%s""",
          (Jsonb([proof, extra_proof]), claim))
        assert evidence.wait_window(memory, profile, source_id=extra, **kwargs)["profileClaims"] == 1
    with memory.transaction(force_rollback=True):
        memory.execute("UPDATE memory_engine_window_runs SET status='polling' WHERE window_id=%s", (window,))
        import time
        monkeypatch.setattr(evidence, "_pause", lambda deadline: time.sleep(min(.01, evidence._remaining(deadline))))
        with pytest.raises(TimeoutError):
            evidence.wait_window(memory, profile, source_id=primary, **(kwargs | {"timeout": .05}))


def test_memory_read_probe_real_windows_and_rollback(sample):
    memory, _, memory_dsn, app = sample
    _, profile_dsn = isolated()
    rows = memory.execute("""SELECT i.source_id FROM memory_profile_extraction_items i
        JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=%s ORDER BY w.created_at""",
        (app,)).fetchall()
    opts = dict(autocommit=True, options="-c default_transaction_read_only=on")
    with psycopg.connect(memory_dsn, **opts) as m, psycopg.connect(profile_dsn, **opts) as p:
        probe = evidence.memory_read_probe(m)
        assert evidence.memory_read_probe(probe) is probe
        args = dict(app=app, tenant="demo", subject="synthetic", persona="tutor",
                    scene="", branch="main", source_rev=1, timeout=2)
        for (source,), value in zip(rows, ("альт", "гитара")):
            assert evidence.wait_window(probe, p, source_id=source, value=value, **args) == {
                "confirmedWindows": 1, "profileClaims": 1}
            from latency_voice_windows import current_windows
            assert len(current_windows(probe, p, "synthetic", {
                "source_id": source, "source_rev": 1, "persona": "tutor", "scene": "", "branch": "main"
            }, value, app=app)) == 1
        assert m.execute("SHOW default_transaction_read_only").fetchone() == ("on",)
        assert m.execute("SHOW transaction_read_only").fetchone() == ("on",)
        assert p.execute("SHOW transaction_read_only").fetchone() == ("on",)
        assert not hasattr(probe, "commit")
        with probe.transaction():
            result = probe.execute("SELECT config FROM applications WHERE app_id=%s", (app,))
            assert result.fetchone() is not None
            assert not hasattr(result, "execute") and not hasattr(result, "connection")
        # A test-only write through the raw connection proves rollback on
        # success and failure. The probe itself cannot issue this statement.
        with m.transaction():
            m.execute("SET TRANSACTION READ WRITE")
            m.execute("CREATE TEMP TABLE probe_rollback_check (n integer)")
        for fail in (False, True):
            try:
                with probe.transaction():
                    m.execute("INSERT INTO probe_rollback_check VALUES (1)")
                    if fail:
                        raise RuntimeError("synthetic failure")
            except RuntimeError:
                assert fail
            assert m.execute("SELECT count(*) FROM probe_rollback_check").fetchone() == (0,)
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            m.execute("DELETE FROM applications WHERE false")
        with pytest.raises(ValueError):
            probe.execute("SELECT 1")
        for sql in ("INSERT INTO probe_rollback_check VALUES (1)", "DELETE FROM probe_rollback_check",
                    "UPDATE probe_rollback_check SET n=2", "TRUNCATE probe_rollback_check",
                    "SET TRANSACTION READ WRITE", "SELECT pg_sleep(1)",
                    "SELECT set_config('role','postgres',true)",
                    "SELECT config FROM applications WHERE app_id=%s; DELETE FROM applications"):
            with probe.transaction(), pytest.raises(ValueError):
                probe.execute(sql)
        assert m.execute("SHOW transaction_read_only").fetchone() == ("on",)


def test_memory_read_probe_rejects_unsafe_connection(sample):
    memory, _, memory_dsn, _ = sample
    with pytest.raises(ValueError):
        evidence.memory_read_probe(memory)
    with psycopg.connect(memory_dsn, autocommit=True,
                         options="-c default_transaction_read_only=on") as readonly:
        with readonly.transaction(), pytest.raises(ValueError):
            evidence.memory_read_probe(readonly)
