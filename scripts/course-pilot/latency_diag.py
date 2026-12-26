"""Prepare and run the single-use B/C/D continuation. No provider calls on prepare/check."""
import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4, uuid5

import psycopg
from psycopg import sql
import latency_native_memory as native
from latency_block import LL, OLD, ROOT, correlated, ledger, load_env, private_json, start_process, stop, tree_hash, wait_http
from latency_provision import write_private

BASE = LL / "block3"
sys.path.insert(0, str(ROOT))
BASELINE = {"counts": {"F": 452, "G": 455, "X": 459, "grader": 2266, "memory": 3207, "tutor": 516},
            "spent": 2298149, "through": 7356, "last": 7356}


def slots(run):
    seed = UUID(run)
    return [dict(slot=str(s := uuid5(seed, arm)), subject=str(uuid5(s, "subject")), arm=arm,
                 phase="setup_then_first", profile="L") for arm in "BCD"]


def config(snapshot, run):
    if snapshot != BASELINE:
        raise ValueError("Ledger changed; recalculate diagnostic limits")
    cfg = json.loads((OLD / "pilot.json").read_text())
    # The shared ledger requires one billing run across all historical dispatches.
    # The separate plan UUID is used only to derive diagnostic slot identities.
    UUID(run)
    cfg.update(profiles={}, requests=sum(snapshot["counts"].values()) + 90)
    validate_billing_run(cfg["run"], OLD / "cost.sqlite")
    for route, extra in (("memory", 72), ("tutor", 18), ("grader", 0)):
        policy = cfg[route]
        policy["requests"] = snapshot["counts"][route] + extra
        policy["microUsd"] = policy["requests"] * policy["perRequest"]
    if cfg["total"] != 10_000_000 or cfg["memory"]["perRequest"] != 22000 or cfg["tutor"]["perRequest"] != 22000:
        raise ValueError("Unexpected tariff or global cap")
    return cfg


def validate_billing_run(run, path):
    UUID(run)
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        latest = db.execute("SELECT run FROM billing_window ORDER BY seq DESC LIMIT 1").fetchone()
        if latest != (run,) or any(row[0] != run for row in db.execute("SELECT DISTINCT run FROM dispatch")):
            raise ValueError("Billing run mismatch")
        if any(row[0] != run for row in db.execute("SELECT DISTINCT run FROM billing_window")):
            raise ValueError("Billing window history mismatch")


def predecessor():
    """Bind the continuation to the original A and its separate offline review."""
    prior = LL / "block2"
    plan = json.loads((prior / "plan.json").read_text())
    a = next(r for r in plan["slots"] if r["arm"] == "A")
    result_path = prior / (a["slot"] + ".json")
    result = json.loads(result_path.read_text())
    review_path = prior / "review-cafe-guitar-offline.json"
    review = json.loads(review_path.read_text())
    review_id = result.get("acousticReview", "")
    if not re.fullmatch("[0-9a-f]{32}", review_id):
        raise ValueError("Missing original acoustic evidence")
    wav = prior / "review" / (review_id + ".wav")
    marks = result.get("marks", {})
    if (not (prior / (a["slot"] + ".start")).is_file() or len(list(prior.glob("*.start"))) != 2
        or result.get("arm") != "A" or not result.get("semanticMatch") or not result.get("fullCursor")
        or result.get("semanticState") not in ("ready", "empty") or result.get("memory") != "ready"
        or not result.get("bindingVerified") or review.get("sourceSha256") != hashlib.sha256(wav.read_bytes()).hexdigest()
        or not isinstance(review.get("contentMs"), (int,float))
        or not marks["sound"] - 30 <= review["contentMs"] < marks["end"]):
        raise ValueError("Original A evidence incomplete")
    paths = (prior/"seal.json", prior/"plan.json", result_path, review_path, wav, prior/"instrumentation-source.tar.gz")
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def cluster(home, port, start):
    marker = home / ".provisioned"
    data = home / "data"
    if start:
        if (data / "postmaster.pid").exists():
            raise ValueError("Native cluster already running")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
        native.ctl("-l", home / "pg.log", "-o",
                   f"-h 127.0.0.1 -p {port} -c unix_socket_directories= -c track_commit_timestamp=on -c max_prepared_transactions=32",
                   "-w", "start") if home == native.HOME else subprocess.run(
            [str(native.BIN / "pg_ctl"), "-D", str(data), "-l", str(home / "pg.log"), "-o",
             f"-h 127.0.0.1 -p {port} -c unix_socket_directories=", "-w", "start"], check=True, stdout=subprocess.DEVNULL)
        try:
            marker.unlink(missing_ok=True)  # This block's own marker, never an earlier block's.
            private_json(marker, dict(data=str(data), port=port, pid=int((data / "postmaster.pid").read_text().splitlines()[0]),)
                         if home != native.HOME else dict(data=str(data), port=port, pid=int((data / "postmaster.pid").read_text().splitlines()[0]), version=17))
        except BaseException:
            subprocess.run([str(native.BIN / "pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"], check=True)
            raise
    else:
        pid = int((data / "postmaster.pid").read_text().splitlines()[0])
        cmd = subprocess.check_output(["ps", "-p", str(pid), "-o", "command="], text=True)
        if str(data) not in cmd:
            raise ValueError("Unexpected native process")
        subprocess.run([str(native.BIN / "pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"],
                       check=True, stdout=subprocess.DEVNULL)


def provision_courses(home, port):
    home.mkdir(mode=0o700)
    admin, password = secrets.token_hex(32), secrets.token_hex(32)
    write_private(home / "admin", admin)
    with (home / "init.log").open("xb") as log:
        subprocess.run([str(native.BIN / "initdb"), "-D", str(home / "data"), "-U", "postgres",
                        "--auth-host=scram-sha-256", "--auth-local=trust", "--pwfile", str(home / "admin")],
                       check=True, stdout=log, stderr=subprocess.STDOUT)
    values = dict(COURSES_HOME=str(home), COURSES_PILOT="1", COURSES_SERVER_A=secrets.token_hex(32),
                  COURSES_SERVER_B=secrets.token_hex(32),
                  COURSES_DSN=f"postgresql://companion_courses:{password}@127.0.0.1:{port}/companion_courses")
    write_private(home / "local.env", "".join("export " + k + "=" + shlex.quote(v) + "\n" for k,v in values.items()))
    cluster(home, port, True)
    try:
        with psycopg.connect(f"postgresql://postgres:{admin}@127.0.0.1:{port}/postgres", autocommit=True) as db:
            db.execute(sql.SQL("CREATE ROLE companion_courses LOGIN PASSWORD {}").format(sql.Literal(password)))
            db.execute("CREATE DATABASE companion_courses OWNER companion_courses")
        with psycopg.connect(values["COURSES_DSN"]) as db:
            if db.execute("SELECT current_user,current_database()").fetchone() != ("companion_courses", "companion_courses"):
                raise ValueError("Wrong Courses database")
    finally:
        cluster(home, port, False)


def fingerprint():
    folders = ("apps/courses-web/src", "apps/courses-web/tests", "services/common", "services/courses",
               "services/memory", "services/user_profile", "services/agent-profile/src", "services/voice-api/src",
               "services/voice-input/voice_input", "packages", "scripts/course-memory", "scripts/course-voice",
               "scripts/course-pilot", "package-lock.json")
    files = ("plan.json", "pilot.json", "manifest-setup.json", "trace-salt")
    return dict(source=tree_hash(ROOT, folders), baseline=tree_hash(LL / "baseline-parity", folders),
                baselineWeb=tree_hash(LL / "baseline-parity", ("apps/courses-web/dist/index.html", "apps/courses-web/dist/assets")),
                web=tree_hash(BASE, ("web-on", "web-off")),
                config={f: hashlib.sha256((BASE/f).read_bytes()).hexdigest() for f in files})


def seal_hash():
    return hashlib.sha256((BASE / "seal.json").read_bytes()).hexdigest()


def prepare():
    snap = ledger()
    run = str(uuid4())
    cfg = config(snap, run)
    BASE.mkdir(mode=0o700)
    (BASE / "memory").mkdir(mode=0o700)
    (BASE / "credentials").mkdir(mode=0o700)
    (BASE / "review").mkdir(mode=0o700)
    (BASE / "cost.sqlite").symlink_to((OLD / "cost.sqlite").resolve())
    private_json(BASE / "plan.json", dict(run=run, baseline=snap, slots=slots(run), predecessor=predecessor()))
    private_json(BASE / "pilot.json", cfg)
    manifest = json.loads((ROOT / "packages/courses-contracts/manifest.a1.json").read_text())
    manifest["edition"] = "2"
    private_json(BASE / "manifest-setup.json", manifest)
    write_private(BASE / "trace-salt", secrets.token_hex(32))
    write_private(BASE / "memory/proxy", secrets.token_hex(32))
    native.HOME, native.PORT = BASE / "native-pg", 20449
    native.prepare()
    cluster(native.HOME, native.PORT, False)
    for home, port in ((BASE / "native-A",19749),(BASE / "native-D",19949)):
        provision_courses(home, port)
    for name, flag in (("web-on","1"),("web-off","0")):
        subprocess.run([str(ROOT / "node_modules/.bin/vite"), "build", "--outDir", str(BASE/name)],
                       cwd=ROOT / "apps/courses-web", env=dict(os.environ, VITE_COURSES_LIVE_PREPARE=flag),
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    private_json(BASE / "seal.json", fingerprint())
    print("Prepared and sealed without provider calls", seal_hash())


def check():
    plan = json.loads((BASE / "plan.json").read_text())
    if (plan["slots"] != slots(plan["run"]) or plan.get("predecessor") != predecessor() or plan["baseline"] != ledger()
        or json.loads((BASE / "pilot.json").read_text()) != config(plan["baseline"], plan["run"])
        or json.loads((BASE / "seal.json").read_text()) != fingerprint()
        or (BASE / "cost.sqlite").resolve() != (OLD / "cost.sqlite").resolve()
        or list(BASE.glob("*.start"))):
        raise ValueError("Block3 drift or already started")
    return plan


def hindsight_counts():
    """Access-log counters only. Never persist paths, IDs, or request bodies."""
    p = subprocess.run(["docker", "logs", "persea-latency5-diag3-hs"], capture_output=True, text=True)
    if p.returncode:
        return None
    from collections import Counter
    matches = re.findall(r'"POST /v1/default/banks/[^ "]+/memories/recall HTTP/[0-9.]+" (\d{3})', p.stdout + p.stderr)
    return dict(Counter(matches)) if "HTTP/1." in p.stdout + p.stderr else None


def difference(before, after):
    if before is None or after is None:
        return None
    return {k: n - before.get(k, 0) for k,n in after.items() if n > before.get(k, 0)}


def accounting():
    try:
        return ledger()
    except (ValueError, sqlite3.Error):
        with sqlite3.connect((OLD/"cost.sqlite").resolve().as_uri()+"?mode=ro", uri=True) as db:
            rows = db.execute("SELECT state,count(*),sum(reserve) FROM dispatch WHERE state!='unsent' GROUP BY state").fetchall()
        return {"status":"unsettled", "states":[{"state":s,"count":n,"reserve":v} for s,n,v in rows]}


def cleanup_docker(owner):
    UUID(owner)
    for name in ("persea-latency5-diag3-hs", "persea-latency5-diag3-pg"):
        p = subprocess.run(["docker","inspect","--format",'{{index .Config.Labels "persea.diag"}}',name],
                           capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip() == owner:
            subprocess.run(["docker","stop",name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    name = "persea-latency5-diag3-net"
    p = subprocess.run(["docker","network","inspect","--format",'{{index .Labels "persea.diag"}}',name],
                       capture_output=True, text=True)
    if p.returncode == 0 and p.stdout.strip() == owner:
        # A stopped database container may retain the network for later inspection.
        subprocess.run(["docker","network","rm",name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def evidence(data):
    from live_metrics import finite
    marks = data.get("marks") if isinstance(data.get("marks"), dict) else {}
    trace = data.get("trace") if isinstance(data.get("trace"), dict) else {}
    return dict(outcome=data.get("outcome"), acoustic=data.get("acoustic"), memory=data.get("memory"),
        scenario=data.get("scenario"), semanticMatch=data.get("semanticMatch") is True,
        fullCursor=data.get("fullCursor") is True, httpFailure=data.get("httpFailure"),
        acousticReview=data.get("acousticReview") if isinstance(data.get("acousticReview"), str)
            and re.fullmatch("[0-9a-f]{32}", data["acousticReview"]) else None,
        marks={k:v for k,v in marks.items() if isinstance(k,str) and finite(v)},
        gaps=[v for v in data.get("gaps", []) if finite(v)] if isinstance(data.get("gaps"), list) else [],
        trace={k:v for k,v in trace.items() if (k=="sameSocket" and type(v) is bool) or
            (k in ("message","call","turn","delivery") and isinstance(v,str) and re.fullmatch("[0-9a-f]{32}",v))})


def run(approved):
    from latency_diag_client import run as setup
    from latency_runner import operator_lock
    from latency_block import wait_drain
    with operator_lock():
        plan = check()
        if approved != seal_hash():
            raise ValueError("Explicit approval must match the sealed block")
        router = Path(os.environ["COURSES_ROUTER_ENV"]).resolve(strict=True)
        if router.stat().st_uid != os.getuid() or router.stat().st_mode & 0o077:
            raise ValueError("Private router configuration required")
        with (BASE / "run.start").open("x") as f:
            f.write(str(time.time_ns()))
            f.flush()
            os.fsync(f.fileno())
        env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR","USER") if k in os.environ}
        env.update(COURSES_LATENCY_ROOT=str(ROOT), COURSES_TTS_DIRECTORY=str(BASE), COURSES_ROUTER_ENV=str(router),
                   COURSES_LATENCY_DIAG="1", COURSES_LATENCY_NATIVE_MEMORY="1",
                   COURSES_DIAG_OWNER=plan["run"],
                   COURSES_LATENCY_NATIVE_DSN_FILE=str(BASE / "native-pg/credentials.json"),
                   COURSES_LATENCY_MEMORY_PARALLEL="1", COURSE_SEARCH_TIMEOUT="2", COURSES_CONTEXT_TIMEOUT="15",
                   PYTHONDONTWRITEBYTECODE="1")
        native.HOME, native.PORT = BASE / "native-pg", 20449
        started = []
        processes = []
        try:
            for home, port in ((native.HOME,20449),(BASE/"native-A",19749),(BASE/"native-D",19949)):
                cluster(home, port, True)
                started.append((home, port))
            def launch(args, e, cwd):
                p = start_process(args, e, cwd, BASE / "spans.jsonl")
                processes.append(p)
                return p
            memory = launch([sys.executable, str(ROOT/"scripts/course-pilot/latency_memory.py"),
                             "--start", "--allow-paid"], env, ROOT)
            wait_http(memory, 19942, "/health/ready", 360)
            wait_http(memory, 19941, "/health", 180)
            deadline = time.monotonic() + 60
            while not (BASE/"memory/client.json").exists():
                if memory.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Memory configuration unavailable")
                time.sleep(.2)
            cfg = json.loads((BASE/"memory/client.json").read_text())
            for arm, port in (("A",19742),("C",19946)):
                cfg["a"]["memory"] = f"http://127.0.0.1:{port}"
                private_json(BASE/"memory"/("client-"+arm+".json"), cfg)
            password = (BASE/"memory/password").read_text().strip()
            aenv = {k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","PYTHONDONTWRITEBYTECODE") if k in env}
            aenv.update(COMPANION_SERVICE="memory", DATABASE_URL=json.loads((native.HOME/"credentials.json").read_text())["memory"],
                HINDSIGHT_API_URL="http://127.0.0.1:19941", MEMORY_COURSE_PARALLEL_READ="0",
                PYTHONPATH=str(LL/"baseline-parity"), MEMORY_PROFILE_ROUTES_FILE=str(BASE/"memory/profile.json"),
                PROFILE_MEMORY_ROUTES_FILE=str(BASE/"memory/memory.json"), USER_PROFILE_API_URL="http://127.0.0.1:19943",
                MEMORY_API_URL="http://127.0.0.1:19742", COURSES_TIMINGS="1", COURSE_VOICE_TIMINGS="1",
                COURSE_PILOT_TRACE_SALT=(BASE/"trace-salt").read_text(), MEMORY_READ_POOL_SIZE="8",
                MEMORY_COURSE_POOL_SIZE="4", PROFILE_CREDENTIAL_POOL_SIZE="4", PROFILE_REUSE_VIEW_GATE="1",
                COURSE_PROFILE_KEEPALIVE="1", COURSES_CONTEXT_TIMEOUT="15", COURSE_SEARCH_TIMEOUT="2",
                HINDSIGHT_FENCE_DATABASE_URL=f"postgresql://companion_hindsight:h{password}@127.0.0.1:19939/companion_hindsight")
            server = [str(BASE/"memory/venv/bin/python"), "-m", "uvicorn", "services.common.python_app:create_app",
                      "--factory", "--host", "127.0.0.1", "--no-access-log", "--port"]
            old = launch(server+["19742"], aenv, LL/"baseline-parity")
            serial = launch(server+["19946"], dict(aenv, PYTHONPATH=str(ROOT),
                            MEMORY_API_URL="http://127.0.0.1:19946"), ROOT)
            wait_http(old, 19742)
            wait_http(serial, 19946)
            for row in plan["slots"]:
                arm, slot, subject = row["arm"], row["slot"], row["subject"]
                with (BASE/(slot+".start")).open("x") as f:
                    f.write(str(time.time_ns()))
                    f.flush()
                    os.fsync(f.fileno())
                tick = time.monotonic()
                stack = None
                report = dict(arm=arm, valid=False, reason="startup")
                try:
                    stack = launch(["bash", str(ROOT/"scripts/course-pilot/latency-stack.sh"), "--allow-paid", arm], env, ROOT)
                    port = 19750 if arm == "A" else 19950
                    wait_http(stack, port)
                    init_ms = round((time.monotonic()-tick)*1000, 1)
                    report.update(initMs=init_ms, reason="publish")
                    home = BASE / ("native-A" if arm == "A" else "native-D")
                    client_env = load_env(home/"local.env")
                    pub_env = dict(client_env, PYTHONPATH=str(LL/"baseline-parity" if arm == "A" else ROOT))
                    subprocess.run([str(ROOT/".venv/bin/python"), "-m", "services.courses.pilot", "--publish",
                                    str(BASE/"manifest-setup.json")], env=pub_env,
                                   cwd=LL/"baseline-parity" if arm == "A" else ROOT,
                                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    origin = f"http://127.0.0.1:{port}"
                    before = hindsight_counts()
                    setup_tick = time.monotonic()
                    report["reason"] = "setup"
                    receipts = setup(BASE, origin, client_env["COURSES_DSN"], subject, arm, slot)
                    after_setup = hindsight_counts()
                    report.update(setup=receipts, hindsightSetup=difference(before,after_setup))
                    browser = {k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","COURSES_TTS_DIRECTORY") if k in env}
                    browser.update(COURSES_DSN=client_env["COURSES_DSN"], COURSES_ORIGIN=origin,
                        COURSES_TTS_ISOLATED="1", COURSES_TTS_PILOT="synthetic", COURSES_MV_TEST="1",
                        COURSES_ENGINE="reference", COURSES_LATENCY_DIAG="1", COURSES_DIAGNOSTIC_APPROVED="1",
                        COURSES_COMPANION_CONFIG=str(BASE/"memory"/("client-A.json" if arm=="A" else "client-C.json" if arm=="C" else "client.json")),
                        LATENCY_ARM=arm, LATENCY_START="first", LIVE_VERSION="base" if arm=="A" else "candidate",
                        LIVE_KIND="personal", LIVE_FIRST="1", LIVE_COUNT="1", PILOT_VOICE="L", PILOT_NEW_SUBJECT=subject,
                        PILOT_SLOT_1=slot, COURSE_PILOT_TRACE_SALT=(BASE/"trace-salt").read_text(),
                        COURSE_PILOT_ACOUSTIC_REVIEW=str(BASE/"review"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
                    setup_ms = round((time.monotonic()-setup_tick)*1000,1)
                    report.update(setupMs=setup_ms, reason="browser")
                    proc = subprocess.run(["node","--import","tsx","apps/courses-web/tests/live-dialogue.ts"],
                                          cwd=ROOT, env=browser, capture_output=True, timeout=480)
                    after_main = hindsight_counts()
                    if proc.returncode:
                        raise RuntimeError("Browser failed; no retry")
                    data = json.loads(proc.stdout)
                    state, events = correlated(data, BASE)
                    valid = (data.get("binding") == {"profile":"L","slot":slot} and data.get("outcome") == "ok"
                             and data.get("fullCursor") is True and data.get("semanticMatch") is True
                             and data.get("memory") == "ready" and data.get("scenario") == "cafe-guitar"
                             and data.get("acoustic") == "verified" and state in ("ready", "empty"))
                    report.update(evidence(data), valid=valid, semanticState=state, spans=events,
                        hindsightMain=difference(after_setup,after_main),
                        bindingVerified=data.get("binding")=={"profile":"L","slot":slot},
                        reason="complete" if valid else "unproven")
                    if not valid:
                        raise RuntimeError("Unproven diagnostic outcome; no retry")
                    wait_drain(client_env["COURSES_DSN"], subject)
                except BaseException as error:
                    report["errorType"] = type(error).__name__
                    raise
                finally:
                    if stack:
                        stop(stack)
                    report["accounting"] = accounting()
                    private_json(BASE/(slot+".json"), report)
        finally:
            for p in reversed(processes):
                stop(p)
            for home, port in reversed(started):
                cluster(home, port, False)
            cleanup_docker(plan["run"])


def main():
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--approve")
    args = p.parse_args()
    if args.prepare:
        prepare()
    elif args.check:
        check()
        print("Block3 check passed", seal_hash())
    else:
        run(args.approve)


if __name__ == "__main__":
    main()
