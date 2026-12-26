"""Offline lifecycle checks; no lab instances or Docker resources are created."""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path


def test_session_cleans_root_after_caller_is_killed(tmp_path):
    marker = tmp_path / "ready"
    env = {k: v for k, v in os.environ.items()
           if k not in ("PERSEA_PYTEST_LAB_ROOT", "PERSEA_PYTEST_LAB_TOKEN", "LEARNING_LAB_TEST")}
    code = ("import os,time,pathlib; "
            "pathlib.Path(os.environ['SESSION_MARKER']).write_text(os.environ['PERSEA_PYTEST_LAB_ROOT']); "
            "time.sleep(120)")
    env["SESSION_MARKER"] = str(marker)
    proc = subprocess.Popen([sys.executable, "-B", "-m", "scripts.learning_lab.session", "--",
                             sys.executable, "-B", "-c", code], env=env)
    try:
        deadline = time.monotonic() + 20
        while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marker.exists()
        root = Path(marker.read_text())
        assert root.is_dir()
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=5)
        deadline = time.monotonic() + 45
        while root.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not root.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_session_stops_when_parent_pipe_closes(tmp_path):
    marker = tmp_path / "ready"
    env = {k: v for k, v in os.environ.items()
           if k not in ("PERSEA_PYTEST_LAB_ROOT", "PERSEA_PYTEST_LAB_TOKEN", "LEARNING_LAB_TEST")}
    env.update(PERSEA_SESSION_PARENT_PIPE="1", SESSION_MARKER=str(marker))
    code = ("import os,time,pathlib; "
            "pathlib.Path(os.environ['SESSION_MARKER']).write_text(os.environ['PERSEA_PYTEST_LAB_ROOT']); "
            "time.sleep(120)")
    proc = subprocess.Popen([sys.executable, "-B", "-m", "scripts.learning_lab.session", "--",
                             sys.executable, "-B", "-c", code], env=env, stdin=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 20
        while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marker.exists()
        root = Path(marker.read_text())
        proc.stdin.close()
        assert proc.wait(timeout=45) == 130
        assert not root.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
