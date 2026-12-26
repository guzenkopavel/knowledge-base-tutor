"""Offline synthetic evidence only. No operator, browser, or provider imports."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import load_report as report


def write(path, value):
    raw = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True).encode()
    path.write_bytes(raw)
    path.chmod(0o600)
    return hashlib.sha256(raw).hexdigest()


def snap(last=0, spent=0, through=0, g=0):
    return dict(last=last, spent=spent, through=through,
                counts={r: g if r == "G" else 0 for r in report.ROUTES})


@pytest.fixture
def evidence(tmp_path):
    base = tmp_path / "load1"
    base.mkdir(mode=0o700)
    ledger = tmp_path / "cost.sqlite"
    with sqlite3.connect(ledger) as db:
        db.executescript("""
        CREATE TABLE dispatch(run TEXT,slot TEXT,ordinal INTEGER,route TEXT,tariff TEXT,
          state TEXT,reserve INTEGER,actual INTEGER,bytes INTEGER,status INTEGER);
        CREATE TABLE memory_receipt(run TEXT,slot TEXT,ordinal INTEGER,nano INTEGER);
        CREATE TABLE billing_window(seq INTEGER,through_id INTEGER,router_micro INTEGER,xai_bound INTEGER);
        INSERT INTO billing_window VALUES(1,0,0,0);
        """)
    ledger.chmod(0o600)
    opening = tmp_path / "opening"
    opening_sha = write(opening, b"synthetic opening")
    run = "00000000-0000-4000-8000-000000000001"
    billing = "00000000-0000-4000-8000-000000000002"
    rows = report.schedule(run)
    sources = dict.fromkeys(("baseline", "baselineDependency", "candidate", "dependencies", "operator"), "a" * 64)
    sources["platform"] = "test"
    plan_sha = write(base / "plan.json", dict(run=run, baseline=snap(), openingSha=opening_sha,
                                              rows=rows, sources=sources))
    group = base / "group-0"
    group.mkdir(mode=0o700)
    (group / "cost.sqlite").symlink_to(ledger)
    cfg = dict(fishVoice="synthetic", googleRoute="synthetic", run=billing, total=10_000_000,
               requests=1, profiles={"G": dict(perRequest=120000, requests=1, microUsd=120000,
                                               tariff="google-test", maxBytes=1000)})
    for r in ("tutor", "grader", "memory"):
        cfg[r] = dict(perRequest=22000, requests=0, microUsd=0)
    csha = write(group / "pilot.json", cfg)
    msha = write(group / "manifest.json", dict(row=rows[0], before=snap(), bound=120000,
                    routerSha="b" * 64, planSha=plan_sha, configSha=csha))
    write(group / "started", dict(approval=msha, parent=1))
    write(group / "child.claim", msha.encode())
    metric = dict(admitted=1, denied=0, waiting=0, released=1, firstMs=12, waitMs=1,
                  audioPackets=1, dispatched=1, complete=True, stopped=False, late=0, foreign=0)
    obs_sha = write(group / "observation.json", dict(index=0, arm="A", status="pass",
                                                      metrics=[metric], overlap=None))
    write(group / "done.json", dict(status="pass", reconciled=True, snapshot=snap(1, 120000, 1, 1),
                                    manifestSha=msha, observationSha=obs_sha))
    with sqlite3.connect(ledger) as db:
        db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (billing, rows[0]["slots"][0], 0, "G", "google-test", "unknown", 120000, None, 12, 200))
        db.execute("INSERT INTO billing_window VALUES(2,1,120000,0)")
    return base, ledger, plan_sha, opening, group, rows, billing


def run(e):
    return report.report(*e[:4])


def rewrite(path, change):
    data = json.loads(path.read_bytes())
    change(data)
    write(path, data)


def test_complete_chain_and_anonymity(evidence):
    result = run(evidence)
    assert result["states"] == {"closed": 1, "not_prepared": 21}
    assert result["outcomes"] == {"pass": 1, "unknown": 21}
    assert result["nextAction"] == "review_next_group"
    dispatch = result["groups"][0]["dispatch"]
    assert dispatch["sentByRoute"] == {"G": 1}
    assert dispatch["reservedMicroUsd"] == 120000
    assert dispatch["recordedActualMicroUsd"] is None
    assert result["groups"][0]["billing"]["routerAccountDeltaMicroUsd"] == 120000
    for output in (json.dumps(result), report.markdown(result)):
        assert str(evidence[0]) not in output
        assert evidence[5][0]["slots"][0] not in output
        assert evidence[6] not in output


@pytest.mark.parametrize("name", ["manifest.json", "pilot.json", "observation.json", "done.json", "child.claim"])
def test_tampering_rejected(evidence, name):
    path = evidence[4] / name
    write(path, path.read_bytes() + b" ")
    with pytest.raises(ValueError):
        run(evidence)


def test_wrong_plan_pin(evidence):
    with pytest.raises(ValueError):
        report.report(evidence[0], evidence[1], "0" * 64, evidence[3])


def test_external_artifact_pins(evidence, tmp_path):
    group = evidence[4]
    digest = lambda name: hashlib.sha256((group / name).read_bytes()).hexdigest()
    anchors = tmp_path / "anchors.json"
    pin = write(anchors, dict(planSha=evidence[2], groups={"0": {
        "manifestSha": digest("manifest.json"), "observationSha": digest("observation.json"),
        "doneSha": digest("done.json")}}))
    result = report.report(*evidence[:4], anchors, pin)
    assert result["externallyPinnedArtifacts"] == 3
    rewrite(anchors, lambda x: x["groups"]["0"].update(doneSha="0" * 64))
    with pytest.raises(ValueError):
        report.report(*evidence[:4], anchors, hashlib.sha256(anchors.read_bytes()).hexdigest())
    with pytest.raises(ValueError):
        report.report(*evidence[:4], anchors, pin)


def test_chain_cannot_jump_over_changed_snapshot(evidence):
    base, _, psha, _, group, rows, _ = evidence
    next_group = base / "group-1"
    next_group.mkdir(mode=0o700)
    (next_group / "cost.sqlite").symlink_to(evidence[1])
    cfg = json.loads((group / "pilot.json").read_bytes())
    cfg["requests"] = 2
    cfg["profiles"]["G"]["requests"] = 2
    cfg["profiles"]["G"]["microUsd"] = 240000
    csha = write(next_group / "pilot.json", cfg)
    write(next_group / "manifest.json", dict(row=rows[1], before=snap(), bound=120000,
          routerSha="b" * 64, planSha=psha, configSha=csha))
    with pytest.raises(ValueError):
        run(evidence)


@pytest.mark.parametrize("sql", [
    "UPDATE dispatch SET route='X'",
    "UPDATE dispatch SET ordinal=1",
    "UPDATE dispatch SET tariff='different'",
    "UPDATE dispatch SET reserve=120001",
    "UPDATE dispatch SET state='failed'",
    "UPDATE dispatch SET status=429",
    "UPDATE dispatch SET bytes=999999",
    "UPDATE billing_window SET router_micro=120001 WHERE seq=2",
])
def test_wrong_dispatch_or_account_rejected(evidence, sql):
    with sqlite3.connect(evidence[1]) as db:
        db.execute(sql)
    with pytest.raises(ValueError):
        run(evidence)


def test_late_and_foreign_not_charged_as_current(evidence):
    _, ledger, _, _, _, rows, billing = evidence
    with sqlite3.connect(ledger) as db:
        db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (billing, rows[0]["slots"][0], 1, "G", "google-test", "unknown", 120000, None, 12, 200))
        db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (billing, "foreign", 0, "G", "google-test", "unknown", 120000, None, 12, 200))
    result = run(evidence)
    assert result["lateDispatches"] == result["otherSharedRows"] == 1
    assert result["nextAction"] == "independent_review_no_replay"
    assert result["groups"][0]["dispatch"]["reservedMicroUsd"] == 120000


def test_no_skipping_group(evidence):
    folder = evidence[0] / "group-2"
    folder.mkdir(mode=0o700)
    with pytest.raises(ValueError):
        run(evidence)


def test_quarantine_and_active_group_are_not_pass(evidence):
    group = evidence[4]
    (group / "done.json").unlink()
    result = run(evidence)
    assert result["states"]["started"] == 1
    assert result["outcomes"] == {"unknown": 22}
    assert result["nextAction"] == "wait_for_active_group"
    write(evidence[0] / "quarantine", b"private failure details")
    assert run(evidence)["nextAction"] == "independent_review_no_replay"


def test_unsafe_file_and_invalid_sample(evidence):
    path = evidence[4] / "load-before.json"
    write(path, dict(load=[0, 0, float("nan")], cpuCount=8))
    with pytest.raises(ValueError):
        run(evidence)
    path.unlink()
    path.symlink_to(evidence[3])
    with pytest.raises(ValueError):
        run(evidence)


def test_missing_and_extra_observations_cannot_pass(evidence):
    row = evidence[5][0]
    obj = json.loads((evidence[4] / "observation.json").read_bytes())
    obj["metrics"][0]["released"] = 0
    with pytest.raises(ValueError):
        report.observation(row, obj)
    obj["metrics"][0]["released"] = 1
    obj["metrics"][0]["foreign"] = 1
    with pytest.raises(ValueError):
        report.observation(row, obj)


def test_schedule_has_independent_slots_and_local_route():
    rows = report.schedule("00000000-0000-4000-8000-000000000001")
    slots = [s for row in rows for s in row["slots"]]
    assert len(rows) == 22 and len(slots) == len(set(slots)) == 50
    local = next(r for r in rows if r["profiles"] == ["L"])
    assert sum(report.upper(local).values()) == 0
