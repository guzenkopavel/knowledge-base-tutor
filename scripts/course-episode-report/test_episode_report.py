"""Small offline fixtures only. No service, subprocess, or network imports."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import episode_report as report


def write(path, value):
    raw = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True).encode()
    path.write_bytes(raw)
    path.chmod(0o600)
    return hashlib.sha256(raw).hexdigest()


def rewrite(path, fn):
    value = json.loads(path.read_bytes())
    fn(value)
    return write(path, value)


def events():
    result = []
    for step in report.STEPS:
        if step not in report.NON_MESSAGES:
            n = report.COMMITMENTS.get(step)
            result.append(dict(event="evidence", step=step, journal=True, provenance=True,
                               commitments=True, expectedCommitments=n, observedCommitments=n))
        if step in report.VOICES:
            partial = step == "weather_first"
            result.append(dict(event="audio", step=step, audio=dict(sound=True, complete=not partial,
                partial=partial, asr=partial, cursorSamples=8000, queuedSamples=100 if partial else 0,
                sampleRate=16000, firstPcmMs=100)))
        result.append(dict(event="step", step=step, status="confirmed"))
    result.append(dict(event="finish", status="complete"))
    return result


def config(billing, counts, nominal, upper):
    result = dict(run=billing, total=10_000_000, requests=sum(counts.values())+sum(upper.values()), profiles={})
    for route in report.TARIFF:
        p = dict(perRequest=report.TARIFF[route], requests=counts[route]+upper[route],
                 microUsd=nominal[route]+upper[route]*report.TARIFF[route])
        if route in "GXF":
            result["profiles"][route] = p
        else:
            result[route] = p
    result["profiles"]["X"].update(tariff="dec24-xai-15", maxBytes=1024)
    return result


def arm_config(base, folder, billing, counts, nominal, seal_sha):
    write(folder / "plan.json", (base / "plan.json").read_bytes())
    write(folder / "manifest-setup.json", (base / "manifest-setup.json").read_bytes())
    cfg_sha = write(folder / "pilot.json", config(billing, counts, nominal, report.UPPER))
    plan_sha = hashlib.sha256((base / "plan.json").read_bytes()).hexdigest()
    write(folder / "seal.json", dict(config={"plan.json": plan_sha}, parentSeal=seal_sha, pilotSha=cfg_sha))


@pytest.fixture
def fixture(tmp_path):
    root = tmp_path.resolve()
    base, a, d, tree = (root / n for n in ("base", "arm-a", "arm-d", "source"))
    for p in (base, a, d, tree):
        p.mkdir(mode=0o700)
    stimulus = tuple(("personal", "synthetic") for _ in report.STEPS)
    write(tree / "episode_at03.py", ("STEPS = " + repr(stimulus) + "\n").encode())
    tree_sha = report.source_tree(tree)
    source = root / "source.json"
    source_sha = write(source, dict(baseApproval="a"*64, episodeTree=tree_sha, stageSha="b"*64,
        predecessor={}, reviewer="Astra", verdict="approved"))
    run, billing = "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
    slots, voices = report.allocation(run)
    baseline = dict(last=0, through=0, spent=0, counts=dict.fromkeys(report.TARIFF, 0))
    scenario = dict(version="at03-episode1", steps=list(report.STEPS), stimulusSha=report.digest(stimulus),
                    profiles=list("GXFL"), automaticRetries=0, correction=["viola", "guitar"], withdrawal=["guitar"])
    source_info = dict(episode=json.loads(source.read_bytes()))
    nominal = dict.fromkeys(report.TARIFF, 0)
    plan = dict(run=run, slots=slots, voices=voices, armUpper=report.UPPER,
        upper={k: 2*v for k, v in report.UPPER.items()}, tariffs=report.TARIFF, total=10_000_000,
        voiceCaps={arm: {p: dict(requests=3, microUsd=3*report.TARIFF[p]) for p in "GXF"} for arm in "AD"},
        campaign="at03-episode1", sourceApproval=source_sha, source=source_info,
        baseline=baseline, nominal=nominal, predecessor={}, scenario=scenario)
    plan["genesis"] = report.digest(dict(version="at03-episode1", source=source_info, predecessor={},
        baseline=baseline, nominal=nominal, scenario=scenario, approval=source_sha, armUpper=report.UPPER,
        tariffs=report.TARIFF, total=10_000_000))
    plan["sha"] = report.digest(plan)
    plan_sha = write(base / "plan.json", plan)
    pilot_sha = write(base / "pilot.json", config(billing, dict.fromkeys(report.TARIFF, 0), nominal,
                                                  {k: 2*v for k, v in report.UPPER.items()}))
    manifest_sha = write(base / "manifest-setup.json", dict(synthetic=True))
    seal = dict(protocol=plan_sha, config={"plan.json": plan_sha, "pilot.json": pilot_sha,
        "manifest-setup.json": manifest_sha}, source="c"*64, baseline="d"*64,
        learningEngine="e"*64, deepTutorSource="f"*64)
    seal_sha = write(base / "seal.json", seal)
    arm_config(base, a, billing, dict.fromkeys(report.TARIFF, 0), nominal, seal_sha)
    ledger = root / "ledger.sqlite"
    with sqlite3.connect(ledger) as db:
        db.executescript("""
          CREATE TABLE dispatch(run TEXT,slot TEXT,ordinal INTEGER,route TEXT,state TEXT,
              reserve INTEGER,actual INTEGER,status INTEGER);
          CREATE TABLE synthesis(run TEXT,slot TEXT,ordinal INTEGER,outcome TEXT,samples INTEGER);
          CREATE TABLE memory_receipt(run TEXT,slot TEXT,ordinal INTEGER,nano INTEGER);
          CREATE TABLE billing_window(seq INTEGER,through_id INTEGER,router_micro INTEGER,xai_bound INTEGER);
          INSERT INTO billing_window VALUES(1,0,0,0);
          INSERT INTO billing_window VALUES(2,3,120000,15360);
        """)
        for i, route in enumerate("GXF"):
            slot = voices["A"]["slots"][i*6]
            db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?)",
                       (billing, slot, 0, route, "unknown", report.TARIFF[route], None, 200))
            db.execute("INSERT INTO synthesis VALUES(?,?,?,?,?)", (billing, slot, 0, "ok", 16000))
    ledger.chmod(0o600)
    for folder in (base, a, d):
        (folder / "cost.sqlite").symlink_to(ledger)
    write(base / "run.start", b"123\n")
    write(base / (slots[0]["slot"] + ".start"), b"123\n")
    write(base / "A.started.json", dict(status="started", arm="A"))
    write(base / "arm-A.boundary.json", dict(arm="A", after=0, run=billing, planSha=plan["sha"]))
    ev = events()
    write(a / "episode-browser.progress.jsonl", b"".join(json.dumps(e).encode()+b"\n" for e in ev))
    for i in (0, 6, 12, 18, 19, 20, 21, 22):
        write(a / ("voice-slot-" + voices["A"]["slots"][i] + ".used"), b"")
    result = dict(status="complete", results=[dict(step=s, status="confirmed") for s in report.STEPS])
    write(base / "A.browser.json", dict(result=result, progress=ev))
    write(base / "A.result.json", dict(arm="A", evidence=result, background={}))
    counts = {k: int(k in "GXF") for k in report.TARIFF}
    write(base / "A.accounting.json", dict(counts=counts, spent=135360, through=3, last=3))
    return (base, a, d, ledger, source, source_sha, seal_sha, tree_sha, tree)


def test_complete_is_reported_not_acceptance(fixture):
    r = report.report(*fixture)
    a, d = r["arms"]
    assert a["state"] == "reported_complete" and d["state"] == "not_started"
    assert r["stepCounts"]["A"] == {"confirmed": 23}
    assert r["acceptance"] == "unproven" and a["reconciled"]
    assert a["finance"]["counts"] == {"G": 1, "X": 1, "F": 1}
    assert a["routerAccountDeltaMicroUsd"] == 120000 and a["xaiBoundDeltaMicroUsd"] == 15360
    assert a["steps"][10]["playedMs"] == 500
    for text in (json.dumps(r), report.markdown(r)):
        assert str(fixture[0]) not in text
        assert "00000000-0000-4000" not in text


@pytest.mark.parametrize("index", [5, 6, 7])
def test_independent_pins_required(fixture, index):
    args = list(fixture)
    args[index] = "0"*64
    with pytest.raises(ValueError):
        report.report(*args)


def test_source_drift(fixture):
    write(fixture[8] / "episode_at03.py", b"# changed\n")
    with pytest.raises(ValueError):
        report.report(*fixture)


def test_missing_synthesis_not_accepted(fixture):
    with sqlite3.connect(fixture[3]) as db:
        db.execute("DELETE FROM synthesis")
    r = report.report(*fixture)
    assert r["arms"][0]["state"] == "unproven"
    assert r["arms"][0]["finance"]["anomalies"]["synthesisUnproven"] == 3


def test_wrong_voice_binding(fixture):
    with sqlite3.connect(fixture[3]) as db:
        db.execute("UPDATE dispatch SET slot='unbound' WHERE route='G'")
    r = report.report(*fixture)
    assert r["arms"][0]["state"] == "unproven"
    assert r["arms"][0]["finance"]["anomalies"]["unboundVoice"] == 1


def test_reordered_and_missing_commitments():
    ev = events()
    ev[0], ev[1] = ev[1], ev[0]
    with pytest.raises(ValueError):
        report.parse_progress(ev)
    ev = events()
    row = next(r for r in ev if r.get("event") == "evidence" and r["step"] == "weather_first")
    row["expectedCommitments"] = row["observedCommitments"] = None
    with pytest.raises(ValueError):
        report.parse_progress(ev)


def test_partial_audio_cannot_leak_or_pass():
    ev = events()
    i = next(i for i, row in enumerate(ev) if row.get("event") == "audio" and row["step"] == "weather_first")
    ev[i]["audio"]["firstPcmMs"] = "private text"
    with pytest.raises(ValueError):
        report.parse_progress(ev[:i+1])
    ev = events()
    ev[i]["audio"].update(partial=False, complete=True, asr=False, queuedSamples=0)
    with pytest.raises(ValueError):
        report.parse_progress(ev)
    ev[i+1]["status"] = "unproven"
    rows, finish = report.parse_progress(ev[:i+2])
    assert rows[10]["status"] == "unproven" and finish is None


def test_truncated_and_missing_progress(fixture):
    path = fixture[1] / "episode-browser.progress.jsonl"
    write(path, b'{"event":')
    with pytest.raises(ValueError):
        report.report(*fixture)


def test_accounting_mismatch(fixture):
    rewrite(fixture[0] / "A.accounting.json", lambda x: x.update(spent=1))
    with pytest.raises(ValueError):
        report.report(*fixture)


def test_quarantine_keeps_original_outcomes(fixture):
    write(fixture[0] / "quarantine.start", b"123\n")
    r = report.report(*fixture)
    assert r["quarantined"] and r["acceptance"] == "unproven"
    assert r["arms"][0]["state"] == "reported_complete"


def test_claim_only_is_not_not_started(fixture):
    write(fixture[0] / "D.approved.start", b"123\n")
    with pytest.raises(OSError):
        report.report(*fixture)  # continuation evidence is missing


def test_unrecognized_and_late_voice_not_charged_to_next_arm(fixture):
    plan = json.loads((fixture[0] / "plan.json").read_bytes())
    with sqlite3.connect(fixture[3]) as db:
        db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?)",
                   (plan["run"], plan["voices"]["A"]["slots"][0], 1, "G", "unknown", 120000, None, 200))
    r = report.report(*fixture)
    assert r["lateVoiceDispatches"] == 1 and r["acceptance"] == "unproven"


def test_contract_is_internally_consistent():
    steps = set(report.STEPS)
    assert len(steps) == len(report.STEPS) == 23
    assert report.NON_MESSAGES <= steps
    assert set(report.VOICES) <= steps - report.NON_MESSAGES
    assert set(report.COMMITMENTS) <= steps - report.NON_MESSAGES
    assert report.FACTS <= steps - report.NON_MESSAGES


def test_stopped_projection_omits_values_and_keeps_provenance_separate():
    from inspect_stopped import projection_summary

    def project(*args):
        return dict(facts=[{"value": "альт", "source": "private-id"}], history=["private-text"],
                    commitments=[dict(promised=1, fulfilled=0, evidence=[])])

    def reject(*args, **kwargs):
        raise ValueError("private-error")

    result = projection_summary([1, 2, 3, 4], project, reject, None, "private-subject", 4)
    assert result["provenance"] == "unproven"
    assert result["instrumentFactCounts"] == {"violin": 0, "viola": 1, "guitar": 0}
    assert result["commitments"] == [dict(promised=1, fulfilled=0, evidenceCount=0)]
    assert "private" not in json.dumps(result)


def test_stopped_inspection_rejects_wrong_pin_before_connect(fixture):
    from inspect_stopped import inspect

    with pytest.raises(ValueError):
        inspect(fixture[0], fixture[-1], "0" * 64)


def test_active_prefix_is_unknown():
    rows, finish = report.parse_progress([], running=True)
    assert rows[0]["status"] == "unknown" and rows[1]["status"] == "not_started" and finish is None
    rows, finish = report.parse_progress(events()[:2], running=True)
    assert rows[0]["status"] == "confirmed" and rows[1]["status"] == "unknown"


def test_second_arm_requires_bound_continuation(fixture):
    base, a, d, ledger, _, _, seal_sha, _, _ = fixture
    plan = json.loads((base / "plan.json").read_bytes())
    billing = json.loads((base / "pilot.json").read_bytes())["run"]
    counts = {k: int(k in "GXF") for k in report.TARIFF}
    snapshot = dict(counts=counts, spent=135360, through=3, last=3)
    file_sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    ready = dict(planSha=plan["sha"], sealSha=seal_sha, resultSha=file_sha(base / "A.result.json"),
                 accountingSha=file_sha(base / "A.accounting.json"), snapshot=snapshot)
    write(base / "D.ready.json", ready)
    write(base / "D.approved.start", b"123\n")
    write(base / (plan["slots"][1]["slot"] + ".start"), b"123\n")
    write(base / "D.started.json", dict(status="started", arm="D"))
    write(base / "arm-D.boundary.json", dict(arm="D", after=3, run=billing, planSha=plan["sha"]))
    nominal = {r: counts[r]*report.TARIFF[r] for r in report.TARIFF}
    arm_config(base, d, billing, counts, nominal, seal_sha)
    write(d / "episode-browser.progress.jsonl", (a / "episode-browser.progress.jsonl").read_bytes())
    for i in (0, 6, 12, 18, 19, 20, 21, 22):
        write(d / ("voice-slot-" + plan["voices"]["D"]["slots"][i] + ".used"), b"")
    for name in ("D.browser.json", "D.result.json"):
        value = json.loads((base / name.replace("D.", "A.")).read_bytes())
        if name == "D.result.json":
            value["arm"] = "D"
        write(base / name, value)
    with sqlite3.connect(ledger) as db:
        for i, route in enumerate("GXF"):
            slot = plan["voices"]["D"]["slots"][i*6]
            db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?)",
                       (billing, slot, 0, route, "unknown", report.TARIFF[route], None, 200))
            db.execute("INSERT INTO synthesis VALUES(?,?,?,?,?)", (billing, slot, 0, "ok", 16000))
        db.execute("INSERT INTO billing_window VALUES(3,6,240000,30720)")
    write(base / "D.accounting.json", dict(counts={k: 2*v for k, v in counts.items()},
                                           spent=270720, through=6, last=6))
    result = report.report(*fixture)
    assert [r["state"] for r in result["arms"]] == ["reported_complete", "reported_complete"]
    assert result["arms"][1]["routerAccountDeltaMicroUsd"] == 120000
    rewrite(base / "D.ready.json", lambda x: x.update(accountingSha="0"*64))
    with pytest.raises(ValueError):
        report.report(*fixture)
