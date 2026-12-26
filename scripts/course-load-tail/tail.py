"""Separately authorized AT-06 tail. Never resumes or alters load1."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import stat
import subprocess
import sys
from uuid import uuid4

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/course-load"))
import course_load as c
import protocol as p

PLAN_SHA = "2a8b8ac04f1c1e7de71b38ddca72fa2eebc7ae591e3408f0ae19c3e370766040"
INDICES = tuple(range(17, 22))


def hash_value(value):
    return hashlib.sha256(p.canonical(value)).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def private_sha(path):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077
            and path.resolve() == path, "Unsafe evidence file")
    return c.sha(path)


def original(base, has_slots):
    """Verify the quarantined prefix and prove the untouched suffix is unused."""
    c.directory(base)
    require(c.sha(base / "plan.json") == PLAN_SHA, "Original plan changed")
    plan = c.read(base / "plan.json")
    p.validate(plan["run"], plan["rows"])
    require(plan["openingSha"] == c.sha(c.OLD / "start-usage"), "Billing opening changed")
    require((base / "quarantine").is_file(), "Original not quarantined")
    evidence = {"plan": PLAN_SHA, "quarantine": private_sha(base / "quarantine"), "groups": []}
    for i in range(17):
        group = base / f"group-{i}"
        c.directory(group)
        manifest, done, observation = (c.read(group / name) for name in
                                       ("manifest.json", "done.json", "observation.json"))
        require(manifest["row"] == plan["rows"][i] and manifest["planSha"] == PLAN_SHA
                and done["manifestSha"] == c.sha(group / "manifest.json")
                and done["observationSha"] == c.sha(group / "observation.json")
                and done["reconciled"] is True and done["status"] == ("pass" if i < 16 else "unproven"),
                "Original evidence changed")
        p.validate_result(plan["rows"][i], observation)
        require(observation["status"] == done["status"], "Original result changed")
        names = ["manifest.json", "done.json", "observation.json"]
        if (group / "failure.json").exists():
            names.append("failure.json")
        evidence["groups"].append({name: private_sha(group / name) for name in names})
    for i in INDICES:
        require(not (base / f"group-{i}").exists() and not (base / f"group-{i}").is_symlink(),
                "Original suffix already started")
    require(not has_slots([s for i in INDICES for s in plan["rows"][i]["slots"]]),
            "Original suffix present in ledger")
    return plan, evidence


def quarantine_sources(base):
    c.directory(base)
    names = ("plan.json", "seal.json", "run.start", "A.started.json", "A.accounting.json",
             "A.failure.json", "arm-A.boundary.json", "quarantine.start", "quarantine.json")
    files = {name:private_sha(base / name) for name in names}
    plan = c.read(base / "plan.json")
    boundary = c.read(base / "arm-A.boundary.json")
    accounting = c.read(base / "A.accounting.json")
    require(boundary["arm"] == "A" and boundary["planSha"] == plan["sha"]
            and boundary["after"] == plan["baseline"]["last"]
            and boundary["run"] == c.read(c.OLD / "pilot.json")["run"]
            and type(accounting.get("last")) is int and accounting["last"] >= boundary["after"]
            and c.read(base / "A.started.json") == {"arm":"A", "status":"started"}
            and c.read(base / "quarantine.json") == {"lastArm":"A", "status":"unproven"}
            and not any((base / name).exists() or (base / name).is_symlink() for name in
                        ("D.started.json", "D.approved.start", "D.result.json", "D.ready.json")),
            "AT03 terminal evidence changed")
    slots = [r["slot"] for r in plan["slots"] if r["arm"] == "D"]
    require(len(slots) == 1 and not (base / (slots[0] + ".start")).exists()
            and not (base / (slots[0] + ".start")).is_symlink(), "AT03 D already started")
    return files, plan, accounting


def terminal_snapshot(plan, accounting):
    """Convert the AT03 arm delta to a cumulative shared-ledger snapshot."""
    baseline = plan["baseline"]
    counts, delta = baseline["counts"], accounting["counts"]
    require(set(counts) == set(delta) == set(p.ROUTES)
            and all(type(n) is int and n >= 0 for n in (*counts.values(), *delta.values()))
            and all(type(accounting.get(k)) is int and accounting[k] >= baseline[k]
                    for k in ("last", "through", "spent"))
            and accounting["through"] >= accounting["last"], "Invalid AT03 accounting")
    return dict(counts={r:counts[r] + delta[r] for r in counts},
                **{k:accounting[k] for k in ("last", "through", "spent")})


def validate_shutdown(stopped, files, plan, accounting):
    require(stopped.get("snapshot") == terminal_snapshot(plan, accounting) and stopped.get("planSha") == plan["sha"]
            and stopped.get("boundarySha") == files["arm-A.boundary.json"]
            and stopped.get("accountingSha") == files["A.accounting.json"]
            and stopped.get("checks") == dict(processes="stopped", ports="released", containers="stopped",
                                              postgres="stopped", ledgerPending=0)
            and type(stopped["checks"]["ledgerPending"]) is int, "AT03 shutdown evidence changed")


def episode(base, snapshot, attestation, approval):
    """Require an independently reviewed terminal AT03 quarantine."""
    c.directory(base)
    require((base / "quarantine.start").is_file(), "AT03 terminal quarantine required")
    if (base / "quarantine.start").exists():
        require(attestation is not None and approval is not None, "AT03 terminal review required")
        require(secrets.compare_digest(private_sha(attestation), approval), "AT03 review not approved")
        review = c.read(attestation)
        shutdown = attestation.with_name(attestation.stem + ".shutdown.json")
        require(private_sha(shutdown) == review.get("shutdownSha"), "AT03 shutdown evidence changed")
        stopped = c.read(shutdown)
        files, plan, accounting = quarantine_sources(base)
        validate_shutdown(stopped, files, plan, accounting)
        terminal = review.get("snapshot")
        require(isinstance(terminal, dict) and all(type(terminal.get(k)) is int and terminal[k] <= snapshot[k]
                    for k in ("last", "through", "spent"))
                and terminal == terminal_snapshot(plan, accounting) and review.get("files") == files
                and review.get("servicesStopped") is True and type(review.get("pending")) is int and review["pending"] == 0
                and stopped.get("snapshot") == terminal,
                "AT03 terminal evidence changed")
        return dict(mode="quarantined", review=approval, files=files, terminal=terminal)
    raise ValueError("AT03 terminal quarantine required")


def ledger_has_slots(slots):
    with sqlite3.connect((c.OLD / "cost.sqlite").resolve(strict=True).as_uri() + "?mode=ro", uri=True) as db:
        # Include unsent rows. A previously claimed slot is never reusable.
        return any(db.execute("SELECT 1 FROM dispatch WHERE slot=? LIMIT 1", (s,)).fetchone() for s in slots)


def checkpoint(attestation=None, approval=None):
    plan, evidence = original(c.BASE, ledger_has_slots)
    require(plan["sources"] == c.fingerprint(), "Original runtime changed")
    snap, paid, billing_run = c.boundary()
    c.require_reconciled(c.OLD / "cost.sqlite", paid)
    require(c.read(c.OLD / "pilot.json")["run"] == billing_run, "Billing lineage changed")
    evidence.update(snapshot=snap, episode=episode(c.LL / "at03-episode1", snap, attestation, approval),
                    runtime=plan["sources"],
                    tail=c.tree_hash(ROOT, ("scripts/course-load-tail",)))
    return plan, evidence


def new_rows(run, old):
    rows = [r for r in p.schedule(run) if r["index"] in INDICES]
    for row in rows:
        prior = old["rows"][row["index"]]
        require(all(row[k] == prior[k] for k in ("index", "arm", "profiles", "attempts", "cancel")),
                "Changed suffix")
    old_ids = {s for r in old["rows"] for k in ("slots", "calls") for s in r[k]}
    require(not old_ids.intersection(s for r in rows for k in ("slots", "calls") for s in r[k]),
            "Reused original identity")
    return rows


def register(base, approval, attestation=None, at03_approval=None):
    with c.operator_lock():
        old, evidence = checkpoint(attestation, at03_approval)
        require(secrets.compare_digest(hash_value(evidence), approval), "Checkpoint not approved")
        if evidence["episode"].get("mode") == "quarantined":
            require(evidence["episode"]["terminal"] == evidence["snapshot"], "AT03 review not current")
        require(not base.exists() and not base.is_symlink(), "Tail already registered")
        run = str(uuid4())
        rows = new_rows(run, old)
        require(not ledger_has_slots([s for r in rows for s in r["slots"]]), "New slot used")
        base.mkdir(mode=0o700)
        c.private_json(base / "plan.json", dict(run=run, rows=rows, checkpoint=evidence))


def checked(base, attestation=None, at03_approval=None):
    c.directory(base)
    plan = c.read(base / "plan.json")
    old, evidence = checkpoint(attestation, at03_approval)
    require(plan["rows"] == new_rows(plan["run"], old), "Tail registration changed")
    # Later reconciled tail groups may advance the shared ledger. All other
    # evidence must remain identical to the independently approved opening.
    require({k:v for k,v in evidence.items() if k != "snapshot"} ==
            {k:v for k,v in plan["checkpoint"].items() if k != "snapshot"}, "Evidence changed")
    return plan, evidence["snapshot"]


def before_group(base, index, plan):
    require(index in INDICES and not (base / "quarantine").exists(), "Invalid or quarantined tail")
    before = plan["checkpoint"]["snapshot"]
    for i in INDICES:
        if i >= index:
            break
        group = base / f"group-{i}"
        c.directory(group)
        done = c.read(group / "done.json")
        manifest = c.read(group / "manifest.json")
        result = c.read(group / "observation.json")
        diagnostics = validate_diagnostics(c.read(group / "diagnostics.json"))
        p.validate_result(plan["rows"][i-17], result)
        require(done.get("reconciled") is True and done.get("safe") is True
                and done["status"] == result["status"]
                and manifest["row"] == plan["rows"][i-17]
                and manifest["planSha"] == c.sha(base / "plan.json")
                and manifest["previousSha"] == previous_sha(base, i, plan)
                and done["manifestSha"] == c.sha(group / "manifest.json")
                and done["observationSha"] == c.sha(group / "observation.json")
                and done["diagnosticsSha"] == c.sha(group / "diagnostics.json")
                and not any(x["foreign"] or x["late"] for x in result["metrics"])
                and not any(diagnostics[k] for k in ("lateBeforeServer", "lateAfterServer", "lateAfterAck", "errors"))
                and safe_diagnostics(diagnostics, result, manifest["row"])
                and manifest["before"] == before, "Previous tail group unproven")
        before = done["snapshot"]
    return before


def previous_sha(base, index, plan):
    return hash_value(plan["checkpoint"]) if index == INDICES[0] else private_sha(
        base / f"group-{index-1}" / "done.json")


def prepare_group(base, index, router, attestation=None, at03_approval=None):
    with c.operator_lock():
        plan, snapshot = checked(base, attestation, at03_approval)
        expected = before_group(base, index, plan)
        require(snapshot == expected, "Ledger changed")
        row = plan["rows"][index-17]
        require(not ledger_has_slots(row["slots"]), "Slot already used")
        group = base / f"group-{index}"
        require(not group.exists() and not group.is_symlink(), "Group already prepared")
        cfg, tariffs = c.policy(c.read(c.OLD / "pilot.json"), snapshot, p.upper(row))
        bound = p.group_bound(row, tariffs)
        require(snapshot["spent"] + bound <= 10_000_000, "Insufficient budget")
        cfg["profiles"] = {k:v for k,v in cfg["profiles"].items() if p.upper(row).get(k, 0)}
        router_sha = c.router_hash(router)
        group.mkdir(mode=0o700)
        (group / "cost.sqlite").symlink_to((c.OLD / "cost.sqlite").resolve(strict=True))
        c.private_json(group / "pilot.json", cfg)
        c.private_json(group / "manifest.json", dict(row=row, before=snapshot, bound=bound,
            previousSha=previous_sha(base, index, plan),
            routerSha=router_sha, planSha=c.sha(base / "plan.json"), configSha=c.sha(group / "pilot.json")))
        return c.sha(group / "manifest.json")


def verify(base, index, approval, attestation=None, at03_approval=None):
    plan, snap = checked(base, attestation, at03_approval)
    expected = before_group(base, index, plan)
    group = base / f"group-{index}"
    c.directory(group)
    m = c.read(group / "manifest.json")
    require(secrets.compare_digest(c.sha(group / "manifest.json"), approval)
            and m["row"] == plan["rows"][index-17] and m["before"] == expected == snap
            and m["planSha"] == c.sha(base / "plan.json")
            and m["previousSha"] == previous_sha(base, index, plan)
            and m["configSha"] == c.sha(group / "pilot.json")
            and (group / "cost.sqlite").resolve(strict=True) == (c.OLD / "cost.sqlite").resolve(strict=True),
            "Changed group")
    cfg, tariffs = c.policy(c.read(c.OLD / "pilot.json"), expected, p.upper(m["row"]))
    cfg["profiles"] = {k:v for k,v in cfg["profiles"].items() if p.upper(m["row"]).get(k, 0)}
    require(c.read(group / "pilot.json") == cfg and m["bound"] == p.group_bound(m["row"], tariffs)
            and expected["spent"] + m["bound"] <= 10_000_000
            and not ledger_has_slots(m["row"]["slots"])
            and not any((group / n).exists() or (group / n).is_symlink()
                        for n in ("started", "child.claim", "done.json", "observation.json")),
            "Policy changed or group consumed")
    return group, m


def run(base, index, approval, router, attestation=None, at03_approval=None):
    require(isinstance(approval, str) and len(approval) == 64, "Approval required")
    with c.operator_lock():
        group, m = verify(base, index, approval, attestation, at03_approval)
        require(secrets.compare_digest(c.router_hash(router), m["routerSha"]), "Router changed")
        c.mark(group / "started", json.dumps(dict(approval=approval, parent=os.getpid())))
        env = {k:os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
        env.update(COURSE_TAIL_LIVE="1", COURSE_TAIL_INDEX=str(index), COURSE_TAIL_APPROVAL=approval,
                   COURSES_TTS_CREDENTIALS=str(router), COURSES_TTS_XAI_KEYCHAIN="1", PYTHONDONTWRITEBYTECODE="1")
        process = None
        result = diagnostics = counts = None
        safe = False
        try:
            process = subprocess.Popen(["node", "--import", "tsx", str(ROOT / "scripts/course-load-tail/run.mjs")],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
            out, _ = process.communicate(timeout=180)
            require(process.returncode == 0 and len(out) <= 100000, "Child failed")
            raw = json.loads(out)
            require(set(raw) == {"result", "diagnostics"}, "Child shape")
            diagnostics = validate_diagnostics(raw["diagnostics"])
            result = checked_result(m["row"], raw["result"])
            c.private_json(group / "observation.json", result)
            c.private_json(group / "diagnostics.json", diagnostics)
        except BaseException:
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
        finally:
            try:
                # Reconcile even a failed/partial child. Never replay.
                with sqlite3.connect((c.OLD / "cost.sqlite").resolve(strict=True).as_uri() + "?mode=ro", uri=True) as db:
                    last = db.execute("SELECT coalesce(max(rowid),0) FROM dispatch").fetchone()[0]
                if last != m["before"]["last"]:
                    c.reconcile(ROOT, c.OLD, router, c.sha(c.OLD / "start-usage"))
                counts = c.verify_delta(group, m, complete=bool(result and result["status"] == "pass"))
                if result:
                    verify_observed_slots(m, result)
                require(secrets.compare_digest(c.router_hash(router), m["routerSha"]), "Router changed")
                snap, paid, _ = c.boundary()
                c.require_reconciled(c.OLD / "cost.sqlite", paid)
                expected = dict(m["before"]["counts"])
                for route, n in counts.items():
                    expected[route] = expected.get(route, 0) + n
                require(snap["counts"] == expected and snap["spent"] <= m["before"]["spent"] + m["bound"],
                        "Unexpected billing")
                candidate_safe = bool(result and result["status"] in ("pass", "unproven") and diagnostics is not None and
                            not any(x["foreign"] or x["late"] for x in result["metrics"])
                            and not any(diagnostics[k] for k in ("lateBeforeServer", "lateAfterServer", "lateAfterAck", "errors"))
                            and safe_diagnostics(diagnostics, result, m["row"]))
                if result:
                    c.private_json(group / "done.json", dict(status=result["status"], reconciled=True, safe=candidate_safe,
                        snapshot=snap, manifestSha=c.sha(group / "manifest.json"),
                        observationSha=c.sha(group / "observation.json"),
                        diagnosticsSha=c.sha(group / "diagnostics.json")))
                safe = candidate_safe
            finally:
                if not safe:
                    c.mark(base / "quarantine", "Unproven or unsafe tail; no replay")
        require(safe, "Tail quarantined")


def verify_observed_slots(manifest, result):
    row = manifest["row"]
    with sqlite3.connect((c.OLD / "cost.sqlite").resolve(strict=True).as_uri() + "?mode=ro", uri=True) as db:
        sent = {r[0] for r in db.execute(
            "SELECT slot FROM dispatch WHERE rowid>? AND state!='unsent'", (manifest["before"]["last"],))}
    require(all(m["dispatched"] == int(slot in sent) for slot, m in zip(row["slots"], result["metrics"])),
            "Observation differs from ledger")


def checked_result(row, raw):
    # The existing exercise can report pass while late/foreign counters are
    # nonzero. The existing protocol rejects that pass. Preserve its counters
    # as unproven rather than discarding the evidence.
    if isinstance(raw, dict) and raw.get("status") == "pass" and any(
            isinstance(m, dict) and (m.get("late") or m.get("foreign"))
            for m in raw.get("metrics", [])):
        raw = dict(raw, status="unproven")
    return p.validate_result(row, raw)


def validate_diagnostics(d):
    keys = {"localStops", "serverStops", "acknowledged", "lateBeforeServer", "lateAfterServer",
            "lateAfterAck", "errors", "deniedAbort", "deniedTimeout", "deniedOther"}
    require(isinstance(d, dict) and set(d) == keys and
            all(type(v) is int and 0 <= v <= 100000 for v in d.values()), "Invalid diagnostics")
    return d


def safe_diagnostics(d, result, row):
    if not d["acknowledged"] <= d["serverStops"] == d["localStops"]:
        return False
    if sum(d[k] for k in ("deniedAbort", "deniedTimeout", "deniedOther")) != sum(
            m["denied"] for m in result["metrics"]):
        return False
    if row["cancel"] and result["status"] == "pass":
        return d["localStops"] >= 2 and d["acknowledged"] >= 1
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--at03-attestation", type=Path)
    ap.add_argument("--approve-at03")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("inspect")
    reg = sub.add_parser("register"); reg.add_argument("--approve-checkpoint", required=True)
    prep = sub.add_parser("prepare-group"); prep.add_argument("index", type=int, choices=INDICES)
    prep.add_argument("--router", required=True)
    go = sub.add_parser("run"); go.add_argument("index", type=int, choices=INDICES)
    go.add_argument("--approve", required=True); go.add_argument("--router", required=True)
    go.add_argument("--allow-paid", required=True, action="store_true")
    args = ap.parse_args()
    base = c.LL / "load-tail1"
    attestation, at03_approval = args.at03_attestation, args.approve_at03
    require((attestation is None) == (at03_approval is None), "Incomplete AT03 approval")
    if attestation is not None:
        require(attestation.is_absolute() and attestation.resolve(strict=True) == attestation,
                "Unsafe AT03 review")
    if args.command == "inspect":
        _, evidence = checkpoint(attestation, at03_approval)
        print(hash_value(evidence))
    elif args.command == "register":
        register(base, args.approve_checkpoint, attestation, at03_approval)
    elif args.command == "prepare-group":
        print(prepare_group(base, args.index, Path(args.router), attestation, at03_approval))
    else:
        run(base, args.index, args.approve, Path(args.router), attestation, at03_approval)


if __name__ == "__main__":
    main()
