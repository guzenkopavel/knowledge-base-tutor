"""Single-use external voice comparison. Preparation and checks never call providers."""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
from uuid import UUID, uuid4, uuid5

import latency_diag as d
import latency_native_memory as native
from latency_block import LL, OLD, ROOT, correlated, ledger, load_env, private_json, start_process, stop, wait_http, wait_drain
from latency_provision import write_private

ORIGINAL = LL / "block4"
RESUME_MODE = any(arg in sys.argv for arg in ("--prepare-resume","--seal-resume","--check-resume","--approve-resume"))
BUNDLE_MODE = any(arg in sys.argv for arg in ("--prepare-bundle","--seal-bundle","--check-bundle","--approve-bundle"))
BASE = LL / "block5" if BUNDLE_MODE else LL / "block4-resume" if RESUME_MODE else ORIGINAL
BASELINE = {"counts": {"F": 452, "G": 455, "X": 459, "grader": 2266, "memory": 3228, "tutor": 525},
            "spent": 2298773, "through": 7386, "last": 7386}
if BUNDLE_MODE:
    BASELINE = {"counts": {"F":456,"G":458,"X":463,"grader":2266,"memory":3278,"tutor":549},
                "spent":2312984,"through":7471,"last":7471}
EXTRA = {"G": 4, "F": 4, "X": 4, "memory": 192, "tutor": 48, "grader": 0}


def bundle_flags(arm):
    if arm not in ("A", "D"):
        raise ValueError("Invalid bundle arm")
    return dict.fromkeys(("MEMORY_ENGINE_WAKEUP", "MEMORY_COURSE_COLD_BANK_WAIT",
                          "COURSES_ASSESSMENT_EARLY_DISPATCH"), "1" if arm == "D" else "0")


def bundle_experiment():
    return {"arms": {arm:bundle_flags(arm) for arm in ("A","D")},
            "comparisonScope":"configuration_bundle", "asr":"mlx-whisper-large-v3-turbo",
            "asrRevision":"a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb",
            "singleFlagAttribution":False, "assessmentEarlyDispatch":"not_directly_measured"}


def verify_turbo():
    env = {"COURSE_PILOT_ASR":"turbo", "HF_HUB_OFFLINE":"1", "TRANSFORMERS_OFFLINE":"1"}
    subprocess.run([str(ROOT/"services/voice-input/.venv/bin/python"),"-B","-c",
        "import sys;sys.path.insert(0,'scripts/course-pilot');from latency_audio import selected_model;selected_model()"],
        cwd=ROOT,env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def fingerprint():
    original = d.BASE
    try:
        d.BASE = BASE
        result = d.fingerprint()
        if BUNDLE_MODE:
            folders = ("apps/courses-web/src", "apps/courses-web/tests", "services/common", "services/courses",
                "services/memory", "services/user_profile", "services/agent-profile/src", "services/voice-api/src",
                "services/voice-input/voice_input", "packages", "scripts/course-memory", "scripts/course-voice",
                "scripts/course-pilot", "package-lock.json")
            result["paritySource"] = d.tree_hash(LL / "baseline-parity", folders)
            result["parityWeb"] = d.tree_hash(LL / "baseline-parity", ("apps/courses-web/dist/index.html", "apps/courses-web/dist/assets"))
            result["turboAttestation"] = file_hash(LL / "lexical-study/model-attestation.json")
        return result
    finally:
        d.BASE = original



def slots(run):
    seed = UUID(run)
    result = []
    for case, profiles in (("personal", "GFX"), ("role", "FXG")):
        for profile in profiles:
            for arm in ("AD" if len(result) // 2 % 2 == 0 else "DA"):
                slot = uuid5(seed, f"{case}/{profile}/{arm}")
                result.append(dict(slot=str(slot), subject=str(uuid5(slot, "subject")),
                                   arm=arm, profile=profile, kind=case, run=1,
                                   phase="setup_then_first" if case == "personal" else "first"))
    return result


def config(snapshot, old, dbpath):
    if snapshot != BASELINE:
        raise ValueError("Ledger changed; recalculate comparison")
    cfg = json.loads(json.dumps(old))
    d.validate_billing_run(cfg["run"], dbpath)
    if cfg["total"] != 10_000_000:
        raise ValueError("Unexpected global budget")
    tariffs = {"G": 120000, "F": 0, "X": 15360, "memory": 22000, "tutor": 22000}
    for route, extra in EXTRA.items():
        policy = cfg["profiles"][route] if route in ("G", "F", "X") else cfg[route]
        if route in tariffs and policy["perRequest"] != tariffs[route]:
            raise ValueError("Unexpected tariff")
        policy["requests"] = snapshot["counts"][route] + extra
        policy["microUsd"] = policy["requests"] * policy["perRequest"]
    cfg["requests"] = sum(snapshot["counts"].values()) + sum(EXTRA.values())
    if sum(EXTRA[k] * tariffs.get(k, 0) for k in EXTRA) != 5821440:
        raise ValueError("Unexpected comparison cap")
    return cfg


def prepare():
    if BUNDLE_MODE:
        verify_turbo()
    snap = ledger()
    cfg = config(snap, json.loads((OLD/"pilot.json").read_text()), OLD/"cost.sqlite")
    run_id = str(uuid4())
    BASE.mkdir(mode=0o700)
    for folder in ("memory", "credentials", "review"):
        (BASE/folder).mkdir(mode=0o700)
    (BASE/"cost.sqlite").symlink_to((OLD/"cost.sqlite").resolve())
    plan = dict(run=run_id, baseline=snap, slots=slots(run_id))
    if BUNDLE_MODE:
        plan["experiment"] = bundle_experiment()
    private_json(BASE/"plan.json", plan)
    private_json(BASE/"pilot.json", cfg)
    manifest = json.loads((ROOT/"packages/courses-contracts/manifest.a1.json").read_text())
    manifest["edition"] = "2"
    private_json(BASE/"manifest-setup.json", manifest)
    write_private(BASE/"trace-salt", secrets.token_hex(32))
    write_private(BASE/"memory/proxy", secrets.token_hex(32))
    write_private(BASE/"hindsight-status", "")
    write_private(BASE/"embedding-timings", "")
    native.HOME, native.PORT = BASE/"native-pg", 20449
    native.prepare()
    d.cluster(native.HOME, native.PORT, False)
    for home, port in ((BASE/"native-A", 19749), (BASE/"native-D", 19949)):
        d.provision_courses(home, port)
    for name, flag in (("web-on", "1"), ("web-off", "0")):
        subprocess.run([str(ROOT/"node_modules/.bin/vite"), "build", "--outDir", str(BASE/name)],
                       cwd=ROOT/"apps/courses-web", env=dict(os.environ, VITE_COURSES_LIVE_PREPARE=flag),
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("Comparison prepared offline; no provider requests")


def seal():
    validate(False)
    if (BASE/"seal.json").exists():
        raise ValueError("Already sealed")
    private_json(BASE/"seal.json", fingerprint())
    print("Comparison sealed", seal_hash())


def seal_hash():
    return hashlib.sha256((BASE/"seal.json").read_bytes()).hexdigest()


def validate(sealed=True):
    p = json.loads((BASE/"plan.json").read_text())
    if BUNDLE_MODE:
        verify_turbo()
        if p.get("experiment") != bundle_experiment():
            raise ValueError("Bundle experiment drift")
    if (p["slots"] != slots(p["run"]) or p["baseline"] != ledger()
            or json.loads((BASE/"pilot.json").read_text()) != config(
                p["baseline"], json.loads((OLD/"pilot.json").read_text()), OLD/"cost.sqlite")
            or (BASE/"cost.sqlite").resolve() != (OLD/"cost.sqlite").resolve()
            or list(BASE.glob("*.start"))):
        raise ValueError("Comparison drift or already started")
    for path in (BASE, BASE/"memory", BASE/"credentials", BASE/"review"):
        if path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o777 != 0o700:
            raise ValueError("Unsafe comparison directory")
    if sealed and json.loads((BASE/"seal.json").read_text()) != fingerprint():
        raise ValueError("Source or build changed")
    return p


def ledger_rows(after):
    with sqlite3.connect((OLD/"cost.sqlite").resolve().as_uri()+"?mode=ro", uri=True) as db:
        return db.execute("""SELECT rowid,run,slot,ordinal,route,state,reserve
            FROM dispatch WHERE rowid>? AND state!='unsent' ORDER BY rowid""", (after,)).fetchall()


def verify_delta(rows, row, billing_run, synthesis=None, require_voice=False):
    counts = Counter(r[4] for r in rows)
    if (any(r[1] != billing_run or r[5] in ("reserved", "dispatched") for r in rows)
            or set(counts) - {"memory", "tutor", row["profile"]}
            or counts["memory"] > (16 if row["kind"] == "personal" else 8)
            or counts["tutor"] > (4 if row["kind"] == "personal" else 2)
            or counts[row["profile"]] > 1 or (require_voice and counts[row["profile"]] != 1)):
        raise ValueError("Unexpected dispatch or per-slot budget")
    for _, _, slot, ordinal, route, _, _ in rows:
        if route in ("G", "F", "X") and (slot != row["slot"] or ordinal != 0):
            raise ValueError("Unexpected voice slot or ordinal")
    if require_voice and (not synthesis or synthesis.get("status") != 200
            or synthesis.get("outcome") != "ok" or not synthesis.get("samples", 0) > 0):
        raise ValueError("Missing successful voice dispatch or synthesis")
    return dict(counts)


def voice_evidence(run, slot):
    with sqlite3.connect((OLD/"cost.sqlite").resolve().as_uri()+"?mode=ro", uri=True) as db:
        result = db.execute("""SELECT d.status,s.outcome,s.samples FROM dispatch d
            LEFT JOIN synthesis s USING(run,slot,ordinal)
            WHERE d.run=? AND d.slot=? AND d.ordinal=0 AND d.state!='unsent'""",
            (run,slot)).fetchall()
    if len(result) != 1:
        return {}
    return dict(zip(("status","outcome","samples"),result[0]))


def proven(data, state, row):
    return (usable(data,state,row) and data.get("outcome") == "ok"
            and data.get("acoustic") == "verified"
            and isinstance(data.get("marks"),dict)
            and type(data["marks"].get("content")) in (int,float) and math.isfinite(data["marks"]["content"])
            and state in ("ready","empty"))


def can_continue(data, state, row, statuses):
    marks = data.get("marks") or {}
    complete = all(type(marks.get(k)) in (int,float) and math.isfinite(marks[k]) for k in ("submit","sound","end"))
    if not complete:
        return False
    if usable(data,state,row):
        return data.get("outcome") == "ok" or (data.get("outcome") == "lost" and data.get("acoustic") == "unknown")
    return (row["kind"] == "role" and state == "unavailable" and statuses.get("404",0) > 0
            and data.get("outcome") in ("ok","lost") and data.get("fullCursor") is True
            and data.get("semanticMatch") is True and data.get("memory") == "ready"
            and data.get("scenario") == "cafe-role"
            and data.get("binding") == {"profile":row["profile"],"slot":row["slot"]}
            and data.get("acoustic") in ("verified","unknown"))


def offset(name):
    return (BASE/name).stat().st_size


def window(name, start, end=None):
    with (BASE/name).open("rb") as f:
        f.seek(start)
        return f.read(-1 if end is None else end-start).splitlines()


def statuses(start, end=None):
    counts = Counter()
    for line in window("hindsight-status", start, end):
        match = re.fullmatch(rb"[0-9]+ ([1-5][0-9][0-9])", line)
        if not match:
            raise ValueError("Invalid Hindsight observation")
        counts[match[1].decode()] += 1
    return dict(counts)


def embedding_ms(start, end=None):
    values = []
    for line in window("embedding-timings", start, end):
        match = re.fullmatch(rb"[0-9]+ ([0-9]+)", line)
        if not match:
            raise ValueError("Invalid embedding observation")
        values.append(int(match[1]))
    return values


def usable(data, state, row):
    return (data.get("outcome") in ("ok", "lost") and data.get("fullCursor") is True
            and data.get("semanticMatch") is True and data.get("memory") == "ready"
            and data.get("scenario") == ("cafe-guitar" if row["kind"] == "personal" else "cafe-role")
            and data.get("binding") == {"profile": row["profile"], "slot": row["slot"]}
            and state in ("ready", "empty") and data.get("acoustic") in ("verified", "unknown"))


def cleanup(owner, resume=False):
    UUID(owner)
    prefix = "persea-latency5-diag5" if BUNDLE_MODE else "persea-latency5-diag4r" if resume else "persea-latency5-diag4"
    for name in (prefix+"-hs", prefix+"-pg"):
        p = subprocess.run(["docker","inspect","--format",'{{index .Config.Labels "persea.diag"}}',name],
                           capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip() == owner:
            subprocess.run(["docker","stop",name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    name = prefix+"-net"
    p = subprocess.run(["docker","network","inspect","--format",'{{index .Labels "persea.diag"}}',name],
                       capture_output=True, text=True)
    if p.returncode == 0 and p.stdout.strip() == owner:
        subprocess.run(["docker","network","rm",name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run(approval, resume=False):
    from latency_runner import operator_lock
    from latency_diag_client import run as setup
    with operator_lock():
        plan = check_resume() if resume else validate()
        if approval != (resume_hash() if resume else seal_hash()):
            raise ValueError("Approval must match seal")
        router = Path(os.environ["COURSES_ROUTER_ENV"]).resolve(strict=True)
        if router.stat().st_uid != os.getuid() or router.stat().st_mode & 0o077:
            raise ValueError("Private router configuration required")
        with (BASE/("resume.start" if resume else "run.start")).open("x") as f:
            f.write(str(time.time_ns()))
            f.flush()
            os.fsync(f.fileno())
        env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR","USER") if k in os.environ}
        env.update(COURSES_LATENCY_ROOT=str(ROOT), COURSES_TTS_DIRECTORY=str(BASE), COURSES_ROUTER_ENV=str(router),
                   COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1", COURSES_LATENCY_NATIVE_MEMORY="1",
                   COURSES_DIAG_OWNER=plan["run"], COURSES_LATENCY_NATIVE_DSN_FILE=str(BASE/"native-pg/credentials.json"),
                   COURSES_LATENCY_MEMORY_PARALLEL="1", COURSE_SEARCH_TIMEOUT="2", COURSES_CONTEXT_TIMEOUT="15",
                   COURSES_HINDSIGHT_OBSERVE_FILE=str(BASE/"hindsight-status"), PYTHONDONTWRITEBYTECODE="1")
        if resume:
            env["COURSES_TTS_COMPARE_RESUME"] = "1"
        if BUNDLE_MODE:
            env["COURSES_TTS_BUNDLE"] = "1"
            env.update(bundle_flags("D"))
        native.HOME, native.PORT = BASE/"native-pg", 20449
        started, processes = [], []
        cfg = json.loads((BASE/"pilot.json").read_text())
        try:
            for home, port in ((native.HOME,20449),(BASE/"native-A",19749),(BASE/"native-D",19949)):
                d.cluster(home, port, True)
                started.append((home, port))
            def launch(args, e, cwd):
                p = start_process(args, e, cwd, BASE/"spans.jsonl")
                processes.append(p)
                return p
            memory = launch([sys.executable, str(ROOT/"scripts/course-pilot/latency_memory.py"), "--start", "--allow-paid"], env, ROOT)
            wait_http(memory,19942,"/health/ready",360)
            wait_http(memory,19941,"/health",180)
            deadline = time.monotonic()+60
            while not (BASE/"memory/client.json").exists():
                if memory.poll() is not None or time.monotonic()>deadline:
                    raise RuntimeError("Memory configuration unavailable")
                time.sleep(.2)
            client_cfg = json.loads((BASE/"memory/client.json").read_text())
            client_cfg["a"]["memory"] = "http://127.0.0.1:19742"
            private_json(BASE/"memory/client-A.json", client_cfg)
            password = (BASE/"memory/password").read_text().strip()
            aenv = {k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","PYTHONDONTWRITEBYTECODE","COURSES_HINDSIGHT_OBSERVE_FILE") if k in env}
            aenv.update(COMPANION_SERVICE="memory", DATABASE_URL=json.loads((native.HOME/"credentials.json").read_text())["memory"],
                HINDSIGHT_API_URL="http://127.0.0.1:19941", MEMORY_COURSE_PARALLEL_READ="0",
                PYTHONPATH=str(ROOT/"scripts/course-pilot/hindsight_observer")+os.pathsep+str(LL/"baseline-parity"),
                MEMORY_PROFILE_ROUTES_FILE=str(BASE/"memory/profile.json"), PROFILE_MEMORY_ROUTES_FILE=str(BASE/"memory/memory.json"),
                USER_PROFILE_API_URL="http://127.0.0.1:19943", MEMORY_API_URL="http://127.0.0.1:19742",
                COURSES_TIMINGS="1", COURSE_VOICE_TIMINGS="1", COURSE_PILOT_TRACE_SALT=(BASE/"trace-salt").read_text(),
                MEMORY_READ_POOL_SIZE="8", MEMORY_COURSE_POOL_SIZE="4", PROFILE_CREDENTIAL_POOL_SIZE="4",
                PROFILE_REUSE_VIEW_GATE="1", COURSE_PROFILE_KEEPALIVE="1", COURSES_CONTEXT_TIMEOUT="15",
                COURSE_SEARCH_TIMEOUT="2", HINDSIGHT_FENCE_DATABASE_URL=f"postgresql://companion_hindsight:h{password}@127.0.0.1:19939/companion_hindsight")
            if BUNDLE_MODE:
                aenv.update(bundle_flags("A"))
            server = [str(BASE/"memory/venv/bin/python"), "-m", "uvicorn", "services.common.python_app:create_app",
                      "--factory", "--host", "127.0.0.1", "--no-access-log", "--port", "19742"]
            old = launch(server, aenv, LL/"baseline-parity")
            wait_http(old,19742)
            previous_last = plan["baseline"]["last"]
            for row in plan["slots"]:
                arm, slot, subject = row["arm"], row["slot"], row["subject"]
                before = ledger()
                # Ledger may contain late provider receipts, but new dispatches must already be settled.
                if before["last"] != previous_last or before["spent"] > 8_120_213:
                    raise ValueError("Comparison budget exceeded")
                policy = cfg["profiles"][row["profile"]]
                if before["counts"][row["profile"]] >= policy["requests"]:
                    raise ValueError("Voice cap reached")
                for route in ("memory","tutor"):
                    policy = cfg[route]
                    if before["counts"][route] >= policy["requests"]:
                        raise ValueError("Model cap reached")
                with (BASE/(slot+".start")).open("x") as f:
                    f.write(str(time.time_ns()))
                    f.flush()
                    os.fsync(f.fileno())
                stack = None
                report = dict(arm=arm, profile=row["profile"], kind=row["kind"], valid=False, reason="startup")
                tick = time.monotonic()
                try:
                    # Grant only the current synthetic owner, never the whole cohort.
                    stack_env = dict(env, COURSES_TTS_SUBJECTS=json.dumps([["a","demo",subject]]),
                                     COURSES_COMPARE_SLOT=slot)
                    if BUNDLE_MODE:
                        stack_env.update(bundle_flags(arm))
                    stack = launch(["bash",str(ROOT/"scripts/course-pilot/latency-stack.sh"),"--allow-paid",arm],stack_env,ROOT)
                    port = 19750 if arm=="A" else 19950
                    wait_http(stack,port)
                    report["initMs"] = round((time.monotonic()-tick)*1000,1)
                    home = BASE/("native-A" if arm=="A" else "native-D")
                    client_env = load_env(home/"local.env")
                    pub_env = dict(client_env, PYTHONPATH=str(LL/"baseline-parity" if arm == "A" else ROOT))
                    subprocess.run([str(ROOT/".venv/bin/python"), "-m", "services.courses.pilot", "--publish",
                                    str(BASE/"manifest-setup.json")], env=pub_env,
                                   cwd=LL/"baseline-parity" if arm == "A" else ROOT,
                                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    origin = f"http://127.0.0.1:{port}"
                    status_start = offset("hindsight-status")
                    embedding_start = offset("embedding-timings")
                    report["reason"] = "setup"
                    setup_tick = time.monotonic()
                    receipts = setup(BASE,origin,client_env["COURSES_DSN"],subject,arm,slot)
                    middle = offset("hindsight-status")
                    embedding_middle = offset("embedding-timings")
                    report.update(setup=receipts, hindsightSetup=statuses(status_start,middle),
                                  embeddingSetupMs=embedding_ms(embedding_start,embedding_middle))
                    browser = {k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","COURSES_TTS_DIRECTORY") if k in env}
                    browser.update(COURSES_DSN=client_env["COURSES_DSN"], COURSES_ORIGIN=origin,
                        COURSES_TTS_ISOLATED="1", COURSES_TTS_PILOT="synthetic", COURSES_MV_TEST="1",
                        COURSES_ENGINE="reference", COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1",
                        COURSES_TTS_COMPARE_RESUME="1" if resume else "0", COURSES_DIAGNOSTIC_APPROVED="1",
                        COURSES_COMPANION_CONFIG=str(BASE/"memory"/("client-A.json" if arm=="A" else "client.json")),
                        LATENCY_ARM=arm, LATENCY_START="first", LIVE_VERSION="base" if arm=="A" else "candidate",
                        LIVE_KIND=row["kind"], LIVE_FIRST="1", LIVE_COUNT="1", PILOT_VOICE=row["profile"],
                        PILOT_NEW_SUBJECT=subject, PILOT_SLOT_1=slot, COURSE_PILOT_TRACE_SALT=(BASE/"trace-salt").read_text(),
                        COURSE_PILOT_ACOUSTIC_REVIEW=str(BASE/"review"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
                    if BUNDLE_MODE:
                        browser["COURSE_PILOT_ASR"] = "turbo"
                        browser["COURSES_TTS_BUNDLE"] = "1"
                    report.update(setupMs=round((time.monotonic()-setup_tick)*1000,1),reason="browser")
                    proc = subprocess.run(["node","--import","tsx","apps/courses-web/tests/live-dialogue.ts"],
                                          cwd=ROOT,env=browser,capture_output=True,timeout=480)
                    report["hindsightMain"] = statuses(middle)
                    report["embeddingMainMs"] = embedding_ms(embedding_middle)
                    if proc.returncode:
                        raise RuntimeError("Browser failed; no retry")
                    data = json.loads(proc.stdout)
                    state, events = correlated(data,BASE)
                    continuing = bool(report["hindsightMain"]) and can_continue(data,state,row,report["hindsightMain"])
                    valid = bool(report["hindsightMain"]) and proven(data,state,row)
                    report.update(d.evidence(data),valid=valid,semanticState=state,spans=events,
                        bindingVerified=data.get("binding")=={"profile":row["profile"],"slot":slot},
                        reason="complete" if valid else "unproven")
                    if not continuing:
                        raise RuntimeError("Unproven outcome; no retry")
                    wait_drain(client_env["COURSES_DSN"],subject)
                except BaseException as error:
                    report["errorType"] = type(error).__name__
                    report["valid"] = False
                    raise
                finally:
                    if stack:
                        stop(stack)
                    rows = ledger_rows(before["last"])
                    try:
                        report["dispatches"] = verify_delta(rows,row,cfg["run"],
                            voice_evidence(cfg["run"],slot), require_voice=report.get("valid") is True)
                        # Even an acoustically unknown result must have a single successful synthesis.
                        if report.get("bindingVerified"):
                            verify_delta(rows,row,cfg["run"],voice_evidence(cfg["run"],slot),require_voice=True)
                    except ValueError:
                        report["dispatchViolation"] = True
                        report["valid"] = False
                        report["reason"] = "dispatch_violation"
                        raise
                    finally:
                        previous_last = max((r[0] for r in rows), default=before["last"])
                        report["accounting"] = d.accounting()
                        private_json(BASE/(slot+".json"),report)
        finally:
            for p in reversed(processes):
                stop(p)
            for home, port in reversed(started):
                d.cluster(home,port,False)
            cleanup(plan["run"], resume)



def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def original_failure():
    """The sole permitted predecessor is the first denied A/G before TTS dispatch."""
    plan = json.loads((ORIGINAL/"plan.json").read_text())
    if (plan["slots"] != slots(plan["run"])
            or file_hash(ORIGINAL/"seal.json") != "99d49ca458396866094d37534f67c53a6e5b855fcde8b6a239b9f555bfc1f373"
            or json.loads((ORIGINAL/"pilot.json").read_text()) != config(BASELINE,json.loads((OLD/"pilot.json").read_text()),OLD/"cost.sqlite")):
        raise ValueError("Original plan, policy or seal changed")
    sealed = json.loads((ORIGINAL/"seal.json").read_text())
    for name, digest in sealed["config"].items():
        if file_hash(ORIGINAL/name) != digest:
            raise ValueError("Original sealed configuration changed")
    first = plan["slots"][0]
    if (first["arm"], first["profile"], first["kind"]) != ("A","G","personal"):
        raise ValueError("Unexpected first slot")
    starts = {p.name for p in ORIGINAL.glob("*.start")}
    if starts != {"run.start",first["slot"]+".start"}:
        raise ValueError("Unexpected started slots")
    report = json.loads((ORIGINAL/(first["slot"]+".json")).read_text())
    if (report.get("valid") is not False or report.get("outcome") != "denied"
            or report.get("dispatchViolation") is not True or report.get("bindingVerified") is not True):
        raise ValueError("Original denial not established")
    rows = ledger_rows(plan["baseline"]["last"])
    counts = Counter(r[4] for r in rows)
    if (counts != {"memory":7,"tutor":3}
            or any(r[5] in ("reserved","dispatched") for r in rows)):
        raise ValueError("Unexpected original dispatches")
    return plan, first, report


def resume_binding():
    plan, first, report = original_failure()
    archive = ORIGINAL/"instrumentation-source.tar.gz"
    if file_hash(archive) != "61e8b81d51bec9dbd41c460d74a3b474becf16a928db39217e7a5994231abbc2":
        raise ValueError("Original archive changed")
    return dict(plan=file_hash(ORIGINAL/"plan.json"), seal=file_hash(ORIGINAL/"seal.json"),
                report=file_hash(ORIGINAL/(first["slot"]+".json")), archive=file_hash(archive))


def prepare_resume():
    plan, first, _ = original_failure()
    binding = resume_binding()
    snap = ledger()
    if snap["counts"] != dict(BASELINE["counts"], memory=3235, tutor=528):
        raise ValueError("Unexpected reconciled counts")
    BASE.mkdir(mode=0o700)
    for name in ("memory","credentials","review"):
        (BASE/name).mkdir(mode=0o700)
    (BASE/"cost.sqlite").symlink_to((OLD/"cost.sqlite").resolve())
    for name in ("plan.json","pilot.json","manifest-setup.json"):
        shutil.copyfile(ORIGINAL/name,BASE/name)
        (BASE/name).chmod(0o600)
    for name in ("web-on","web-off"):
        shutil.copytree(ORIGINAL/name,BASE/name)
    for name in ("trace-salt","memory/proxy"):
        write_private(BASE/name,secrets.token_hex(32))
    for name in ("hindsight-status","embedding-timings"):
        write_private(BASE/name,"")
    private_json(BASE/"resume-plan.json", dict(run=plan["run"], baseline=snap,
                 slots=plan["slots"][1:], predecessor=binding))
    native.HOME, native.PORT = BASE/"native-pg", 20449
    native.prepare()
    d.cluster(native.HOME,native.PORT,False)
    for home, port in ((BASE/"native-A",19749),(BASE/"native-D",19949)):
        d.provision_courses(home,port)


def seal_resume():
    check_resume_plan()
    private_json(BASE/"resume-seal.json", dict(source=fingerprint(),
                 plan=file_hash(BASE/"resume-plan.json")))
    print("Continuation sealed", resume_hash())


def resume_hash():
    return file_hash(BASE/"resume-seal.json")


def check_resume_plan():
    plan, first, _ = original_failure()
    resumed = json.loads((BASE/"resume-plan.json").read_text())
    if (resumed["run"] != plan["run"] or resumed["slots"] != plan["slots"][1:]
            or resumed["predecessor"] != resume_binding() or resumed["baseline"] != ledger()
            or (BASE/"cost.sqlite").resolve() != (OLD/"cost.sqlite").resolve()
            or list(BASE.glob("*.start"))):
        raise ValueError("Continuation drift or already started")
    if (json.loads((BASE/"plan.json").read_text()) != plan
            or (BASE/"pilot.json").read_bytes() != (ORIGINAL/"pilot.json").read_bytes()):
        raise ValueError("Copied plan or policy changed")
    d.validate_billing_run(json.loads((BASE/"pilot.json").read_text())["run"], OLD/"cost.sqlite")
    return resumed


def check_resume():
    plan = check_resume_plan()
    seal = json.loads((BASE/"resume-seal.json").read_text())
    if seal != dict(source=fingerprint(),plan=file_hash(BASE/"resume-plan.json")):
        raise ValueError("Continuation source drift")
    return plan

def main():
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare",action="store_true")
    mode.add_argument("--seal",action="store_true")
    mode.add_argument("--check",action="store_true")
    mode.add_argument("--approve")
    mode.add_argument("--prepare-resume",action="store_true")
    mode.add_argument("--seal-resume",action="store_true")
    mode.add_argument("--check-resume",action="store_true")
    mode.add_argument("--approve-resume")
    mode.add_argument("--prepare-bundle",action="store_true")
    mode.add_argument("--seal-bundle",action="store_true")
    mode.add_argument("--check-bundle",action="store_true")
    mode.add_argument("--approve-bundle")
    args = p.parse_args()
    if args.prepare_bundle:
        prepare()
    elif args.seal_bundle:
        seal()
    elif args.check_bundle:
        validate(sealed=(BASE/"seal.json").exists())
        digest = hashlib.sha256(json.dumps(fingerprint(),sort_keys=True).encode()).hexdigest()
        print("Bundle check passed; candidate fingerprint",digest)
    elif args.approve_bundle:
        run(args.approve_bundle)
    elif args.prepare:
        prepare()
    elif args.seal:
        seal()
    elif args.prepare_resume:
        prepare_resume()
        print("Continuation prepared offline")
    elif args.seal_resume:
        seal_resume()
    elif args.check_resume:
        check_resume()
        print("Continuation check passed",resume_hash())
    elif args.approve_resume:
        run(args.approve_resume, resume=True)
    elif args.check:
        validate()
        print("Comparison check passed",seal_hash())
    else:
        run(args.approve)


if __name__ == "__main__":
    main()
