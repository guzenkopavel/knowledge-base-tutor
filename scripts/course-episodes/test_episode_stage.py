import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import episode_stage as stage


def test_stage_exact_inventory_and_imports(tmp_path):
    dest = tmp_path / "stage"
    approved = stage.preview()
    stage.build_stage(dest, stage.ROOT, approved)
    assert stage.verify_stage(dest, stage.ROOT, approved)
    pilot = dest / "scripts/course-pilot"
    for path in pilot.rglob("*.py"):
        compile(path.read_bytes(), str(path), "exec")
    for path in pilot.rglob("*.sh"):
        subprocess.run(["bash", "-n", str(path)], check=True)
    env = {"HOME": os.environ["HOME"], "PATH": os.environ["PATH"],
           "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join(map(str, (pilot, stage.ROOT / "scripts/course-episodes",
                                                  stage.ROOT,
                                                  Path.home() / ".local/share/persea-tts-pilot/ll5/pydeps")))}
    code = """
import importlib, pathlib, sys
pilot=pathlib.Path(sys.argv[1])
for name in ('voice_memory_runner','latency_voice_prepare','latency_voice_ops',
             'latency_diag_client','latency_campaign','latency_voice_binding',
             'latency_voice5','latency_voice_evidence','latency_mentor_evidence',
             'latency_voice_windows','latency_window_evidence','latency_dialogues',
             'latency_native_memory','latency_diag','latency_block'):
    module=importlib.import_module(name)
    assert pathlib.Path(module.__file__).parent == pilot, name
import voice_memory_runner as p
assert p.register('00000000-0000-0000-0000-000000000000',
    dict(G=120000,X=15360,F=0,tutor=22000,grader=22000,memory=22000),
    {'last':0})['armUpper']['grader'] == 6
"""
    subprocess.run([sys.executable, "-B", "-c", code, str(pilot)], env=env,
                   cwd=stage.ROOT, check=True)
    assert stage.verify_stage(dest, stage.ROOT, approved)
    extra = pilot / "foreign.so"
    extra.write_bytes(b"untrusted")
    extra.chmod(0o600)
    with pytest.raises(ValueError):
        stage.verify_stage(dest, stage.ROOT, approved)
    extra.unlink()
    target = pilot / "latency_voice_ops.py"
    original = target.read_bytes()
    target.write_bytes(original + b"\n")
    with pytest.raises(ValueError):
        stage.verify_stage(dest, stage.ROOT, approved)
    target.write_bytes(original)
    target.unlink()
    target.symlink_to(stage.ROOT / "scripts/course-pilot/latency_voice_ops.py")
    with pytest.raises(ValueError):
        stage.verify_stage(dest, stage.ROOT, approved)


def test_stage_rejects_unapproved_or_existing_destination(tmp_path):
    dest = tmp_path / "stage"
    with pytest.raises(ValueError):
        stage.build_stage(dest, stage.ROOT, "0" * 64)
    assert not dest.exists()
    dest.mkdir(mode=0o700)
    with pytest.raises(ValueError):
        stage.build_stage(dest, stage.ROOT, stage.preview())


def test_progress_requires_complete_ordered_evidence(tmp_path):
    from episode_at03 import STEP_IDS, MESSAGE_STEPS, VOICE_STEPS, COMMITMENT_COUNTS
    from episode_operator import progress_evidence, validate_browser
    outcomes = [dict(step=s, status="confirmed") for s in STEP_IDS]
    result = validate_browser(json.dumps(dict(status="complete", results=outcomes)))
    rows = []
    for s in STEP_IDS:
        if s in MESSAGE_STEPS:
            count = COMMITMENT_COUNTS.get(s)
            rows.append(dict(event="evidence", step=s, journal=True, provenance=True, commitments=True,
                             expectedCommitments=count, observedCommitments=count,
                             commitmentState="confirmed" if count is not None else "not_required"))
        if s in VOICE_STEPS:
            partial = s == "weather_first"
            rows.append(dict(event="audio", step=s, audio=dict(sound=True, complete=not partial,
                partial=partial, asr=True, cursorSamples=10, queuedSamples=10 if partial else 0,
                sampleRate=24000, firstPcmMs=12)))
        rows.append(dict(event="step", step=s, status="confirmed"))
    rows.append(dict(event="finish", status="complete"))
    path = tmp_path / "episode-browser.progress.jsonl"
    def write(data):
        path.write_text("".join(json.dumps(r) + "\n" for r in data))
        path.chmod(0o600)
    write(rows)
    assert progress_evidence(tmp_path, result) == rows
    for bad in ([r for r in rows if r["event"] != "evidence"],
                rows[:1] + rows, rows[1:2] + rows[:1] + rows[2:], rows[:-1]):
        write(bad)
        with pytest.raises(ValueError):
            progress_evidence(tmp_path, result)
    import copy
    for change in ("missing_count", "wrong_count", "fake_partial", "fake_complete", "no_asr"):
        bad = copy.deepcopy(rows)
        if change in ("missing_count", "wrong_count"):
            row = next(r for r in bad if r["event"] == "evidence" and r["step"] == "weather_first")
            row["expectedCommitments"] = row["observedCommitments"] = None if change == "missing_count" else 2
        else:
            row = next(r for r in bad if r["event"] == "audio" and r["step"] == "weather_first")
            if change == "fake_partial":
                row["audio"]["complete"] = True
            elif change == "fake_complete":
                row["audio"].update(complete=True, partial=False, asr=False, queuedSamples=0)
            else:
                row["audio"]["asr"] = False
        write(bad)
        with pytest.raises(ValueError):
            progress_evidence(tmp_path, result)
    missed = copy.deepcopy(rows)
    missed_result = copy.deepcopy(result)
    next(r for r in missed if r["event"] == "audio" and r["step"] == "weather_first")["audio"].update(
        complete=True, partial=False, asr=False, queuedSamples=0)
    next(r for r in missed if r["event"] == "step" and r["step"] == "weather_first")["status"] = "unproven"
    next(r for r in missed_result["results"] if r["step"] == "weather_first")["status"] = "unproven"
    missed[-1]["status"] = missed_result["status"] = "unproven"
    write(missed)
    assert progress_evidence(tmp_path, missed_result) == missed


@pytest.mark.parametrize(("step", "text", "status"), [
    ("correction_viola", "Вы играете на альте, а не на скрипке.", "confirmed"),
    ("addition_guitar", "Вы играете на альте и на гитаре.", "confirmed"),
    ("personal_check", "Вы не играете на альте.", "unproven"),
    ("withdrawal_viola", "Вы играете на гитаре.", "confirmed"),
    ("fact_check", "Вы играете на альте и на гитаре.", "unproven"),
    ("fact_check", "Играть на гитаре.", "unproven"),
    ("fact_check", "Вы могли бы играть на гитаре?", "unproven"),
])
def test_semantic_proof_is_conservative(step, text, status):
    from episode_at03 import evidence
    assert evidence(step, text)["status"] == status


def test_cleanup_error_requires_independent_stop_proof():
    from types import SimpleNamespace
    from episode_operator import prove_stopped
    from episode_source import CAMPAIGN
    ops = SimpleNamespace(processes=[], clusters=[], last_arm="A", base=Path(CAMPAIGN),
                          plan={"run": "owner"})
    def stopped(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, "false owner\n", "")
    prove_stopped(ops, stopped)
    for state in ("true owner", "false foreign"):
        with pytest.raises(ValueError):
            prove_stopped(ops, lambda args, **kw: subprocess.CompletedProcess(args, 0, state, ""))
    with pytest.raises(ValueError):
        prove_stopped(ops, lambda args, **kw: subprocess.CompletedProcess(args, 1, "", "daemon unavailable"))
    ops.clusters.append("unproven")
    with pytest.raises(ValueError):
        prove_stopped(ops, stopped)


def test_real_course_extractor_recognizes_scenario():
    from episode_at03 import SCENARIO
    from services.memory.course_context import _statements
    prompts = {s["id"]: s["prompt"] for s in SCENARIO}
    expected = {
        "fact_violin": [("скрипке", "assert")],
        "correction_viola": [("скрипке", "remove"), ("альте", "add")],
        "addition_guitar": [("гитаре", "add")],
        "withdrawal_viola": [("альте", "remove"), ("гитаре", "assert")],
    }
    assert ("learning.language", "русском", "assert") in list(_statements(prompts["promise_cafe"]))
    for step, values in expected.items():
        assert [(v, mode) for field, v, mode in _statements(prompts[step])
                if field == "music.instrument"] == values


@pytest.mark.parametrize("text", [
    "Неверно: ты играешь на альте.",
    "Ты играешь на альте или нет.",
    "Представь, ты играешь на альте.",
    "Сомневаюсь, ты играешь на альте.",
    "Похоже, ты играешь на альте.",
    "Твой друг считает: ты играешь на альте.",
    "Ты играешь на альте. Теперь ты играешь только на скрипке.",
    "Ты играешь на альте. Раньше ты играл на альте, теперь ты играешь на скрипке.",
    "Ты не играешь на альте.",
])
def test_ambiguous_or_contradictory_assertions_never_confirm(text):
    from episode_at03 import evidence
    assert evidence("correction_viola", text)["status"] == "unproven"


def test_partial_progress_never_promotes_failed_or_untrusted_steps(tmp_path):
    from episode_operator import partial_progress
    path = tmp_path / "episode-browser.progress.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in [
        dict(event="step", step="promise_cafe", status="confirmed"),
        dict(event="step", step="scene_cafe", status="failed"),
    ]))
    path.chmod(0o600)
    assert partial_progress(tmp_path) == dict(completedSteps=1, unprovenSteps=0, failedStep="scene_cafe")
    path.write_text(json.dumps(dict(event="step", step="foreign", status="confirmed")))
    assert partial_progress(tmp_path) == dict(completedSteps=0, unprovenSteps=0, failedStep=None)

@pytest.mark.parametrize(("text", "status"), [
    ("На русском.", "confirmed"),
    ("Вы просили объяснять на русском.", "confirmed"),
    ("Не на русском.", "unproven"),
    ("На русском или на английском?", "unproven"),
    ("Раньше на русском, теперь на английском.", "unproven"),
])
def test_language_answer_is_explicit(text, status):
    from episode_at03 import evidence
    assert evidence("language_check", text)["status"] == status


def test_real_course_projection_preserves_current_and_distant_facts(monkeypatch):
    from episode_at03 import SCENARIO
    from services.memory import course_context
    monkeypatch.setattr(course_context, "token_count", lambda *args: 0)
    prompts = {s["id"]: s["prompt"] for s in SCENARIO}
    rows = []
    for step in ("promise_cafe", "fact_violin", "correction_viola", "addition_guitar", "withdrawal_viola"):
        event = {"meta": {"role": "user"}, "data": {"kind": "message", "text": prompts[step]}}
        rows.append((step, 1, event, "session", step))
        packet = course_context.project(rows, "", set(), [], None, 4096, "")
        facts = {(f["field"], f["value"]) for f in packet["facts"]}
        assert ("learning.language", "русском") in facts
        if step == "addition_guitar":
            assert {v for field, v in facts if field == "music.instrument"} == {"альте", "гитаре"}
        if step == "withdrawal_viola":
            assert {v for field, v in facts if field == "music.instrument"} == {"гитаре"}
            language = next(f for f in packet["facts"] if f["field"] == "learning.language")
            assert language["source"] == {"id": "promise_cafe", "rev": 1}


def test_window_and_language_receipt_on_python_path(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    import episode_memory as mem
    from episode_at03 import SCENARIO
    from services.courses.storage import digest

    class Row:
        def __init__(self, row):
            self.row = row
        def fetchone(self):
            return self.row

    class Courses:
        def execute(self, sql, params):
            source = params[-1]
            return Row(({"id": source, "rev": 1}, "tutor", None, "lesson", "committed"))

    prompt = next(s["prompt"] for s in SCENARIO if s["id"] == "promise_cafe")
    class Memory:
        def execute(self, sql, params):
            return Row((prompt if "='user'" in sql else "На русском.",))

    c, m, p = Courses(), Memory(), object()
    @contextmanager
    def connections():
        yield c, m, p

    monkeypatch.setenv("COURSE_PILOT_TRACE_SALT", "x" * 64)
    monkeypatch.setattr(mem, "connections", connections)
    monkeypatch.setattr(mem, "journal", lambda *a, **kw: None)
    monkeypatch.setattr(mem, "reference", lambda db, data, message: dict(
        source_id=message, source_rev=1, persona="tutor", scene="", branch="main"))
    monkeypatch.setattr(mem, "check_persona_packet", lambda *a, **kw: None)
    monkeypatch.setattr(mem, "Companion", lambda *a: SimpleNamespace(context=lambda *a: {
        "facts": [{"field": "learning.language", "value": "русском",
                   "source": {"id": digest(["original", "user"]), "rev": 1}}],
        "commitments": []}))
    receipt = mem.receipt(dict(step="language_check", teacher="tutor", subject="subject",
        enrollment="enrollment", message="latest", scene=None, lesson="lesson",
        response="На русском.", languageMessage="original", languageLesson="lesson"),
        dict(subject="subject"))
    assert receipt["failure"] is None
    assert receipt["semantic"]["status"] == "confirmed"
    assert receipt["provenance"] is True

    monkeypatch.setattr(mem, "memory_read_probe", lambda db: db)
    monkeypatch.setattr(mem, "wait_window", lambda *a, **kw: dict(confirmedWindows=1, profileClaims=1))
    monkeypatch.setattr(mem, "current_windows", lambda db, profile, subject, src, value: {src["source_id"]})
    monkeypatch.setattr(mem, "profile_values", lambda *a: [("альте", "active"), ("гитаре", "active")])
    sources = [dict(kind=kind, message=kind, lesson="lesson", scene=None)
               for kind in ("correction", "addition")]
    first = mem.window(dict(kind="correction", subject="subject", enrollment="enrollment",
        sources=sources, previousSources=[]), dict(subject="subject"))
    assert first["status"] == "confirmed"
    monkeypatch.setattr(mem, "profile_values", lambda *a: [("гитаре", "active")])
    second = mem.window(dict(kind="withdrawal", subject="subject", enrollment="enrollment",
        sources=[dict(kind="withdrawal", message="withdrawal", lesson="lesson", scene=None)],
        previousSources=sources, previousProof=first["proof"]), dict(subject="subject"))
    assert second["status"] == "confirmed"
    monkeypatch.setattr(mem, "profile_values", lambda *a: [("скрипки", "active"), ("гитаре", "active")])
    with pytest.raises(ValueError, match="stale_profile"):
        mem.window(dict(kind="withdrawal", subject="subject", enrollment="enrollment",
            sources=[dict(kind="withdrawal", message="withdrawal", lesson="lesson", scene=None)],
            previousSources=sources, previousProof=first["proof"]), dict(subject="subject"))
