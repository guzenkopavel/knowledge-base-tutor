"""Offline checks for the quality2 operator boundary. No services are started."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from xml.etree.ElementTree import fromstring

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "course-pilot"))
import latency_quality as q
import latency_quality_guard as guard
import latency_quality_ops as ops
import latency_quality_run as protocol


@pytest.fixture
def configs(tmp_path):
    base = tmp_path.resolve() / "quality2"
    base.mkdir(mode=0o700)
    envs = {}
    for arm, prefix in (("A", "197"), ("D", "199")):
        home = base / ("native-" + arm)
        home.mkdir(mode=0o700)
        dsn = f"postgresql://companion_courses:synthetic@127.0.0.1:{prefix}49/companion_courses"
        path = home / "local.env"
        path.write_text("COURSES_PILOT=1\nCOURSES_DSN=" + dsn + "\nCOURSES_SERVER_A=unused\n")
        path.chmod(0o600)
        envs[arm] = dict(COURSES_DSN=dsn, COURSES_ORIGIN=f"http://127.0.0.1:{prefix}50")
    return base, envs


@pytest.mark.parametrize("arm", ["A", "D"])
def test_real_app_preflight_without_connections(configs, arm):
    base, envs = configs
    env = dict(envs[arm])
    env["COURSES_PILOT"] = q.matrix_pilot(arm, env, base)
    if arm == "A" and not (q.Path.home()/".local/share/persea-tts-pilot/ll5/baseline-parity").exists():
        pytest.skip("Private parity checkout is not installed")
    root = q.matrix_root(arm)
    child = q.matrix_env(root, dict(env, PATH=os.environ.get("PATH", "/usr/bin:/bin")))
    assert "COURSES_SERVER_A" not in child
    # Construct the actual ASGI application without opening sockets or a DB.
    code = """
import socket
def forbidden(*args, **kwargs):
    raise AssertionError("network forbidden")
socket.socket.connect = forbidden
socket.socket.connect_ex = forbidden
from services.courses.http import create_app
assert create_app() is not None
"""
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=root, env=child,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    child.pop("COURSES_PILOT")
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=root, env=child,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode != 0


@pytest.mark.parametrize("arm", ["A", "D"])
def test_matrix_rejects_wrong_or_untrusted_local_configuration(configs, arm):
    base, envs = configs
    env = envs[arm]
    assert q.matrix_pilot(arm, env, base) == "1"
    for bad in (dict(env, COURSES_DSN=env["COURSES_DSN"]+"?other=1"),
                dict(env, COURSES_ORIGIN="http://localhost:1234")):
        with pytest.raises(ValueError):
            q.matrix_pilot(arm, bad, base)
    path = base / ("native-"+arm) / "local.env"
    path.chmod(0o644)
    with pytest.raises(ValueError):
        q.matrix_pilot(arm, env, base)
    path.chmod(0o600)
    path.write_text("COURSES_PILOT=0\nCOURSES_DSN="+env["COURSES_DSN"]+"\n")
    with pytest.raises(ValueError):
        q.matrix_pilot(arm, env, base)
    path.unlink()
    path.symlink_to(base / "native-D" / "local.env" if arm == "A" else base / "native-A" / "local.env")
    with pytest.raises(ValueError):
        q.matrix_pilot(arm, env, base)


def test_campaign_selector_and_parent_are_explicit(monkeypatch):
    assert guard.quality_base({}).name == "quality1"
    assert guard.quality_base({"COURSES_QUALITY_TAIL":"1"}).name == "quality2"
    for flag in ("", "0", "true", "2"):
        with pytest.raises(ValueError):
            guard.quality_base({"COURSES_QUALITY_TAIL":flag})
    from quality_parent import expected_binding
    assert expected_binding()["schema"] == 1
    # Schema 2 cannot pass the historical verifier without the bound parent.
    with pytest.raises(ValueError):
        guard.verify_plan({"schema":2, "run":str(uuid4())}, {}, {})
    with pytest.raises(ValueError):
        protocol.verify({"schema":2}, {})


def test_diagnostics_allow_only_bounded_categories():
    cases = [fromstring('<testcase><failure message="RuntimeError: private"/></testcase>'),
             fromstring('<testcase><error message="secret/path"/></testcase>')]
    assert q.matrix_errors(cases) == {"failure:RuntimeError":1, "error:unknown":1}
    assert ops.safe_matrix_errors(json.dumps({"errors":{"failure:RuntimeError":1,
        "failure:secret":9, "error:unknown":True, "error:ValueError":1000}})) == {"failure:RuntimeError":1}
    assert ops.safe_matrix_errors("private raw text") == {}


@pytest.mark.parametrize("arm", ["A", "D"])
@pytest.mark.parametrize("tail", [False, True])
def test_matrix_child_receives_only_validated_pilot(configs, monkeypatch, arm, tail):
    from types import SimpleNamespace
    base, envs = configs
    if not tail:
        target = base.with_name("quality1")
        base.rename(target)
        base = target
    (base / "trace-salt").write_text("synthetic")
    monkeypatch.setattr(ops, "BASE", base)
    captured = {}
    def run(cmd, **kwargs):
        captured.update(kwargs["env"])
        return SimpleNamespace(returncode=0, stdout='{}')
    monkeypatch.setattr("latency_block.load_env", lambda path: {"COURSES_DSN":envs[arm]["COURSES_DSN"]})
    monkeypatch.setattr(ops.subprocess, "run", run)
    instance = ops.QualityOps.__new__(ops.QualityOps)
    instance.current = dict(arm=arm, engine="reference")
    instance.trusted = dict(envs[arm], COURSES_SERVER_A="must-not-pass")
    instance.secret = "synthetic"
    instance.plan = dict(retainSamples=False)
    action = dict(slot=str(uuid4()), metadata=dict(action="matrix"), upper=dict(tutor=0, grader=0))
    assert instance.run(action) == {}
    assert captured["COURSES_PILOT"] == "1"
    assert captured["COURSES_DIALOGUE_CAMPAIGN"] == base.name+"-"+arm
    assert captured.get("COURSES_QUALITY_TAIL") == ("1" if tail else None)
    assert "COURSES_SERVER_A" not in captured


def test_tail_registration_verifies_parent_and_preserves_suffix(monkeypatch):
    import quality_parent
    baseline = dict(counts=dict.fromkeys(protocol.ROUTES, 0), spent=0)
    parent = dict(quality_parent.expected_binding(), baselineSha=protocol.digest(baseline))
    monkeypatch.setattr(quality_parent, "validate_binding", lambda p: None)
    tariffs = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)
    plan = protocol.register_tail(str(uuid4()), baseline, tariffs, {}, False, parent)
    assert [a["originalIndex"] for a in plan["actions"]] == list(range(1, 244))
    assert plan["actions"][0]["index"] == 0
    protocol.verify(plan, {}, parent=parent)
    with pytest.raises(ValueError):
        protocol.verify(plan, {})
    with pytest.raises(ValueError):
        protocol.verify(plan, {}, parent=dict(parent, baselineSha="changed"))


@pytest.mark.parametrize("arm", ["A", "D"])
def test_missing_pilot_cannot_inherit_environment(configs, monkeypatch, arm):
    base, envs = configs
    path = base / ("native-"+arm) / "local.env"
    path.write_text("COURSES_DSN="+envs[arm]["COURSES_DSN"]+"\n")
    monkeypatch.setenv("COURSES_PILOT", "1")
    with pytest.raises(ValueError):
        q.matrix_pilot(arm, envs[arm], base)


def test_approve_checks_bound_parent_before_claim(configs, monkeypatch):
    from contextlib import nullcontext
    import quality_parent
    base, _ = configs
    baseline = dict(counts=dict.fromkeys(protocol.ROUTES, 0), spent=0)
    parent = dict(quality_parent.expected_binding(), baselineSha=protocol.digest(baseline))
    tariffs = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)
    monkeypatch.setattr(quality_parent, "validate_binding", lambda p: None)
    run = str(uuid4())
    plan = protocol.register_tail(run, baseline, tariffs, {}, False, parent)
    (base / "plan.json").write_text(json.dumps(plan))
    monkeypatch.setattr(ops, "BASE", base)
    calls = []
    def verified(ll, *, run):
        calls.append(("parent", run))
        return parent
    monkeypatch.setattr(quality_parent, "verified_parent", verified)
    class Probe:
        def __init__(self, *args): pass
        def source_hashes(self): return {}
        def lock(self): return nullcontext()
        def verify_seal(self, p):
            calls.append(("seal", p["run"]))
            raise ValueError("stop before claim")
        def claim_block(self, block):
            pytest.fail("No claim permitted")
    monkeypatch.setattr(ops, "QualityOps", Probe)
    with pytest.raises(ValueError, match="stop before claim"):
        ops.approve("unused", plan["blocks"][0]["sha"], None, {})
    assert calls == [("parent", run), ("seal", run)]
    plan["parent"]["sealSha"] = "changed"
    (base / "plan.json").write_text(json.dumps(plan))
    calls.clear()
    with pytest.raises(ValueError, match="Registration changed"):
        ops.approve("unused", plan["blocks"][0]["sha"], None, {})
    assert calls == [("parent", run)]
