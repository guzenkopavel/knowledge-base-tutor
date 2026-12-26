"""Offline checks for T013 product parity and acoustic evidence."""
import os
import subprocess
import sys

import pytest

import latency_quality as q


def test_matrix_environment_is_not_affected_by_ambient_python_or_pytest():
    env = q.matrix_env(q.ROOT, {"PYTHONPATH": "/foreign", "PYTHONHOME": "/foreign",
                                "PYTEST_ADDOPTS": "--foreign", "PYTEST_PLUGINS": "foreign",
                                "COURSES_ENGINE": "deeptutor"})
    assert env["PYTHONPATH"] == str(q.ROOT)
    assert env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    assert env["PYTHONDONTWRITEBYTECODE"] == "1"
    assert not {"PYTHONHOME", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"} & env.keys()
    assert env["COURSES_ENGINE"] == "deeptutor"


@pytest.mark.parametrize("arm", ["A", "D"])
def test_actual_product_imports_and_collection(arm):
    baseline = q.Path.home() / ".local/share/persea-tts-pilot/ll5/baseline-parity"
    if arm == "A" and not baseline.exists():
        pytest.skip("Private parity checkout is not installed")
    root = q.matrix_root(arm)
    q.verify_matrix_imports(root)
    env = q.matrix_env(root, {"PATH": os.environ.get("PATH", "/usr/bin:/bin")})
    proc = subprocess.run([sys.executable, "-B", "-m", "pytest", "--collect-only", "-q",
                           "--rootdir", str(root), "--noconftest", "-p", "no:cacheprovider",
                           "services/courses/tests/test_course_matrix.py"],
                          cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "10 tests collected" in proc.stdout


def test_acoustic_dispute_cannot_pass_without_independent_review():
    cell = {"version": "A", "engine": "reference", "mode": "review", "profile": "G", "lesson": "cafe"}
    row = dict(cell, check="long:02-1", outcome="pass", acoustic="confirmed", text=True,
               cursor=True, meaning=True, nextStep=True, source=True, positions=[100], needsListening=False)
    assert q.voice_state(row, [row], [], cell, row["check"]) == "pass"
    for changes in ({"needsListening": True}, {"needsListening": None},
                    {"positions": [True]}, {"positions": [float("nan")]}):
        changed = dict(row, **changes)
        assert q.voice_state(changed, [changed], [], cell, row["check"]) == "open"

def test_native_grader_uses_shared_pilot_meter_without_network(monkeypatch):
    from services.courses import pilot_billing
    calls = []
    monkeypatch.setenv("COURSES_TTS_ISOLATED", "1")
    monkeypatch.setenv("COURSES_TTS_PILOT", "synthetic")
    monkeypatch.setattr(pilot_billing, "_control", calls.append)
    body = {"model": "deepseek/deepseek-v4.1-flash-1214", "messages": []}
    priced = pilot_billing.metered(body, "grader")
    assert priced["provider"]["allow_fallbacks"] is False
    assert len(calls) == 1 and calls[0]["route"] == "grader"
    with pytest.raises(ValueError):
        pilot_billing.metered(dict(body, model="unpriced"), "grader")


def test_worker_dispatch_uses_bound_engine(monkeypatch):
    from services.courses import worker
    from types import SimpleNamespace
    class DB:
        def execute(self, sql, args):
            result = ({"text": "fixture"} if "SELECT payload" in sql else
                      "deeptutor" if "SELECT adapter" in sql else False)
            return SimpleNamespace(fetchone=lambda: (result,))
    from contextlib import nullcontext
    monkeypatch.setattr(worker, "connect", lambda: nullcontext(DB()))
    monkeypatch.setattr(worker, "checked", lambda db, lease: (None, {"generation": 1}))
    monkeypatch.setattr(worker, "command", lambda *args: "command")
    monkeypatch.setattr(worker, "notify", lambda *args: None)
    lease = SimpleNamespace(owner=("a", "demo", "subject"), eid="enrollment", op="op", action="evaluate")
    calls = []
    def registry(route):
        calls.append(route)
        return SimpleNamespace(execute=lambda cmd: (route, cmd))
    assert worker.dispatch(lease, registry) == ("deeptutor", "command")
    assert calls == ["deeptutor"]
