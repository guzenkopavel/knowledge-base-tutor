"""Single-use AT-06 operator. No live actions without a fresh group approval."""
import argparse
import hashlib
import json
import os
import platform
import shutil
from pathlib import Path
import secrets
import signal
import sqlite3
import subprocess
import sys
from uuid import uuid4

import protocol as p

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/course-pilot"))
from latency_block import LL, OLD, ledger, private_json, tree_hash
from latency_runner import operator_lock
from latency_voice_ops import policy
from latency_dialogue_run import reconcile, require_reconciled

BASE = LL / "load1"


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path):
    st = path.lstat()
    if not path.is_file() or path.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Unsafe campaign file")
    return json.loads(path.read_text())


def mark(path, value):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(value)
        f.flush()
        os.fsync(f.fileno())


def directory(path):
    st = path.lstat()
    if (not path.is_dir() or path.is_symlink() or path.resolve() != path
            or st.st_uid != os.getuid() or st.st_mode & 0o777 != 0o700):
        raise ValueError("Unsafe campaign directory")


def fingerprint():
    baseline = LL / "baseline-parity"
    folders = ("services/voice-api/src", "packages/voice-protocol")
    for root in (ROOT, baseline):
        for f in folders:
            if not (root / f).is_dir():
                raise ValueError("Missing Voice source")
    node = Path(shutil.which("node") or "").resolve(strict=True)
    dep = hashlib.sha256()
    def locate(start, name):
        for parent in (start, *start.parents):
            candidate = parent / "node_modules" / name
            if (candidate / "package.json").is_file():
                return candidate.resolve(strict=True)
        return None
    for label, root in (("D", ROOT), ("A", baseline)):
        seen = set()
        def visit(start, package, required=True):
            folder = locate(start, package)
            if folder is None:
                if required:
                    raise ValueError("Missing installed dependency: " + package)
                return
            dep.update((label + "/" + package + "\0").encode())
            if folder in seen:
                dep.update(b"seen")
                return
            seen.add(folder)
            meta = json.loads((folder / "package.json").read_text())
            for file in sorted(folder.rglob("*")):
                if file.is_file() and "node_modules" not in file.relative_to(folder).parts:
                    dep.update((str(file.relative_to(folder)) + "\0").encode())
                    dep.update(bytes.fromhex(sha(file)))
            optional = meta.get("optionalDependencies", {})
            for name in sorted(set(meta.get("dependencies", {})) - set(optional)):
                visit(folder, name)
            for name in sorted(optional):
                visit(folder, name, False)
            for name, settings in sorted(meta.get("peerDependenciesMeta", {}).items()):
                if settings.get("optional"):
                    visit(folder, name, False)
        for package in ("tsx", "ws", "zod", "@voice/voice-protocol"):
            visit(root, package)
        protocol = locate(root, "@voice/voice-protocol")
        expected = (root / "packages/voice-protocol").resolve(strict=True)
        control = (LL / "control/packages/voice-protocol").resolve(strict=True)
        if protocol not in ((expected,) if label == "D" else (expected, control)):
            raise ValueError("Unexpected protocol dependency")
        dep.update((label + "/" + ("control" if protocol == control else "source")).encode())
    dep.update(bytes.fromhex(sha(node)))
    return dict(candidate=tree_hash(ROOT, folders), baseline=tree_hash(baseline, folders),
                baselineDependency=tree_hash(LL / "control", ("packages/voice-protocol",)),
                dependencies=dep.hexdigest(), platform=platform.system() + "/" + platform.machine(),
                operator=tree_hash(ROOT, ("scripts/course-load", "scripts/course-pilot",
                    "package.json", "package-lock.json", "services/voice-api/package.json")))


def boundary():
    path = OLD / "cost.sqlite"
    with sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True) as db:
        last = db.execute("SELECT coalesce(max(rowid),0) FROM dispatch").fetchone()[0]
        paid = db.execute("SELECT coalesce(max(rowid),0) FROM dispatch WHERE state!='unsent'").fetchone()[0]
        window = db.execute("SELECT through_id FROM billing_window ORDER BY seq DESC LIMIT 1").fetchone()
        pending = db.execute("SELECT count(*) FROM dispatch WHERE state IN ('reserved','dispatched')").fetchone()[0]
        runs = {r[0] for r in db.execute("SELECT DISTINCT run FROM dispatch WHERE state!='unsent'")}
    if not window or window[0] < paid or pending or len(runs) != 1:
        raise ValueError("Unreconciled shared ledger")
    snap = ledger(path)
    if snap["spent"] >= 10_000_000:
        raise ValueError("Global budget exhausted")
    return snap, paid, next(iter(runs))


def checked_plan():
    directory(BASE)
    plan = read(BASE / "plan.json")
    p.validate(plan["run"], plan["rows"])
    if plan["sources"] != fingerprint() or plan["openingSha"] != sha(OLD / "start-usage"):
        raise ValueError("Sources or billing opening changed")
    return plan


def expected_before(plan, index):
    if (BASE / "quarantine").exists():
        raise ValueError("Campaign quarantined")
    for i in range(index):
        group = BASE / ("group-" + str(i))
        if not group.is_dir() or not (group / "done.json").is_file():
            raise ValueError("Previous group incomplete")
        directory(group)
        done = read(group / "done.json")
        if done.get("status") != "pass" or done.get("reconciled") is not True:
            raise ValueError("Previous group incomplete")
        if (done.get("manifestSha") != sha(group / "manifest.json")
                or done.get("observationSha") != sha(group / "observation.json")):
            raise ValueError("Previous group changed")
        p.validate_result(plan["rows"][i], read(group / "observation.json"))
    return plan["baseline"] if index == 0 else read(BASE / ("group-" + str(index-1)) / "done.json")["snapshot"]


def prepare():
    with operator_lock():
        if BASE.exists() or BASE.is_symlink():
            raise ValueError("Campaign already exists")
        snap, _, billing_run = boundary()
        old = read(OLD / "pilot.json")
        if old["run"] != billing_run or old["total"] != 10_000_000:
            raise ValueError("Wrong shared billing run")
        run = str(uuid4())
        rows = p.validate(run, p.schedule(run))
        sources = fingerprint()
        BASE.mkdir(mode=0o700)
        private_json(BASE / "plan.json", dict(run=run, baseline=snap, rows=rows,
            sources=sources, openingSha=sha(OLD / "start-usage")))
        print("Registered 22 groups; no dispatch")


def router_hash(path):
    path = Path(path)
    st = path.lstat()
    if (not path.is_absolute() or path.resolve() != path or not path.is_file()
            or path.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077):
        raise ValueError("Unsafe private router file")
    return sha(path)


def prepare_group(index, router):
    with operator_lock():
        plan = checked_plan()
        if not 0 <= index < len(plan["rows"]):
            raise ValueError("Invalid group")
        expected = expected_before(plan, index)
        snap, _, billing_run = boundary()
        if snap != expected:
            raise ValueError("Ledger changed")
        group = BASE / ("group-" + str(index))
        if group.exists() or group.is_symlink():
            raise ValueError("Group already prepared")
        row = plan["rows"][index]
        old = read(OLD / "pilot.json")
        if old["run"] != billing_run:
            raise ValueError("Wrong billing run")
        cfg, tariffs = policy(old, snap, p.upper(row))
        bound = p.group_bound(row, tariffs)
        if snap["spent"] + bound > 10_000_000:
            raise ValueError("Insufficient remaining budget")
        cfg["profiles"] = {r: v for r, v in cfg["profiles"].items() if p.upper(row).get(r, 0)}
        credential_sha = router_hash(router)
        group.mkdir(mode=0o700)
        (group / "cost.sqlite").symlink_to((OLD / "cost.sqlite").resolve(strict=True))
        private_json(group / "pilot.json", cfg)
        private_json(group / "manifest.json", dict(row=row, before=snap, bound=bound,
            routerSha=credential_sha, planSha=sha(BASE / "plan.json"), configSha=sha(group / "pilot.json")))
        print(sha(group / "manifest.json"))


def verify_group(index, approval):
    plan = checked_plan()
    if not 0 <= index < len(plan["rows"]):
        raise ValueError("Invalid group")
    group = BASE / ("group-" + str(index))
    directory(group)
    expected = expected_before(plan, index)
    m = read(group / "manifest.json")
    if (not secrets.compare_digest(sha(group / "manifest.json"), approval)
            or m["row"] != plan["rows"][index] or m["planSha"] != sha(BASE / "plan.json")
            or m["configSha"] != sha(group / "pilot.json") or m["before"] != expected
            or (group / "cost.sqlite").resolve(strict=True) != (OLD / "cost.sqlite").resolve(strict=True)
            or boundary()[0] != expected):
        raise ValueError("Changed group or ledger")
    old = read(OLD / "pilot.json")
    cfg, tariffs = policy(old, expected, p.upper(m["row"]))
    cfg["profiles"] = {r: v for r, v in cfg["profiles"].items() if p.upper(m["row"]).get(r, 0)}
    if read(group / "pilot.json") != cfg or m["bound"] != p.group_bound(m["row"], tariffs):
        raise ValueError("Changed group policy")
    if expected["spent"] + m["bound"] > 10_000_000:
        raise ValueError("Insufficient remaining budget")
    if any((group / f).exists() for f in ("started", "child.claim", "done.json", "observation.json")):
        raise ValueError("Group already consumed")
    return group, m


def verify_delta(group, manifest, *, complete=True):
    """Check real ledger dispatches against the exact approved speech slots."""
    row = manifest["row"]
    config = read(group / "pilot.json")
    expected = dict(zip(row["slots"], row["attempts"]))
    sent = set(row["slots"])
    if row["cancel"]:
        sent.remove(row["slots"][1])
    sent = {slot for slot in sent if expected[slot] != "L"}
    with sqlite3.connect((OLD / "cost.sqlite").resolve(strict=True).as_uri() + "?mode=ro", uri=True) as db:
        rows = db.execute("""SELECT run,slot,ordinal,route,state,status,tariff,reserve,actual,bytes FROM dispatch
                             WHERE rowid>? ORDER BY rowid""", (manifest["before"]["last"],)).fetchall()
    observed = set()
    seen = set()
    counts = {r: 0 for r in p.ROUTES}
    reserved = 0
    for run_id, slot, ordinal, route, state, status, tariff, reserve, actual, size in rows:
        if (run_id != config["run"] or slot not in expected or expected[slot] == "L"
                or route != expected[slot] or ordinal != 0 or slot in seen):
            raise ValueError("Unexpected or repeated dispatch")
        seen.add(slot)
        policy = config["profiles"][route]
        if (tariff != policy["tariff"] or reserve != policy["perRequest"]
                or type(size) is not int or not 0 < size <= policy["maxBytes"]):
            raise ValueError("Dispatch differs from approved tariff")
        if state == "unsent" and slot not in sent and actual == 0:
            continue
        if state != "unknown" or status != 200 or actual is not None or slot not in sent:
            raise ValueError("Unproven dispatch")
        observed.add(slot)
        counts[route] += 1
        reserved += reserve
    if reserved > manifest["bound"]:
        raise ValueError("Dispatch exceeds approved bound")
    if complete and observed != sent:
        raise ValueError("Missing dispatch evidence")
    return counts


def run(index, approval, router):
    if not approval or len(approval) != 64 or any(c not in "0123456789abcdef" for c in approval):
        raise ValueError("Explicit approval required")
    router = Path(router)
    router_hash(router)
    with operator_lock():
        group, m = verify_group(index, approval)
        if not secrets.compare_digest(router_hash(router), m["routerSha"]):
            raise ValueError("Router credential changed")
        mark(group / "started", json.dumps(dict(approval=approval, parent=os.getpid())))
        env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
        env.update(COURSE_LOAD_LIVE="1", COURSE_LOAD_INDEX=str(index), COURSE_LOAD_APPROVAL=approval,
            COURSES_TTS_CREDENTIALS=str(router), COURSES_TTS_XAI_KEYCHAIN="1", PYTHONDONTWRITEBYTECODE="1")
        process = None
        ok = False
        error = False
        phase = "child"
        try:
            process = subprocess.Popen(["node", "--import", "tsx", str(ROOT / "scripts/course-load/run.mjs")],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=True)
            out, _ = process.communicate(timeout=180)
            if process.returncode != 0 or len(out) > 100000:
                raise ValueError("Voice child failed")
            phase = "observation"
            result = p.validate_result(m["row"], json.loads(out))
            private_json(group / "observation.json", result)
            phase = "ledger"
            counts = verify_delta(group, m, complete=result["status"] == "pass")
            if result["status"] == "pass":
                ok = True
        except BaseException:
            error = True
            if process is not None and process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
        finally:
            # Reconcile even after a partial failure. Never replay this group.
            try:
                with sqlite3.connect((OLD / "cost.sqlite").resolve(strict=True).as_uri() + "?mode=ro", uri=True) as db:
                    last = db.execute("SELECT coalesce(max(rowid),0) FROM dispatch").fetchone()[0]
                if error:
                    # Validate whatever was actually dispatched, even if the
                    # child produced no usable observation. Never replay it.
                    try:
                        verify_delta(group, m, complete=False)
                    except (ValueError, KeyError, sqlite3.Error):
                        pass
                if last != m["before"]["last"]:
                    reconcile(ROOT, OLD, router, checked_plan()["openingSha"])
                if not secrets.compare_digest(router_hash(router), m["routerSha"]):
                    raise ValueError("Router credential changed")
                checked_plan()
                snap, _, _ = boundary()
                require_reconciled(OLD / "cost.sqlite", snap["through"])
                if not error:
                    expected_counts = dict(m["before"]["counts"])
                    for route, n in counts.items():
                        expected_counts[route] = expected_counts.get(route, 0) + n
                    if snap["counts"] != expected_counts or snap["spent"] > m["before"]["spent"] + m["bound"]:
                        raise ValueError("Reconciled ledger exceeds approved evidence")
                private_json(group / "done.json", dict(status="pass" if ok and not error else "unproven",
                    reconciled=True, snapshot=snap, manifestSha=sha(group / "manifest.json"),
                    observationSha=sha(group / "observation.json") if (group / "observation.json").exists() else None))
            except BaseException:
                error = True
            if error or not ok:
                private_json(group / "failure.json", dict(status="unproven", phase=phase if error else "observation"))
                mark(BASE / "quarantine", "Incomplete group; independent review required")
        if error or not ok:
            raise ValueError("Group unproven or unreconciled; campaign quarantined")
        print("Group complete and reconciled")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("plan")
    sub.add_parser("prepare")
    g = sub.add_parser("prepare-group"); g.add_argument("index", type=int)
    g.add_argument("--router", required=True)
    g = sub.add_parser("run"); g.add_argument("index", type=int)
    g.add_argument("--approve", required=True); g.add_argument("--router", required=True)
    g.add_argument("--allow-paid", action="store_true", required=True)
    args = ap.parse_args()
    if args.command == "plan":
        run_id = "00000000-0000-4000-8000-000000000001"
        print(json.dumps(p.validate(run_id, p.schedule(run_id)), indent=2))
    elif args.command == "prepare":
        prepare()
    elif args.command == "prepare-group":
        prepare_group(args.index, args.router)
    else:
        run(args.index, args.approve, args.router)


if __name__ == "__main__":
    main()
