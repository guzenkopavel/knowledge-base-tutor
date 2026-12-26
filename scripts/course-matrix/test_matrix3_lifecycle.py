"""Offline Matrix3 lifecycle isolation checks. No services or registrations."""
import os
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/course-pilot"))
import matrix_lifecycle as life
import matrix_provision as provision
import matrix_tail as tail


@pytest.mark.parametrize("campaign,arm,flag", [
    ("matrix2", "A", "0"), ("matrix2", "D", "0"),
    ("matrix3", "A", "0"), ("matrix3", "D", "1"),
])
def test_stage_environment(tmp_path, campaign, arm, flag):
    salt = tmp_path / "trace-salt"
    salt.write_text("synthetic-test-salt")
    salt.chmod(0o600)
    cls = life.Matrix3Lifecycle if campaign == "matrix3" else life.Lifecycle
    obj = cls({}, "a" * 64, 0, tmp_path / "router", {})
    obj.base, obj.verified = tmp_path, True
    env = obj.stage_environment(arm, 0, 0)
    assert env["COURSES_TURN_DISPATCH_REUSE"] == flag
    assert env["COURSES_DIALOGUE_CAMPAIGN"] == campaign
    assert env.get("COURSES_MATRIX3_APPROVED") == ("1" if campaign == "matrix3" else None)
    assert env.get("COURSES_MATRIX3_GENERATION") == ("r1" if campaign == "matrix3" else None)
    assert env.get("COURSES_MATRIX_APPROVED") == ("1" if campaign == "matrix2" else None)
    with pytest.raises(life.GlobalStop):
        obj.stage_environment(arm, 1, 0)
    obj.verified = False
    with pytest.raises(life.GlobalStop):
        obj.stage_environment(arm, 0, 0)


@pytest.mark.parametrize("campaign,arm,m2,m3,reuse,expected", [
    ("matrix2", "A", "1", "0", "0", 77),
    ("matrix2", "D", "1", "0", "0", 77),
    ("matrix3", "A", "0", "1", "0", 77),
    ("matrix3", "D", "0", "1", "1", 77),
    ("matrix3", "D", "1", "1", "1", 2),
    ("matrix3", "D", "0", "1", "0", 2),
    ("matrix3", "A", "0", "1", "1", 2),
    ("matrix2", "D", "1", "0", "1", 2),
    ("matrix3", "D", "0", "0", "0", 2),
])
def test_stack_gate_uses_stub_before_any_service(tmp_path, campaign, arm, m2, m3, reuse, expected):
    # The first Python invocation is a stub that stops execution immediately.
    executable = tmp_path / ".venv/bin/python"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\nexit 77\n")
    executable.chmod(0o700)
    base = tmp_path / ".local/share/persea-tts-pilot/ll5" / ("matrix3-r1" if campaign == "matrix3" else campaign)
    env = dict(HOME=str(tmp_path), PATH=os.defpath, COURSES_LATENCY_ROOT=str(tmp_path),
               COURSES_ROUTER_ENV="unused", COURSES_TTS_DIRECTORY=str(base),
               COURSES_TURN_DISPATCH_REUSE=reuse, COURSES_DIALOGUE_CAMPAIGN=campaign,
               COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1")
    if m2 == "1": env["COURSES_MATRIX_APPROVED"] = m2
    if m3 == "1": env["COURSES_MATRIX3_APPROVED"] = m3
    if campaign == "matrix3": env["COURSES_MATRIX3_GENERATION"] = "r1"
    proc = subprocess.run(["/bin/bash", str(ROOT / "scripts/course-pilot/latency-stack.sh"),
                           "--allow-paid", arm], env=env, capture_output=True, timeout=5)
    assert proc.returncode == expected
    assert not base.exists()


@pytest.mark.parametrize("campaign,m2,m3,ok", [
    ("matrix2", "1", "0", True), ("matrix3", "0", "1", True),
    ("matrix3", "1", "1", False), ("matrix3", "0", "0", False),
    ("matrix2", "0", "1", False),
])
def test_memory_import_isolation(tmp_path, campaign, m2, m3, ok):
    env = dict(HOME=str(tmp_path), PATH=os.defpath, COURSES_DIALOGUE_CAMPAIGN=campaign,
               COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1", COURSES_DIAG_OWNER=str(uuid4()))
    if m2 == "1": env["COURSES_MATRIX_APPROVED"] = m2
    if m3 == "1": env["COURSES_MATRIX3_APPROVED"] = m3
    if campaign == "matrix3": env["COURSES_MATRIX3_GENERATION"] = "r1"
    code = ("import sys; sys.path.insert(0,sys.argv[1]); import latency_memory as m; "
            "assert m.BASE.name == sys.argv[2] and m.MATRIX")
    p = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT/"scripts/course-pilot"),
                        "matrix3-r1" if campaign == "matrix3" else campaign],
                       env=env, capture_output=True, timeout=5)
    assert (p.returncode == 0) is ok
    assert not (tmp_path / ".local/share/persea-tts-pilot/ll5").exists()


def test_verify_session_checks_runtime_binding(monkeypatch, tmp_path):
    hashes = {"synthetic.py": "a" * 64}
    runtime = dict(deepTutor="a"*64, deepRuntime="a"*64,
                   operatorSha="a"*64, asr="turbo", asrAttestationSha="a"*64,
                   routerPath="unused", routerSha="a"*64, sourceHashes=hashes,
                   sourceTree="b"*64, parityTree="c"*64, manifestFiles={}, runtimeReadySha="a"*64,
                   runtimeFiles={}, tariffEvidenceSha="a"*64, parityWeb="a"*64, candidateWeb="a"*64)
    candidate = dict(d3Tree="b"*64, parityTree="c"*64, sourcesSha=life.digest(hashes), reviewSha="d"*64)
    plan = dict(schema=3, campaign="matrix3", generation="r1", failedParent={},
                sha="e"*64, candidate=candidate)
    manifest = dict(planSha=plan["sha"], runtimeSha=life.digest(runtime), block=0)
    parent = [None, None, None, None, None, {"limits": {}}, {"run": "synthetic"}, None]
    data = {"plan.json": plan, "approval-0.json": manifest, "source-review.json": {},
            "matrix-manifest.json": {}, "runtime-manifest.json": runtime}
    monkeypatch.setattr(provision, "directory", lambda p: p)
    monkeypatch.setattr(provision, "read", lambda p: data[p.name])
    monkeypatch.setattr(provision, "load_tail_parent", lambda *a: parent)
    monkeypatch.setattr(provision, "load_failed_tail_parent", lambda *a: {})
    monkeypatch.setenv("COURSES_MATRIX3_GENERATION", "r1")
    monkeypatch.setattr(provision, "measure_tail_review", lambda *a: candidate)
    monkeypatch.setattr(provision, "load_tail_completed", lambda *a: [])

    class Provision:
        def __init__(self, *a): pass
        def verify(self, p): assert p == plan
        def verify_manifest(self, p, m): assert p == plan
        def seal(self, *a, **kw): return manifest

    monkeypatch.setattr(provision, "TailProvision", Provision)
    import ledger_controller
    monkeypatch.setattr(ledger_controller, "snapshot", lambda *a: {})
    obj = life.Matrix3Lifecycle(plan, life.digest(manifest), 0, tmp_path/"router", manifest)
    obj.base = tmp_path
    checks = []
    monkeypatch.setattr(obj, "_verify_runtime", lambda *a: checks.append(a))
    obj.verify_session(plan["sha"], tail.TARIFFS, {}, tmp_path/"ledger", life.digest(parent[6]))
    assert len(checks) == 1 and obj.runtime == runtime
    data["runtime-manifest.json"] = dict(runtime, sourceTree="f"*64)
    with pytest.raises(ValueError):
        obj.verify_session(plan["sha"], tail.TARIFFS, {}, tmp_path/"ledger", life.digest(parent[6]))
    assert len(checks) == 1


@pytest.mark.parametrize("campaign,m2,m3,subnet", [
    ("matrix2", True, False, "10.236.17.0/28"),
    ("matrix3", False, True, "10.236.26.0/28"),
])
def test_memory_prepare_separates_names_and_networks(tmp_path, campaign, m2, m3, subnet):
    env = dict(HOME=str(tmp_path), PATH=os.defpath, COURSES_DIALOGUE_CAMPAIGN=campaign,
               COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1", COURSES_DIAG_OWNER=str(uuid4()))
    if m2: env["COURSES_MATRIX_APPROVED"] = "1"
    if m3: env["COURSES_MATRIX3_APPROVED"] = "1"
    if m3: env["COURSES_MATRIX3_GENERATION"] = "r1"
    code = "import sys; sys.path.insert(0,sys.argv[1]); import latency_memory as m; m.prepare()"
    p = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT/"scripts/course-pilot")],
                       env=env, capture_output=True, timeout=10)
    assert p.returncode == 0
    base = tmp_path / ".local/share/persea-tts-pilot/ll5" / ("matrix3-r1" if m3 else campaign)
    generated = (base / "memory/derived/start.sh").read_text()
    assert subnet in generated and "persea-latency5-" + ("matrix3-r1" if m3 else campaign) in generated
    assert not (base.parent / ("matrix2" if m3 else "matrix3")).exists()


def test_stop_proof_only_after_successful_drain(tmp_path, monkeypatch):
    import ledger_controller

    obj = life.Matrix3Lifecycle({"sha": "a"*64}, "b"*64, 2, tmp_path/"router", {})
    obj.base, obj.verified, obj.opening_sha = tmp_path, True, "c"*64
    obj.ledger_path = tmp_path/"ledger"
    monkeypatch.setattr(ledger_controller, "snapshot", lambda *args: {"spent": 42})
    def fail(self): raise life.GlobalStop("unproven drain")
    monkeypatch.setattr(life.Lifecycle, "drain_and_reconcile", fail)
    with pytest.raises(life.GlobalStop): obj.drain_and_reconcile()
    assert not list(tmp_path.glob("*.stop.json"))
    monkeypatch.setattr(life.Lifecycle, "drain_and_reconcile", lambda self: None)
    obj.drain_and_reconcile()
    import json
    proof = json.loads((tmp_path/"block-2.stop.json").read_text())
    assert proof["snapshotSha"] == life.digest({"spent": 42})
    assert proof["approvalSha"] == "b"*64 and proof["pending"] == 0
    with pytest.raises(FileExistsError): obj.drain_and_reconcile()


def test_cleanup_only_own_prefix_and_preserves_unproven_volume(monkeypatch):
    import owned_volume_cleanup as cleanup

    obj = life.Matrix3Lifecycle({}, "a"*64, 0, Path("unused"), {})
    obj.quiet, obj._volume_armed = False, True
    calls = []
    monkeypatch.setattr(life, "docker_names", lambda kind:
        {obj.prefix + "-pg", obj.prefix + "-hs", "persea-latency5-matrix2-pg"}
        if kind == "container" else {obj.prefix + "-net", "foreign-net"})
    monkeypatch.setattr(cleanup, "cleanup_other", lambda kind, name, owner: calls.append((kind, name)))
    def pg(name, owner, armed, provision, preserve):
        calls.append(("pg", name, armed, preserve))
        return True
    monkeypatch.setattr(cleanup, "cleanup_pg", pg)
    with pytest.raises(life.GlobalStop): obj._cleanup_owned()
    assert calls == [("container", obj.prefix+"-hs"), ("pg", obj.prefix+"-pg", True, True),
                     ("network", obj.prefix+"-net")]


@pytest.mark.parametrize("campaign,expected", [("matrix2", "legacy"), ("matrix3", "tail")])
def test_client_selects_guard_before_creating_credentials(monkeypatch, campaign, expected):
    import latency_diag_client as client
    import latency_matrix_guard as guard

    calls = []
    def reject(kind):
        def check(*args, **kwargs):
            calls.append((kind, args, kwargs))
            raise ValueError("scope denied")
        return check
    monkeypatch.setattr(guard, "slot_scope", reject("legacy"))
    monkeypatch.setattr(guard, "tail_slot_scope", reject("tail"))
    monkeypatch.setattr(client.secrets, "token_urlsafe", lambda *a: pytest.fail("credential created"))
    if campaign == "matrix3":
        monkeypatch.setenv("COURSES_MATRIX3_GENERATION", "r1")
    directory = client.LL / ("matrix3-r1" if campaign == "matrix3" else campaign)
    claim = (0, 1, "a"*64)
    with pytest.raises(ValueError, match="scope denied"):
        client.run_matrix(directory, "origin", "dsn", "subject", "D", "slot", claim=claim)
    assert calls == [(expected, (directory, "slot", "subject", "D", "origin", "dsn"), {"claim": claim})]
    with pytest.raises(ValueError, match="Unknown matrix directory"):
        client.run_matrix(client.LL / "other", "origin", "dsn", "subject", "D", "slot", claim=claim)


def test_base_is_resolved_at_construction(monkeypatch, tmp_path):
    monkeypatch.setattr(life, "BASE", tmp_path / "legacy")
    monkeypatch.setattr(life, "LL", tmp_path / "ll")
    assert life.Lifecycle({}, "", 0, "router", {}).base == tmp_path / "legacy"
    assert life.Matrix3Lifecycle({}, "", 0, "router", {}).base == tmp_path / "ll/matrix3-r1"


def test_stop_attempts_all_owned_resources_and_retains_failures(monkeypatch):
    import latency_diag

    obj = life.Matrix3Lifecycle({}, "", 0, "router", {})
    obj.procs = ["first", "last"]
    obj.clusters = [(Path("first"), 1), (Path("last"), 2)]
    calls = []
    def stop_proc(proc):
        calls.append(("process", proc))
        if proc == "last": raise RuntimeError("stop failure")
    def stop_cluster(home, port, start):
        calls.append(("cluster", port))
        assert not start
        if port == 2: raise RuntimeError("cluster failure")
    def cleanup():
        calls.append(("cleanup", obj.quiet))
        raise RuntimeError("teardown failure")
    monkeypatch.setattr(life, "stop", stop_proc)
    monkeypatch.setattr(latency_diag, "cluster", stop_cluster)
    monkeypatch.setattr(obj, "_cleanup_owned", cleanup)
    with pytest.raises(life.GlobalStop) as error:
        obj.stop()
    assert str(error.value.__cause__) == "stop failure"
    assert calls == [("process", "last"), ("process", "first"),
                     ("cluster", 2), ("cluster", 1), ("cleanup", False)]
    assert obj.procs == ["last"] and obj.clusters == [(Path("last"), 2)]
    assert not obj.quiet and not obj.post_stop


def test_cleanup_continues_after_unproven_owner(monkeypatch):
    import owned_volume_cleanup as cleanup

    obj = life.Matrix3Lifecycle({}, "", 0, "router", {})
    obj._volume_armed = True
    monkeypatch.setattr(life, "docker_names", lambda kind:
        {obj.prefix+"-hs", obj.prefix+"-pg"} if kind == "container" else {obj.prefix+"-net"})
    calls = []
    def other(kind, name, owner):
        calls.append(kind)
        if kind == "container": raise life.GlobalStop("owner mismatch")
    def pg(*args, preserve):
        calls.append(("pg", preserve))
        return True
    monkeypatch.setattr(cleanup, "cleanup_other", other)
    monkeypatch.setattr(cleanup, "cleanup_pg", pg)
    with pytest.raises(life.GlobalStop): obj._cleanup_owned()
    assert calls == ["container", ("pg", True), "network"]
    assert obj._volume_armed


@pytest.mark.parametrize("valid", [True, False])
def test_prepare_only_binding_without_start(tmp_path, valid):
    import json
    base = tmp_path / ".local/share/persea-tts-pilot/ll5/matrix3-r1"
    (base/"memory").mkdir(parents=True, mode=0o700)
    base.chmod(0o700)
    manifest = dict(schema=3, campaign="matrix3", generation="r1", planSha="a"*64)
    for name, obj in (("matrix-manifest.json", manifest),
                      ("plan.json", dict(schema=3, campaign="matrix3", generation="r1", sha="a"*64)),
                      ("runtime-preparing.json", dict(registrationSha=life.digest(manifest) if valid else "b"*64))):
        path = base/name
        path.write_text(json.dumps(obj))
        path.chmod(0o600)
    env = dict(HOME=str(tmp_path), PATH=os.defpath, COURSES_DIALOGUE_CAMPAIGN="matrix3",
               COURSES_MATRIX3_APPROVED="1", COURSES_MATRIX3_GENERATION="r1",
               COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1",
               COURSES_DIAG_OWNER=str(uuid4()), COURSES_TTS_DIRECTORY=str(base),
               COURSES_LATENCY_NATIVE_MEMORY="1", COURSES_LATENCY_NATIVE_DSN_FILE=str(base/"native-pg/credentials.json"))
    code = ("import sys; sys.path.insert(0,sys.argv[1]); import latency_memory as m; "
            "import matrix_lifecycle as l; l.verify_docker_subnet=lambda:None; "
            "m.start=lambda: (_ for _ in ()).throw(AssertionError('start')); "
            "m.prepare_matrix3_only()")
    p = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT/"scripts/course-pilot")],
                       env=env, capture_output=True, timeout=5)
    assert (p.returncode == 0) is valid
    derived = base/"memory/derived"
    if not valid:
        assert not derived.exists()
        return
    assert derived.stat().st_uid == os.getuid() and derived.stat().st_mode & 0o777 == 0o700
    for name in ("start.sh", "serve.py", "hindsight_run.py", "proxy.py"):
        path = derived/name
        assert path.stat().st_uid == os.getuid() and path.stat().st_mode & 0o777 == 0o600
        if name.endswith(".py"):
            compile(path.read_bytes(), name, "exec")
    assert 'os.environ["COURSES_DIAG_OWNER"]' in (derived/"hindsight_run.py").read_text()
    assert '${COURSES_DIAG_OWNER:?}' in (derived/"start.sh").read_text()
    assert "COURSES_LATENCY_NATIVE_DSN_FILE" in (derived/"serve.py").read_text()
    subprocess.run(["/bin/bash", "-n", str(derived/"start.sh")], check=True, timeout=5)
    again = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT/"scripts/course-pilot")],
                           env=env, capture_output=True, timeout=5)
    assert again.returncode != 0


@pytest.mark.parametrize("tamper", ["content", "mode", "missing"])
def test_matrix3_derived_runtime_is_sealed(tmp_path, tamper):
    import json

    files = {name: b"synthetic" for name in (
        "manifest-ui.json", "manifest-setup.json", "trace-salt", "memory/proxy", "memory/password",
        "native-pg/credentials.json", "native-A/local.env", "native-D/local.env",
        *('memory/derived/' + n for n in ("start.sh", "serve.py", "hindsight_run.py", "proxy.py")))}
    for name, data in files.items():
        path = tmp_path/name
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(data)
        path.chmod(0o600)
    def write(name, data):
        path = tmp_path/name
        path.write_text(json.dumps(data))
        path.chmod(0o600)
    registration = {"campaign": "matrix3"}
    write("matrix-manifest.json", registration)
    hashes = {name: life.sha(tmp_path/name) for name in files}
    write("runtime-ready.json", {"registrationSha": life.digest(registration), "files": hashes})
    ready_sha = life.sha(tmp_path/"runtime-ready.json")
    life.verify_runtime(tmp_path, ready_sha, hashes)
    path = tmp_path/"memory/derived/start.sh"
    if tamper == "content": path.write_bytes(b"changed")
    elif tamper == "mode": path.chmod(0o644)
    else: path.unlink()
    with pytest.raises((life.GlobalStop, FileNotFoundError)):
        life.verify_runtime(tmp_path, ready_sha, hashes)


@pytest.mark.parametrize("config,expected", [
    ([{"Subnet": "10.236.25.0/28"}], None),
    ([{"Subnet": "10.236.26.0/28"}], "overlaps"),
    ([{"Subnet": "10.236.0.0/16"}], "overlaps"),
    ([{"Subnet": "10.236.26.8/29"}], "overlaps"),
    ([{"Subnet": "fd00::/64"}], None),
    (None, None),
    ([{"Subnet": "invalid"}], "unproven"),
    ([{}], "unproven"),
])
def test_ipam_checks_all_subnets_without_exposing_ids(config, expected):
    ident = "a"*64
    def run(args, **kwargs):
        assert kwargs["check"] and kwargs["capture_output"]
        if args[2] == "ls":
            return subprocess.CompletedProcess(args, 0, ident+"\n", "")
        assert args == ["docker", "network", "inspect", ident]
        return subprocess.CompletedProcess(args, 0, json.dumps([
            {"Id": ident, "IPAM": {"Config": config}, "Name": "private-name"}]), "")
    if expected:
        with pytest.raises(life.GlobalStop, match=expected) as error:
            life.verify_docker_subnet(run=run)
        assert ident not in str(error.value) and "private-name" not in str(error.value)
    else:
        life.verify_docker_subnet(run=run)


@pytest.mark.parametrize("failure", ["daemon", "changed", "malformed", "missing"])
def test_ipam_inventory_failure_is_closed(failure):
    ident = "b"*64
    def run(args, **kwargs):
        if failure == "daemon":
            raise subprocess.CalledProcessError(1, args, stderr="private")
        if args[2] == "ls":
            return subprocess.CompletedProcess(args, 0, ident+"\n", "")
        if failure == "malformed":
            return subprocess.CompletedProcess(args, 0, "{", "")
        rows = [{"Id": "c"*64 if failure == "changed" else ident}]
        return subprocess.CompletedProcess(args, 0, json.dumps(rows), "")
    with pytest.raises(life.GlobalStop, match="inventory unproven") as error:
        life.verify_docker_subnet(run=run)
    assert ident not in str(error.value) and "private" not in str(error.value)


def test_matrix3_checks_ipam_before_claim(monkeypatch):
    obj = life.Matrix3Lifecycle({}, "", 0, "router", {})
    calls = []
    monkeypatch.setattr(life.Lifecycle, "assert_stopped", lambda self: calls.append("stopped"))
    def fail():
        calls.append("ipam")
        raise life.GlobalStop("overlap")
    monkeypatch.setattr(life, "verify_docker_subnet", fail)
    with pytest.raises(life.GlobalStop, match="overlap"):
        obj.assert_stopped()
    assert calls == ["stopped", "ipam"] and obj.failure_stage == "ipam_preflight"
