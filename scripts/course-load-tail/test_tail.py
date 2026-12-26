import copy
from contextlib import nullcontext
import json
import sqlite3
from uuid import uuid4

import pytest

import tail as t


def metric(profile):
    return dict(admitted=int(profile != "L"), denied=0, waiting=0, released=int(profile != "L"),
                dispatched=int(profile != "L"), firstMs=10, waitMs=0, audioPackets=1,
                complete=True, stopped=False, late=0, foreign=0)


def observation(row):
    metrics = [metric(p) for p in row["attempts"]]
    if row["cancel"]:
        metrics[0].update(complete=False, stopped=True)
        metrics[1].update(admitted=0, released=0, dispatched=0, firstMs=None,
                          complete=False, stopped=True, waiting=1, denied=1, audioPackets=0)
    return dict(index=row["index"], arm=row["arm"], status="pass", metrics=metrics,
                overlap=True if len(row["profiles"]) == 2 else None)


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    old = root / "billing"; old.mkdir(mode=0o700)
    base = root / "load1"; base.mkdir(mode=0o700)
    ep = root / "at03-episode1"; ep.mkdir(mode=0o700)
    monkeypatch.setattr(t.c, "OLD", old)
    monkeypatch.setattr(t.c, "BASE", base)
    monkeypatch.setattr(t.c, "LL", root)
    monkeypatch.setattr(t.c, "operator_lock", nullcontext)
    monkeypatch.setattr(t.c, "fingerprint", lambda: {"source": "fixture"})
    monkeypatch.setattr(t.c, "tree_hash", lambda *_: "fixture-tree")
    monkeypatch.setattr(t.c, "require_reconciled", lambda *_: None)
    db = sqlite3.connect(old / "cost.sqlite")
    db.execute("""CREATE TABLE dispatch(run TEXT,slot TEXT,ordinal INTEGER,route TEXT,state TEXT,
                  status INTEGER,tariff TEXT,reserve INTEGER,actual INTEGER,bytes INTEGER)""")
    db.executemany("INSERT INTO dispatch(slot,state) VALUES (?,'unsent')",
                   [(str(uuid4()),) for _ in range(15)])
    db.commit(); db.close()
    t.c.private_json(old / "pilot.json", {"run": str(uuid4()), "total": 10000000})
    (old / "start-usage").write_text("fixture")
    baseline = dict(last=0, through=0, spent=0, counts={r: 5 for r in t.p.ROUTES})
    delta = dict(G=0, F=0, X=0, tutor=3, grader=1, memory=11)
    snap = dict(last=15, through=15, spent=473,
                counts={r:baseline["counts"][r]+delta[r] for r in t.p.ROUTES})
    monkeypatch.setattr(t.c, "boundary", lambda: (copy.deepcopy(snap), 0, t.c.read(old / "pilot.json")["run"]))
    tariffs = dict(G=120000, F=0, X=15360, tutor=22000, grader=22000, memory=22000)
    def policy(_, snapshot, upper):
        return {"run": t.c.read(old / "pilot.json")["run"],
                "profiles": {r: dict(tariff=r, perRequest=tariffs[r], maxBytes=1024) for r in "GFX"}}, tariffs
    monkeypatch.setattr(t.c, "policy", policy)
    run = str(uuid4())
    rows = t.p.schedule(run)
    plan = dict(run=run, rows=rows, sources={"source": "fixture"}, openingSha=t.c.sha(old / "start-usage"))
    t.c.private_json(base / "plan.json", plan)
    monkeypatch.setattr(t, "PLAN_SHA", t.c.sha(base / "plan.json"))
    t.c.mark(base / "quarantine", "fixture")
    for i in range(17):
        group = base / f"group-{i}"; group.mkdir(mode=0o700)
        obs = observation(rows[i])
        if i == 16:
            obs["status"] = "unproven"
        t.c.private_json(group / "manifest.json", dict(row=rows[i], planSha=t.PLAN_SHA))
        t.c.private_json(group / "observation.json", obs)
        t.c.private_json(group / "done.json", dict(status=obs["status"], reconciled=True,
            manifestSha=t.c.sha(group / "manifest.json"), observationSha=t.c.sha(group / "observation.json")))
    t.c.mark(ep / "quarantine.start", "fixture")
    t.c.private_json(ep / "quarantine.json", {"status": "unproven", "lastArm": "A"})
    for name in ("seal.json", "run.start", "A.failure.json"):
        t.c.mark(ep / name, "fixture")
    t.c.private_json(ep / "plan.json", dict(sha="a" * 64, baseline=baseline,
        slots=[dict(arm="D", slot=str(uuid4()))]))
    t.c.private_json(ep / "A.started.json", dict(arm="A", status="started"))
    t.c.private_json(ep / "A.accounting.json", dict(last=15, through=15, spent=473, counts=delta))
    t.c.private_json(ep / "arm-A.boundary.json", dict(arm="A", after=baseline["last"],
        run=t.c.read(old / "pilot.json")["run"], planSha="a" * 64))
    review = root / "review.json"
    shutdown = root / "review.shutdown.json"
    t.c.private_json(shutdown, dict(snapshot=snap, planSha="a" * 64,
        boundarySha=t.c.sha(ep / "arm-A.boundary.json"), accountingSha=t.c.sha(ep / "A.accounting.json"),
        checks=dict(processes="stopped", ports="released", containers="stopped", postgres="stopped", ledgerPending=0)))
    t.c.private_json(review, dict(files={p.name:t.c.sha(p) for p in ep.iterdir()},
                                 snapshot=snap, servicesStopped=True, pending=0, shutdownSha=t.c.sha(shutdown)))
    router = root / "router.fixture"; t.c.mark(router, "fixture")
    return root, base, ep, review, router, snap


def registered(f):
    root, _, _, review, _, _ = f
    approval = t.c.sha(review)
    _, evidence = t.checkpoint(review, approval)
    dest = root / "load-tail1"
    t.register(dest, t.hash_value(evidence), review, approval)
    return dest, approval


def test_registration_is_only_unused_suffix(fixture):
    dest, approval = registered(fixture)
    plan, snap = t.checked(dest, fixture[3], approval)
    assert [r["index"] for r in plan["rows"]] == [17, 18, 19, 20, 21]
    assert [r["arm"] for r in plan["rows"]] == ["D", "D", "A", "A", "D"]
    assert snap["spent"] == 473
    with pytest.raises(ValueError, match="already registered"):
        t.register(dest, t.hash_value(t.checkpoint(fixture[3], approval)[1]), fixture[3], approval)


def test_quarantined_at03_requires_explicit_current_review(fixture):
    _, _, ep, review, _, snap = fixture
    with pytest.raises(ValueError, match="review required"):
        t.episode(ep, snap, None, None)
    with pytest.raises(ValueError, match="not approved"):
        t.episode(ep, snap, review, "0" * 64)
    t.c.mark(ep / "D.started.json", "fixture")
    with pytest.raises(ValueError, match="evidence changed"):
        t.episode(ep, snap, review, t.c.sha(review))


def test_original_suffix_and_quarantine_are_bound(fixture):
    _, base, _, review, _, _ = fixture
    with sqlite3.connect(fixture[0] / "billing" / "cost.sqlite") as db:
        slot = t.c.read(base / "plan.json")["rows"][17]["slots"][0]
        db.execute("INSERT INTO dispatch(slot,state) VALUES (?, 'unsent')", (slot,))
    with pytest.raises(ValueError, match="suffix present"):
        t.checkpoint(review, t.c.sha(review))


def test_group_order_tamper_and_consumption(fixture):
    dest, approval = registered(fixture)
    review, router = fixture[3:5]
    with pytest.raises((ValueError, FileNotFoundError)):
        t.prepare_group(dest, 18, router, review, approval)
    digest = t.prepare_group(dest, 17, router, review, approval)
    group, manifest = t.verify(dest, 17, digest, review, approval)
    assert manifest["bound"] == 3 * 15360
    with pytest.raises(ValueError, match="Changed group"):
        t.verify(dest, 17, "0" * 64, review, approval)
    t.c.mark(group / "started", "fixture")
    with pytest.raises(ValueError, match="consumed"):
        t.verify(dest, 17, digest, review, approval)


def test_late_pass_is_preserved_as_unproven(fixture):
    row = t.p.schedule(str(uuid4()))[17]
    raw = observation(row)
    raw["metrics"][0]["late"] = 2
    with pytest.raises(ValueError, match="Unsafe successful"):
        t.p.validate_result(row, raw)
    result = t.checked_result(row, raw)
    assert result["status"] == "unproven" and result["metrics"][0]["late"] == 2
    assert raw["status"] == "pass"


def test_wrong_diagnostics_and_changed_review_fail(fixture):
    dest, approval = registered(fixture)
    with pytest.raises(ValueError, match="Invalid diagnostics"):
        t.validate_diagnostics({"localStops": True})
    fixture[3].write_text("{}")
    with pytest.raises(ValueError, match="not approved"):
        t.checked(dest, fixture[3], approval)


def test_dispatch_route_and_slot_match(fixture):
    dest, approval = registered(fixture)
    digest = t.prepare_group(dest, 17, fixture[4], fixture[3], approval)
    group, manifest = t.verify(dest, 17, digest, fixture[3], approval)
    slot = manifest["row"]["slots"][0]
    run = t.c.read(group / "pilot.json")["run"]
    dbpath = fixture[0] / "billing" / "cost.sqlite"
    with sqlite3.connect(dbpath) as db:
        db.execute("INSERT INTO dispatch VALUES (?,?,0,'X','unknown',200,'X',15360,NULL,12)", (run, slot))
    assert t.c.verify_delta(group, manifest, complete=False)["X"] == 1
    result = observation(manifest["row"])
    with pytest.raises(ValueError, match="differs from ledger"):
        t.verify_observed_slots(manifest, result)
    result["metrics"][1]["dispatched"] = 0
    result["metrics"][2]["dispatched"] = 0
    t.verify_observed_slots(manifest, result)
    with sqlite3.connect(dbpath) as db:
        db.execute("UPDATE dispatch SET route='G'")
    with pytest.raises(ValueError, match="Unexpected"):
        t.c.verify_delta(group, manifest, complete=False)


def test_failed_child_quarantines_without_retry(fixture, monkeypatch):
    dest, approval = registered(fixture)
    digest = t.prepare_group(dest, 17, fixture[4], fixture[3], approval)
    class Broken:
        returncode = 1
        def communicate(self, **kwargs):
            return b"", b""
        def poll(self):
            return 1
    monkeypatch.setattr(t.subprocess, "Popen", lambda *a, **kw: Broken())
    def no_reconciliation(*args):
        pytest.fail("Unexpected reconciliation in offline fixture")
    monkeypatch.setattr(t.c, "reconcile", no_reconciliation)
    with pytest.raises(ValueError, match="quarantined"):
        t.run(dest, 17, digest, fixture[4], fixture[3], approval)
    assert (dest / "quarantine").is_file()
    with pytest.raises(ValueError):
        t.run(dest, 17, digest, fixture[4], fixture[3], approval)
    with pytest.raises(ValueError):
        t.prepare_group(dest, 18, fixture[4], fixture[3], approval)


def test_shutdown_proof_must_be_current_and_independent(fixture):
    _, _, ep, review, _, snap = fixture
    shutdown = review.with_name("review.shutdown.json")
    data = t.c.read(shutdown)
    data["checks"]["ports"] = "busy"
    shutdown.write_text(__import__("json").dumps(data))
    with pytest.raises(ValueError, match="shutdown evidence"):
        t.episode(ep, snap, review, t.c.sha(review))
    r = t.c.read(review)
    r["shutdownSha"] = t.c.sha(shutdown)
    review.write_text(__import__("json").dumps(r))
    with pytest.raises(ValueError, match="evidence changed"):
        t.episode(ep, snap, review, t.c.sha(review))


def test_reconciled_group_is_bound_to_next_approval(fixture, monkeypatch):
    dest, approval = registered(fixture)
    digest = t.prepare_group(dest, 17, fixture[4], fixture[3], approval)
    group, manifest = t.verify(dest, 17, digest, fixture[3], approval)
    row = manifest["row"]
    dbpath = fixture[0] / "billing" / "cost.sqlite"
    run = t.c.read(group / "pilot.json")["run"]
    diagnostics = dict(localStops=2, serverStops=2, acknowledged=1, lateBeforeServer=0,
                       lateAfterServer=0, lateAfterAck=0, errors=0, deniedAbort=1, deniedTimeout=0, deniedOther=0)
    class Child:
        returncode = 0
        def communicate(self, **kwargs):
            with sqlite3.connect(dbpath) as db:
                for slot in (row["slots"][0], row["slots"][2]):
                    db.execute("INSERT INTO dispatch VALUES (?,?,0,'X','unknown',200,'X',15360,NULL,12)",
                               (run, slot))
            return json.dumps(dict(result=observation(row), diagnostics=diagnostics)).encode(), b""
        def poll(self):
            return 0
    reconciliations = []
    def reconcile(*args):
        reconciliations.append(True)
        fixture[5].update(last=17, through=17, spent=31193)
        fixture[5]["counts"]["X"] += 2
    monkeypatch.setattr(t.subprocess, "Popen", lambda *a, **kw: Child())
    monkeypatch.setattr(t.c, "reconcile", reconcile)
    t.run(dest, 17, digest, fixture[4], fixture[3], approval)
    assert reconciliations == [True]
    next_digest = t.prepare_group(dest, 18, fixture[4], fixture[3], approval)
    t.verify(dest, 18, next_digest, fixture[3], approval)
    done = t.c.read(group / "done.json")
    done["changed"] = True
    (group / "done.json").write_text(json.dumps(done))
    with pytest.raises(ValueError, match="Changed group"):
        t.verify(dest, 18, next_digest, fixture[3], approval)
