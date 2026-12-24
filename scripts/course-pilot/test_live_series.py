"""No running pilot or external credentials. Synthetic journal and failure tests."""

import importlib.util
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "live_series", Path(__file__).with_name("live-series.py")
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def ok(meta):
    return {
        **meta,
        "outcome": "ok",
        "marks": {"speechEnd": 10},
        "gaps": [],
        "token": "do not persist",
    }


def fake(engine, job, lock, emit):
    for meta in runner.metadata(engine, job):
        emit(ok(meta))
    return 0


def test_formal_schedule(tmp_path):
    with closing(sqlite3.connect(tmp_path / "journal.sqlite")) as db:
        runner.bind(db, {"pilot": "fixed"})
        for engine in runner.ENGINES:
            for job in runner.schedule(engine):
                assert runner.execute(db, engine, job, "hash", 1, fake) == 0
        assert runner.export(db, tmp_path) == {
            "warm": 648,
            "warmup": 18,
            "receipts": 666,
        }
        assert "do not persist" not in (tmp_path / "warm.jsonl").read_text()
        assert "do not persist" not in (
            tmp_path / "journal.sqlite"
        ).read_bytes().decode(errors="ignore")
    rows = [
        json.loads(line) for line in (tmp_path / "warm.jsonl").read_text().splitlines()
    ]
    groups = Counter(
        (r["version"], r["engine"], r["kind"], r["mode"], r.get("phase")) for r in rows
    )
    assert len(groups) == 18 and set(groups.values()) == {36}
    assert [r["version"] for r in rows[:24]] == ["base"] * 6 + ["candidate"] * 12 + [
        "base"
    ] * 6
    assert [r["run"] for r in rows[:12]] == list(range(1, 7)) * 2
    receipt = json.loads((tmp_path / "receipts.jsonl").read_text().splitlines()[0])
    assert receipt["started"] <= receipt["received"] <= receipt["finished"]
    assert receipt["exit"] == 0


def test_identity_lock_and_no_overwrite(tmp_path):
    lockfile = tmp_path / "lock"
    with (
        runner.locked(lockfile),
        pytest.raises(BlockingIOError),
        runner.locked(lockfile),
    ):
        pytest.fail()
    with closing(sqlite3.connect(tmp_path / "journal.sqlite")) as db:
        runner.bind(db, {"pilot": "fixed"})
        with pytest.raises(RuntimeError, match="identity"):
            runner.bind(db, {"pilot": "changed"})


def test_interrupted_pair_and_process_crash(tmp_path):
    job = ("auto", "base", 1, 2)
    engine = "reference"

    def interrupted(engine, job, lock, emit):
        emit(ok(next(runner.metadata(engine, job))))
        return 9

    with closing(sqlite3.connect(tmp_path / "journal.sqlite")) as db:
        runner.bind(db, {})
        assert runner.execute(db, engine, job, "hash", 1, interrupted) == 9
        assert runner.execute(db, engine, job, "hash", 1, fake) is None
        db.execute("UPDATE trials SET finish=NULL,code=NULL")
        db.execute("DELETE FROM observations WHERE slot=1")
        db.commit()
        runner.recover(db)
        assert runner.execute(db, engine, job, "hash", 1, fake) is None
        runner.export(db, tmp_path)
        assert db.execute("SELECT code FROM trials").fetchone() == (-999,)
        assert [
            json.loads(line)["outcome"]
            for line in (tmp_path / "warm.jsonl").read_text().splitlines()
        ] == ["ok", "lost"]


def test_guard_and_manifest(monkeypatch, tmp_path):
    home = tmp_path / "candidate"
    home.mkdir()
    monkeypatch.setattr(runner, "HOME", tmp_path)
    monkeypatch.setenv("OPENROUTER_API_KEY", "do not pass")
    monkeypatch.setenv("LIVE_PHASE", "wrong")
    cfg = home / "local.env"
    cfg.write_text(
        "export COURSES_DSN='postgresql://127.0.0.1:18749/companion_courses'\n"
    )
    with pytest.raises(RuntimeError):
        runner.environment("candidate", "reference")
    cfg.write_text(cfg.read_text().replace("18749", "18849"))
    env = runner.environment("candidate", "reference")
    assert not {"OPENROUTER_API_KEY", "LIVE_PHASE"} & env.keys()
    meta = next(runner.metadata("reference", ("auto", "candidate", 1, 2)))
    with pytest.raises(RuntimeError):
        runner.sanitize(dict(ok(meta), run=2), meta)
    with pytest.raises(RuntimeError):
        runner.sanitize(dict(ok(meta), marks={"token": 123}), meta)
    assert (
        runner.sanitize(dict(ok(meta), outcome="denied"), meta)["outcome"] == "denied"
    )


def test_ready_requires_matching_engine_and_processes(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "HOME", tmp_path)
    (tmp_path / "base").mkdir()
    (tmp_path / "base/launch.json").write_text(
        json.dumps({"engine": "reference", "pids": [1, 2, 3, 4, 5, 6]})
    )
    with pytest.raises(RuntimeError, match="engine"):
        runner.launch("base", "deeptutor")

    def missing(pid, signal):
        raise ProcessLookupError

    monkeypatch.setattr(runner.os, "kill", missing)
    with pytest.raises(ProcessLookupError):
        runner.launch("base", "reference")


def test_fixed_second_chat_block():
    jobs = list(runner.schedule("reference", True))
    assert sum(job[3] for job in jobs if job[2]) == 648
    for version in runner.VERSIONS:
        for kind in ("personal", "role"):
            starts = [job[2] for job in jobs if job[:2] == (kind, version)]
            assert starts == list(range(73))
    assert list(runner.schedule("deeptutor", True)) == list(
        runner.schedule("deeptutor")
    )


def test_host_gate_is_symmetric():
    good = [0.2] * 100
    assert runner.normal_load(40, [good, good])
    assert not runner.normal_load(39, [good, good])
    for slow in ([0.6] * 100, [0.1] * 94 + [2] * 6, []):
        assert not runner.normal_load(50, [slow, good])
        assert not runner.normal_load(50, [good, slow])


def test_sustained_load_and_monitor_timeout(monkeypatch):
    def timeout(*args, **kwargs):
        raise runner.subprocess.TimeoutExpired("top", 15)

    monkeypatch.setattr(runner.subprocess, "check_output", timeout)
    assert runner.idle_capacity(8, 12) is None
    monkeypatch.setattr(
        runner.subprocess, "check_output", lambda *a, **kw: "7% idle\n82.5% idle"
    )
    assert runner.idle_capacity(13, 12) is None
    assert runner.idle_capacity(12, 12) == 82.5
