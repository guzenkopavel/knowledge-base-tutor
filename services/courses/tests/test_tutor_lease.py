"""Re-use, revocation and worker death for the synthetic DeepTutor pilot."""

import os
import subprocess
import sys
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from ..engine.deeptutor import digest, isolation_failed, lease
from ..engine.deeptutor.runtime import record_usage


def command(action, generation=1, attempt="a"):
    return SimpleNamespace(
        scope="private",
        enrollment_id="e",
        generation=generation,
        payload={"attemptId": attempt},
        action=action,
    )


@pytest.fixture
def pool(monkeypatch):
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("COURSES_WARM_TUTOR", "1")
    monkeypatch.setattr(lease, "config", lambda: ("key", "ds"))

    @contextmanager
    def open_runtime(*args):
        child = SimpleNamespace(poll=lambda: None)
        server = SimpleNamespace(child=child, closed=False)
        try:
            yield None, None, server, []
        finally:
            server.closed = True

    monkeypatch.setattr(lease, "runtime", open_runtime)
    instance = lease.Pool()
    yield instance
    instance.close()


def park(pool, folder):
    c = command("prepareTask")
    entry = pool.take(folder, c)
    _, _, server, audit = entry.open({}, digest, "send")
    server.allow_quiz = True
    server.required = {"question": "private"}
    audit.append("tool")
    pool.put(entry, c)
    assert (
        not server.active
        and not server.allow_quiz
        and not server.required
        and not audit
    )
    return entry, server


def test_exact_resume(pool, tmp_path):
    entry, server = park(pool, tmp_path)
    with pytest.raises(BlockingIOError):
        lease.Lease(tmp_path, command("evaluate"))
    active = pool.take(tmp_path, command("evaluate"))
    try:
        assert active is entry
        assert active.open({}, digest, "next")[2] is server
        assert server.active and not server.allow_quiz and server.operation == "next"
        with pytest.raises(RuntimeError):
            active.open({"revision": 2}, digest, "stale")
    finally:
        active.close()


@pytest.mark.parametrize(
    "why",
    [
        "attempt",
        "configuration",
        "revoke",
        "expiry",
        "erase",
        "transfer",
        "authority",
        "child",
        "generation",
    ],
)
def test_cold_transition(pool, tmp_path, monkeypatch, why):
    entry, server = park(pool, tmp_path)
    c = command("evaluate")
    if why == "attempt":
        c = command("evaluate", attempt="different")
    if why == "configuration":
        monkeypatch.setattr(lease, "config", lambda: ("changed", "ds"))
    if why in ("erase", "revoke"):
        c = command(why)
    if why == "expiry":
        entry.expires = time.monotonic() - 1
    if why == "transfer":
        (tmp_path / "release").touch()
    if why == "authority":
        entry.authorized = lambda: False
    if why == "child":
        server.child.poll = lambda: 1
    if why == "generation":
        c = command("evaluate", generation=2)
    active = pool.take(tmp_path, c)
    try:
        assert active is not entry and server.closed
    finally:
        active.close()


def test_no_personal_data(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("COURSES_TIMINGS", "1")
    record_usage(
        b'data: {"content":"private","usage":{"cost":0.01,"prompt_tokens":4}}\n\ndata: [DONE]',
        True,
        "private",
    )
    line = capsys.readouterr().out
    assert "private" not in line and "0.01" in line
    folder = tmp_path / "data/memory"
    folder.mkdir(parents=True)
    assert not isolation_failed(tmp_path, "")
    (folder / "unexpected").touch()
    assert isolation_failed(tmp_path, "")


@pytest.mark.skipif(os.getenv("COURSES_LIVE") != "1", reason="local CLI required")
def test_parent_crash_terminates_native(tmp_path):
    source = """
import os,sys
from pathlib import Path
from services.courses.engine.deeptutor.runtime import runtime
with runtime(Path(sys.argv[1])) as (_,_,server,_):
    print(server.child.pid, flush=True)
    os._exit(71)
"""
    env = {**os.environ, "COURSES_TIMINGS": "0"}
    r = subprocess.run(
        [sys.executable, "-c", source, str(tmp_path)],
        env=env,
        stdout=subprocess.PIPE,
        timeout=60,
        check=False,
    )
    assert r.returncode == 71
    pid = int(r.stdout.strip())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    pytest.fail("Orphaned tutor after abrupt worker shutdown")


@pytest.mark.parametrize(
    "name,unsafe", [("mastery_quiz", False), ("other", True), (None, True)]
)
def test_post_grade_tool_policy(name, unsafe):
    from ..engine.deeptutor import Native

    def events():
        yield {"type": "tool_call", "content": name}
        yield {"type": "done", "seq": 9}

    step = {"op": "test"}
    native = Native(None, None, None, step, None, 1)
    native.tail = (events(), time.monotonic())
    native.finish_tail()
    assert bool(step.get("unsafe")) is unsafe
    assert step["done"] and step["seq"] == 9
