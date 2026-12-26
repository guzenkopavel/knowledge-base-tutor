import copy
import json
import os
import subprocess
from types import SimpleNamespace
from uuid import uuid4

import pytest

import matrix_runner as runner
from latency_matrix import actions, decode_action
from coordinator import digest
from matrix_provision import TARIFFS
from ordered_coordinator import register_ordered
from test_live_matrix_provision import synthetic_parent
from matrix_provision import historical_parent
from test_live_matrix import browser


def test_all_registered_actions_pass_environment_guard():
    plan = list(actions(str(uuid4())))
    assert len(plan) == 2016
    for action in plan:
        env = runner.action_environment(action, {})
        assert env["COURSES_ORIGIN"].endswith("19750" if action["metadata"]["version"] == "A" else "19950")


def test_action_environment_runs_real_browser_guards(tmp_path):
    ll = tmp_path.resolve() / ".local/share/persea-tts-pilot/ll5"
    ll.mkdir(parents=True,mode=0o700)
    base = ll / "matrix2"
    (base / "memory").mkdir(parents=True)
    base.chmod(0o700)
    run = str(uuid4())
    rows = list(actions(run))
    pilot, limits = {"synthetic":True}, {}
    parent_sha=synthetic_parent(ll,pilot,limits)
    parent,_,_=historical_parent(ll,parent_sha)
    plan = register_ordered(run, TARIFFS, 6_500_000,parent=parent)
    for name, value in (("plan.json", plan), ("matrix-slots.json", rows),
                        ("matrix-manifest.json", dict(schema=2,parent=parent,limits=limits,baseSha=digest(pilot),
                                                      planSha=plan["sha"], slotsSha=digest(rows)))):
        path = base / name
        path.write_text(json.dumps(value))
        path.chmod(0o600)
    for name, port in (("client-A.json", 19742), ("client.json", 19942)):
        path = base / "memory" / name
        path.write_text(json.dumps({"a": {
            "tenant": "demo", "memory": f"http://127.0.0.1:{port}",
            "agent": "http://127.0.0.1:19944", "operator": "http://127.0.0.1:19945",
        }}))
        path.chmod(0o600)
    examples = {}
    for action in rows:
        meta = action["metadata"]
        examples.setdefault((meta["kind"], meta["version"]), action)
    assert len(examples) == 8
    # Exercise the browser-to-verifier environment with a synthetic attestation.
    # No model is loaded and no private model directory is accessed.
    python_probe = """
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, 'scripts/course-pilot')
import latency_audio as audio
assert os.environ['COURSE_PILOT_ASR'] == 'turbo'
with tempfile.TemporaryDirectory() as tmp:
    audio.TURBO_DIR = Path(tmp).resolve()
    audio._turbo_signatures = lambda: {'synthetic': [1]}
    attestation = audio.TURBO_DIR / 'model-attestation.json'
    attestation.write_text(json.dumps(dict(schema=1, revision=audio.TURBO_REVISION,
        files=audio.TURBO_FILES, signatures=audio._turbo_signatures())))
    attestation.chmod(0o600)
    assert audio.selected_model() == audio.TURBO_DIR
    assert os.environ['HF_HUB_OFFLINE'] == '1'
"""
    for action in examples.values():
        arm = action["metadata"]["version"]
        port = 19749 if arm == "A" else 19949
        trusted = dict(HOME=str(tmp_path), PATH=os.environ["PATH"],
            COURSES_TTS_DIRECTORY=str(base), COURSES_MATRIX_APPROVED="1", COURSES_DIALOGUE_CAMPAIGN="matrix2",
            COURSES_COMPANION_CONFIG=str(base / "memory" / ("client-A.json" if arm == "A" else "client.json")),
            COURSES_DSN=f"postgresql://companion_courses:dummy@127.0.0.1:{port}/companion_courses",
            COURSE_PILOT_TRACE_SALT="a" * 64, COURSES_ORIGIN="untrusted",
            COURSE_PILOT_ASR="base", COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1",
            COURSES_DIAGNOSTIC_APPROVED="1", COURSES_VOICE_SECRET="must-not-propagate")
        env = runner.action_environment(action, trusted)
        assert env["COURSE_PILOT_ASR"] == "turbo"
        assert not {"COURSES_LATENCY_DIAG", "COURSES_TTS_COMPARE",
                    "COURSES_DIAGNOSTIC_APPROVED", "COURSES_VOICE_SECRET"} & env.keys()
        command = ["node", "--import", "tsx", "--input-type=module", "-e",
            "import {verifyLatencyFixture} from './apps/courses-web/tests/live-fixtures.ts';"
            "import {latencyEndpoint} from './apps/courses-web/tests/live-latency.ts';"
            "import {execFileSync} from 'node:child_process';"
            "verifyLatencyFixture(); if (!latencyEndpoint()) throw Error('missing endpoint');"
            f"execFileSync('.venv/bin/python', ['-B', '-c', {json.dumps(python_probe)}]);"]
        result = subprocess.run(command, env=env, cwd=runner.ROOT, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr
        for key, value in (("PILOT_NEW_SUBJECT", str(uuid4())), ("PILOT_VOICE", "invalid"),
                           ("COURSES_ORIGIN", "http://127.0.0.1:1")):
            rejected = subprocess.run(command, env=dict(env, **{key: value}), cwd=runner.ROOT,
                                      capture_output=True, text=True, timeout=30)
            assert rejected.returncode != 0, key
        for key in ("COURSES_ORIGIN", "COURSES_DSN", "COURSES_COMPANION_CONFIG", "PATH"):
            bad = copy.deepcopy(action)
            bad["env"][key] = "injected"
            with pytest.raises(ValueError, match="override"):
                runner.action_environment(bad, trusted)
        bad = copy.deepcopy(action)
        bad["argv"] = ["sh", "-c", "true"]
        with pytest.raises(ValueError, match="override"):
            runner.action_environment(bad, trusted)


def test_journal_round_trip_keeps_evidence_and_never_restarts(tmp_path, monkeypatch):
    base = tmp_path / "matrix2"
    base.mkdir(mode=0o700)
    for arm in ("A","D"):
        path=base/("hindsight-status-"+arm)
        path.touch(mode=0o600)
    monkeypatch.setattr(runner, "LL", tmp_path)
    monkeypatch.setattr(runner, "budget_check", lambda *_: None)
    monkeypatch.setattr(runner, "ledger", lambda *_: {"spent": 1})
    monkeypatch.setattr("matrix_correlation.correlate", lambda *_: "empty")
    action = next(actions(str(uuid4())))
    raw = browser(action)
    raw["trace"] = {"message": "a" * 32, "sameSocket": True, "secret": "discard"}
    raw["acousticReview"] = "b" * 32
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k:
        SimpleNamespace(returncode=0, stdout=json.dumps(raw).encode()))
    options = dict(preflight=lambda *_: None, setup=lambda *_: None)
    runner.execute_action(base, action, {}, **options)
    entry = json.loads((base / "results" / (action["slot"] + ".json")).read_text())
    assert entry["semanticState"] == "empty" and entry["bindingVerified"]
    persisted = json.loads(entry["stdout"])
    assert persisted["acousticReview"] == "b" * 32 and "secret" not in persisted["trace"]
    assert decode_action(action, entry["stdout"], entry["semanticState"])["sameSocket"] is True
    with pytest.raises(FileExistsError):
        runner.execute_action(base, action, {}, **options)
