"""One-shot T012 launcher. Prepare and seal locally; explicit approval to run."""
from contextlib import closing
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from uuid import UUID, uuid4, uuid5

EXTRA = {"G": 0, "F": 0, "X": 0, "grader": 0, "memory": 248, "tutor": 84}
TARIFFS = {"memory": 22000, "tutor": 22000}
ANSWER_REASONS = {15: {"viola", "guitar", "stale_or_scene"},
                  20: {"guitar", "language", "stale_or_scene"},
                  21: {"current_guitar", "former_not_current", "stale_or_scene"},
                  23: {"former_viola", "current_guitar", "stale_or_scene"},
                  25: {"promise", "two", "short", "weather", "scene_isolation"}}


def switches(arm):
    if arm not in ("A", "D"):
        raise ValueError("Unknown arm")
    flag = "1" if arm == "D" else "0"
    return {k: flag for k in ("MEMORY_ENGINE_WAKEUP", "MEMORY_COURSE_COLD_BANK_WAIT",
                              "COURSES_ASSESSMENT_EARLY_DISPATCH")}


def memory_switches(arm):
    return {k: v for k, v in switches(arm).items() if k.startswith("MEMORY_")}


def campaign_switches(base):
    if base.name == "dialogue3":
        return {"D": dict(switches("D"), COURSES_CONFIRMED_PREDECESSOR_DISPATCH="1")}
    return {a: switches(a) for a in "AD"}


def slots(run):
    seed = UUID(run)
    return [dict(run=run, arm=arm, slot=str(s := uuid5(seed, arm)),
                 subject=str(uuid5(s, "subject")), phase="long_dialogue")
            for arm in "AD"]


def config(snapshot, old, extra=None):
    extra = EXTRA if extra is None else extra
    if set(snapshot["counts"]) != set(EXTRA) or set(extra) != set(EXTRA) or old["total"] != 10_000_000:
        raise ValueError("Unexpected ledger or ceiling")
    if type(snapshot["spent"]) is not int or snapshot["spent"] < 0:
        raise ValueError("Invalid settled cost")
    cfg = json.loads(json.dumps(old))
    for route, allowance in extra.items():
        policy = cfg["profiles"][route] if route in ("G", "F", "X") else cfg[route]
        if route in TARIFFS and policy["perRequest"] != TARIFFS[route]:
            raise ValueError("Unexpected model tariff")
        count = snapshot["counts"][route]
        if type(count) is not int or count < 0:
            raise ValueError("Invalid count")
        if type(allowance) is not int or not 0 <= allowance <= EXTRA[route]:
            raise ValueError("Invalid remaining allowance")
        policy["requests"] = count + allowance
        policy["microUsd"] = policy["requests"] * policy["perRequest"]
    # No cloud speech is allowed in this HTTP-only dialogue.
    cfg["profiles"] = {}
    cfg["requests"] = sum(snapshot["counts"].values()) + sum(extra.values())
    maximum = sum(extra[k] * v for k, v in TARIFFS.items())
    if snapshot["spent"] + maximum > cfg["total"]:
        raise ValueError("Insufficient conservative budget")
    return cfg


def claim(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(str(time.time_ns()) + "\n")
        f.flush()
        os.fsync(f.fileno())


def check_delta(rows, billing_run, remaining):
    from collections import Counter
    counts = Counter(r[4] for r in rows)
    if (any(r[1] != billing_run or r[3] != 0 or r[5] != "unknown" for r in rows)
            or set(counts) - {"memory", "tutor"}
            or any(counts[k] > remaining[k] for k in counts)):
        raise ValueError("Unexpected or unsettled dispatch")
    return dict(counts)


def decode_result(stdout, stderr, exit_code, steps):
    """Accept a completed diagnostic only with the driver's terminal marker and full timeline."""
    import re
    try:
        records = [json.loads(line) for line in stdout.splitlines()]
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Invalid driver output") from exc
    summary = None
    if records and isinstance(records[-1], dict) and records[-1].get("type") == "summary":
        summary = records.pop()
    if len(records) != len(steps):
        raise ValueError("Incomplete driver timeline")
    clean = []
    window_index = 0
    for n, (record, (scope, _)) in enumerate(zip(records, steps), 1):
        optional_packet = (isinstance(record, dict) and record.get("status") == "unproven"
                           and record.get("errorType") == "CompanionError"
                           and record.get("failureStage") == "packet"
                           and record.get("httpStatus") in (408, 502, 503, 504))
        if (not isinstance(record, dict) or record.get("type") != "step"
                or record.get("step") != n or record.get("scope") != scope
                or record.get("status") not in ("completed", "unproven", "skipped", "confirmed")
                or ("errorType" in record and not optional_packet)):
            raise ValueError("Incomplete or invalid step")
        if "memoryState" in record and record["memoryState"] not in (None, "ready", "pending", "unavailable", "off"):
            raise ValueError("Invalid memory state")
        if "semanticState" in record and record["semanticState"] not in (
                None, "ready", "empty", "unavailable", "unproven"):
            raise ValueError("Invalid semantic state")
        if scope == "window":
            expected = ("correction", "withdrawal")[window_index]
            window_index += 1
            if record.get("window") != expected or (record["status"] == "completed"):
                raise ValueError("Invalid window")
        elif "window" in record or record["status"] == "confirmed":
            raise ValueError("Unexpected window")
        for k in ("profileBeforeCorrection", "profileAfter"):
            if k in record and (type(record[k]) is not int or not 0 <= record[k] <= 1_000_000):
                raise ValueError("Invalid profile count")
        reasons = record.get("reasons", [])
        permitted_reasons = ANSWER_REASONS.get(n, set()) | ({"withdrawal_not_confirmed"} if n in (20, 21, 23) else set())
        if (not isinstance(reasons, list) or any(not isinstance(x, str) or
                x not in permitted_reasons for x in reasons)
                or len(reasons) != len(set(reasons)) or (reasons and record["status"] != "unproven")):
            if not (reasons == ["withdrawal_not_confirmed"] and record["status"] == "skipped" and n in (20, 21, 23)):
                raise ValueError("Invalid answer evidence")
        if (record["status"] == "skipped" and "больше не играю на альте" not in steps[n - 1][1]
                and not (n in (20, 21, 23) and reasons == ["withdrawal_not_confirmed"])):
            raise ValueError("Unexpected skipped step")
        if (record["status"] == "completed" and steps[n - 1][1] and scope != "lesson"
                and record.get("semanticState") not in ("ready", "empty")):
            raise ValueError("Completed step lacks semantic evidence")
        if record["status"] == "confirmed" and not all(
                k in record for k in ("profileBeforeCorrection", "profileAfter")):
            raise ValueError("Missing window evidence")
        clean.append({k: record[k] for k in ("step", "scope", "status", "semanticState", "memoryState", "window",
                       "profileBeforeCorrection", "profileAfter", "reasons", "errorType",
                       "failureStage", "httpStatus") if k in record and
                      (optional_packet or k not in ("errorType", "failureStage", "httpStatus"))})
    if exit_code == 0 and summary is None and all(r["status"] in ("completed", "confirmed") for r in clean):
        return dict(valid=True, reason="complete", records=clean)
    if (exit_code != 1 or summary is None or summary.get("status") != "unproven"
            or not stderr.rstrip().endswith(b"AssertionError: dialogue evidence incomplete")):
        raise ValueError("Unexpected driver exit")
    failures, diagnostic = summary.get("failures"), summary.get("diagnostic")
    if not isinstance(failures, list) or not isinstance(diagnostic, list) or not (failures or diagnostic):
        raise ValueError("Missing diagnostic")
    allowed = {"window_receipt_missing", "distinct_window_missing", "window_unconfirmed",
               "profile_correction_missing", "correction_window_order_unproven",
               "withdrawal_without_confirmed_prior_window", "consolidated_semantic_missing",
               "voice_browser_evidence_required", "withdrawal_window_without_withdrawal"}
    allowed.update(f"answer_{n}_{reason}_unproven" for n, reasons in ANSWER_REASONS.items() for reason in reasons)
    allowed.update(f"step_{n}_withdrawal_not_confirmed" for n in (20, 21, 23))
    if (any(not isinstance(x, str) or not (x in {"correction_receipt_unconfirmed", "fact_receipt_scope_unconfirmed", "display_receipt_unconfirmed",
                  "memory_unavailable", "memory_pending", "memory_off", "semantic_unavailable",
                  "semantic_unproven", "semantic_empty"}) for x in failures)
            or any(not isinstance(x, str) or not (x in allowed or re.fullmatch(r"(?:evidence_mismatch|packet_unavailable)_step_[0-9]+", x))
                   for x in diagnostic)):
        raise ValueError("Unknown diagnostic")
    return dict(valid=False, reason="diagnostic_unproven", records=clean,
                failures=failures, diagnostic=diagnostic)


def partial_records(stdout, steps):
    """Keep only bounded, typed diagnostic fields after an interrupted driver."""
    result = []
    for n, line in enumerate((stdout or b"").splitlines()[:len(steps)], 1):
        try:
            record = json.loads(line)
            scope = steps[n - 1][0]
            if (record.get("type") != "step" or record.get("step") != n or record.get("scope") != scope
                    or record.get("status") not in ("completed", "confirmed", "unproven", "skipped", "not_started")):
                break
            item = dict(step=n, scope=scope, status=record["status"])
            if record.get("semanticState") in (None, "ready", "empty", "unavailable", "unproven"):
                if "semanticState" in record:
                    item["semanticState"] = record["semanticState"]
            if record.get("memoryState") in (None, "ready", "pending", "unavailable", "off") and "memoryState" in record:
                item["memoryState"] = record["memoryState"]
            if scope == "window" and record.get("window") in ("correction", "withdrawal"):
                item["window"] = record["window"]
            for k in ("profileBeforeCorrection", "profileAfter"):
                if type(record.get(k)) is int and 0 <= record[k] <= 1_000_000:
                    item[k] = record[k]
            if "errorType" in record:
                known_error = isinstance(record["errorType"], str) and record["errorType"] in {
                    "AssertionError", "ValueError", "KeyError", "TimeoutError", "HTTPStatusError",
                    "ConnectError", "ReadTimeout", "ConnectionError", "RuntimeError",
                    "TypeError", "CalledProcessError", "JSONDecodeError", "DialogueViolation", "CompanionError",
                }
                item["errorType"] = record["errorType"] if known_error else "reported_exception"
                if known_error and isinstance(record.get("failureStage"), str) and record["failureStage"] in {
                    "voice_phrase", "live_call", "voice_open", "voice_speak", "voice_playback",
                    "voice_interrupted", "voice_close", "packet",
                }:
                    item["failureStage"] = record["failureStage"]
                if known_error and type(record.get("httpStatus")) is int and record["httpStatus"] in (
                    401, 403, 404, 408, 409, 412, 429, 502, 503, 504
                ):
                    item["httpStatus"] = record["httpStatus"]
            result.append(item)
        except (ValueError, AttributeError, UnicodeError):
            break
    return result


def wait_background(dsn, subject, timeout=900):
    from latency_window_evidence import wait_background as wait
    return wait(dsn, subject, timeout=timeout)

def billing_check(path, after, billing_run, cap):
    import sqlite3
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        window = db.execute("SELECT through_id FROM billing_window ORDER BY seq DESC LIMIT 1").fetchone()
        if not window:
            raise ValueError("Missing billing window")
        missing = db.execute("""SELECT count(*) FROM dispatch d LEFT JOIN memory_receipt m
            USING(run,slot,ordinal) WHERE d.rowid>? AND d.rowid>? AND d.state!='unsent'
            AND (d.run!=? OR d.state IN ('reserved','dispatched') OR
              (d.route='memory' AND m.nano IS NULL))""", (after, window[0], billing_run)).fetchone()[0]
        if missing:
            raise ValueError("Pending or unattributed billing; reconcile before continuing")
    from latency_block import ledger
    snapshot = ledger(path)
    if snapshot["spent"] > cap:
        raise ValueError("Global budget exceeded")
    return snapshot


def reconcile(root, old, router, opening_sha):
    """Use the existing cumulative account reconciliation after the writer has stopped."""
    if hashlib.sha256((old / "start-usage").read_bytes()).hexdigest() != opening_sha:
        raise ValueError("Billing opening changed")
    # The existing reconciler checks the 90-second delay and stable double reading.
    time.sleep(95)
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
    env.update(COURSES_TTS_DIRECTORY=str(old), COURSES_TTS_CREDENTIALS=str(router),
               COURSES_ROUTER_ENV=str(router))
    proc = subprocess.run(["node", "--import", "tsx", "scripts/course-pilot/tts-reconcile.ts"],
                          cwd=root, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
    if proc.returncode:
        raise ValueError("Account reconciliation failed; no next arm")


def require_reconciled(path, last):
    import sqlite3
    with closing(sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT through_id FROM billing_window ORDER BY seq DESC LIMIT 1").fetchone()
        if not row or row[0] < last:
            raise ValueError("Account statement does not cover all dispatches")


def read_json(path):
    return json.loads(path.read_text())


def paths():
    from latency_block import LL, OLD, ROOT
    from latency_campaign import directory
    return LL, OLD, ROOT, directory()


def prior_dialogue(base):
    """Bind a new campaign to the preserved failed campaign, without reusing slots."""
    if base.name not in ("dialogue2", "dialogue3"):
        return None
    old = base.parent / ("dialogue1" if base.name == "dialogue2" else "dialogue2")
    plan = read_json(old / "plan.json")
    started = list(old.glob("*.start"))
    slots_old = plan["slots"]
    if (len(started) != 2 or len(slots_old) != 2
            or {r["arm"] for r in slots_old} != {"A", "D"}
            or not (old / "run.start").is_file()):
        raise ValueError("Unexpected previous dialogue state")
    reports = list(old.glob("*.json"))
    reports = [p for p in reports if p.stem in {r["slot"] for r in slots_old}]
    if len(reports) != 1:
        raise ValueError("Previous dialogue outcome missing")
    if base.name == "dialogue3":
        a, d = (next(r for r in slots_old if r["arm"] == arm) for arm in "AD")
        if (not (old / (a["slot"] + ".start")).is_file()
                or (old / (d["slot"] + ".start")).exists()
                or reports[0].stem != a["slot"]):
            raise ValueError("D is not an unstarted continuation")
    files = [old / "plan.json", old / "seal.json", old / "instrumentation-source.tar.gz",
             *started, *reports]
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def campaign_slots(base, run):
    if base.name != "dialogue3":
        return slots(run)
    previous = read_json(base.parent / "dialogue2/plan.json")
    if previous["run"] != run or previous["slots"] != slots(run):
        raise ValueError("Previous slot namespace changed")
    return [next(row for row in previous["slots"] if row["arm"] == "D")]


def allowances(base):
    if base.name != "dialogue3":
        return dict(EXTRA)
    old = base.parent / "dialogue2"
    prior_dialogue(base)
    plan = read_json(old / "plan.json")
    a = next(row for row in plan["slots"] if row["arm"] == "A")
    report = read_json(old / (a["slot"] + ".json"))
    used = report.get("dispatches")
    if (not isinstance(used, dict) or set(used) - {"memory", "tutor"}
            or any(type(n) is not int or not 0 <= n <= EXTRA[k] for k, n in used.items())):
        raise ValueError("Invalid prior dispatch accounting")
    from latency_block import ledger
    now = ledger()
    if any(now["counts"][k] != plan["baseline"]["counts"][k] + used.get(k, 0) for k in EXTRA):
        raise ValueError("Prior ledger does not match the A outcome")
    if now["through"] != now["last"]:
        raise ValueError("Prior billing not reconciled")
    return {k: EXTRA[k] - used.get(k, 0) for k in EXTRA}


def fingerprint(base):
    import latency_diag as d
    previous = d.BASE
    try:
        d.BASE = base
        return d.fingerprint()
    finally:
        d.BASE = previous


def prepare():
    # Operator-only. Creates a fresh isolated cluster and builds; no provider calls.
    from latency_block import ledger, private_json
    from latency_provision import write_private
    import latency_diag as d
    import latency_native_memory as native
    LL, old, root, base = paths()
    snap = ledger()
    d.validate_billing_run(read_json(old / "pilot.json")["run"], old / "cost.sqlite")
    extra = allowances(base)
    cfg = config(snap, read_json(old / "pilot.json"), extra)
    run = (read_json(base.parent / "dialogue2/plan.json")["run"]
           if base.name == "dialogue3" else str(uuid4()))
    base.mkdir(mode=0o700)  # never overwrite an earlier attempt
    for name in ("memory", "credentials", "review"):
        (base / name).mkdir(mode=0o700)
    (base / "cost.sqlite").symlink_to((old / "cost.sqlite").resolve(strict=True))
    predecessor = prior_dialogue(base)
    new_slots = campaign_slots(base, run)
    if base.name == "dialogue2":
        old_slots = read_json(base.parent / "dialogue1/plan.json")["slots"]
        if any(r["slot"] == o["slot"] or r["subject"] == o["subject"]
               for r in new_slots for o in old_slots):
            raise ValueError("Previous dialogue identity reused")
    private_json(base / "plan.json", dict(run=run, baseline=snap, slots=new_slots, predecessor=predecessor, limits=extra,
        switches=campaign_switches(base), billingOpeningSha=hashlib.sha256((old / "start-usage").read_bytes()).hexdigest()))
    private_json(base / "pilot.json", cfg)
    private_json(base / "manifest-setup.json", read_json(root / "packages/courses-contracts/manifest.a1.json"))
    for path, value in (("trace-salt", secrets.token_hex(32)), ("memory/proxy", secrets.token_hex(32)),
                        ("hindsight-status", ""), ("embedding-timings", "")):
        write_private(base / path, value)
    native.HOME, native.PORT = base / "native-pg", 20449
    native.prepare()
    d.cluster(native.HOME, native.PORT, False)
    courses = ((base / "native-D", 19949),) if base.name == "dialogue3" else (
        (base / "native-A", 19749), (base / "native-D", 19949))
    for home, port in courses:
        d.provision_courses(home, port)
    for name, flag in (("web-on", "1"), ("web-off", "0")):
        subprocess.run([str(root / "node_modules/.bin/vite"), "build", "--outDir", str(base / name)],
                       cwd=root / "apps/courses-web", env=dict(
                           {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ},
                           VITE_COURSES_LIVE_PREPARE=flag),
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Sealing is a separate explicit action after offline review.


def validate(base, *, sealed=True):
    from latency_block import ledger
    import latency_diag as d
    _, old, _, expected = paths()
    if base != expected or base.resolve(strict=True) != expected:
        raise ValueError("Wrong directory")
    for folder in (base, base / "memory", base / "credentials", base / "review"):
        st = folder.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o777 != 0o700 or folder.is_symlink():
            raise ValueError("Unsafe directory")
    plan = read_json(base / "plan.json")
    cfg = read_json(base / "pilot.json")
    old_cfg = read_json(old / "pilot.json")
    d.validate_billing_run(old_cfg["run"], old / "cost.sqlite")
    if (plan.get("predecessor") != prior_dialogue(base)
            or plan["billingOpeningSha"] != hashlib.sha256((old / "start-usage").read_bytes()).hexdigest()
            or plan["switches"] != campaign_switches(base)
            or plan.get("limits") != allowances(base)
            or plan["slots"] != campaign_slots(base, plan["run"]) or plan["baseline"] != ledger()
            or cfg != config(plan["baseline"], old_cfg, plan["limits"])
            or (base / "cost.sqlite").resolve(strict=True) != (old / "cost.sqlite").resolve(strict=True)
            or (sealed and read_json(base / "seal.json") != fingerprint(base))
            or (not sealed and (base / "seal.json").exists())
            or not all((base / name / "index.html").is_file() for name in ("web-on", "web-off"))
            or list(base.glob("*.start"))):
        raise ValueError("Plan changed or previously started")
    return plan, cfg


def cleanup(owner):
    UUID(owner)
    from latency_campaign import campaign
    prefix = "persea-latency5-" + campaign()
    for kind, name in (("container", prefix + "-hs"), ("container", prefix + "-pg"),
                       ("network", prefix + "-net")):
        fmt = '{{index .Config.Labels "persea.diag"}}' if kind == "container" else '{{index .Labels "persea.diag"}}'
        p = subprocess.run(["docker", kind, "inspect", "--format", fmt, name], capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip() == owner:
            cmd = ["docker", "stop", name] if kind == "container" else ["docker", "network", "rm", name]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def runtime_environment(base, root, router, owner):
    env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "USER") if k in os.environ}
    env.update(COURSES_LATENCY_ROOT=str(root), COURSES_TTS_DIRECTORY=str(base), COURSES_ROUTER_ENV=str(router),
               COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1", COURSES_DIALOGUE_MODE="1",
               COURSES_DIALOGUE_CAMPAIGN=base.name, COURSES_LATENCY_NATIVE_MEMORY="1",
               COURSES_DIAG_OWNER=owner, COURSES_LATENCY_NATIVE_DSN_FILE=str(base / "native-pg/credentials.json"),
               COURSES_LATENCY_MEMORY_PARALLEL="1", **memory_switches("D"),
               COURSE_SEARCH_TIMEOUT="2", COURSES_CONTEXT_TIMEOUT="15",
               COURSES_HINDSIGHT_OBSERVE_FILE=str(base / "hindsight-status"), PYTHONDONTWRITEBYTECODE="1")
    return env


def browser_environment(env, base, root, arm, dsn, origin, credentials, subject, voice_secret):
    browser = {k: env[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "COURSES_TTS_DIRECTORY",
                                  "COURSES_DIALOGUE_CAMPAIGN") if k in env}
    if browser.get("COURSES_DIALOGUE_CAMPAIGN") != base.name:
        raise ValueError("Dialogue campaign mismatch")
    browser.update(COURSES_DSN=dsn, COURSES_ORIGIN=origin, COURSES_TTS_ISOLATED="1",
        COURSES_TTS_PILOT="synthetic", COURSES_MV_TEST="1", COURSES_ENGINE="reference",
        COURSES_DIALOGUE_APPROVED="1", LATENCY_ARM=arm, LIVE_VERSION="base" if arm == "A" else "candidate",
        COURSES_COMPANION_CONFIG=str(base / "memory" / ("client-A.json" if arm == "A" else "client.json")),
        COURSE_DIALOGUE_MEMORY_DSN=credentials["memory"], COURSE_DIALOGUE_PROFILE_DSN=credentials["user-profile"],
        COURSE_DIALOGUE_SUBJECT=subject, COURSE_DIALOGUE_LOGIN_FILE=str(base / "credentials" / (subject + ".token")),
        PYTHONPATH=str(root), COURSES_VOICE_SECRET=voice_secret,
        COURSE_PILOT_TRACE_SALT=(base / "trace-salt").read_text(), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    if base.name == "dialogue3":
        if arm != "D":
            raise ValueError("Continuation permits only D")
        browser.update(switches("D"))
        browser["COURSES_CONFIRMED_PREDECESSOR_DISPATCH"] = "1"
    return browser


def run(approval):
    from latency_runner import operator_lock
    from latency_block import ledger, load_env, private_json, start_process, stop, wait_http, wait_drain
    from latency_diag_client import run as register
    from latency_compare import ledger_rows
    import latency_diag as d
    import latency_native_memory as native
    LL, old_root, root, base = paths()
    with operator_lock():
        plan, cfg = validate(base)
        seal_hash = hashlib.sha256((base / "seal.json").read_bytes()).hexdigest()
        if not secrets.compare_digest(approval, seal_hash):
            raise ValueError("Explicit seal approval required")
        router = Path(os.environ["COURSES_ROUTER_ENV"]).resolve(strict=True)
        st = router.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Private router configuration required")
        claim(base / "run.start")
        env = runtime_environment(base, root, router, plan["run"])
        native.HOME, native.PORT = base / "native-pg", 20449
        started, processes = [], []
        try:
            courses = ((base / "native-D", 19949),) if base.name == "dialogue3" else (
                (base / "native-A", 19749), (base / "native-D", 19949))
            for home, port in ((native.HOME, 20449), *courses):
                d.cluster(home, port, True)
                started.append((home, port))
            def launch(args, e, cwd):
                p = start_process(args, e, cwd, base / "spans.jsonl")
                processes.append(p)
                return p
            memory = launch([sys.executable, str(root / "scripts/course-pilot/latency_memory.py"),
                             "--start", "--allow-paid"], env, root)
            wait_http(memory, 19942, "/health/ready", 360)
            wait_http(memory, 19941, "/health", 180)
            deadline = time.monotonic() + 60
            while not (base / "memory/client.json").exists():
                if memory.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("Memory configuration unavailable")
                time.sleep(.2)
            client = read_json(base / "memory/client.json")
            client["a"]["memory"] = "http://127.0.0.1:19742"
            private_json(base / "memory/client-A.json", client)
            password = (base / "memory/password").read_text().strip()
            if base.name != "dialogue3":
                aenv = {k: env[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "PYTHONDONTWRITEBYTECODE",
                        "COURSES_HINDSIGHT_OBSERVE_FILE") if k in env}
                aenv.update(COMPANION_SERVICE="memory", COURSES_DIALOGUE_CAMPAIGN=base.name,
                    DATABASE_URL=read_json(native.HOME / "credentials.json")["memory"],
                    HINDSIGHT_API_URL="http://127.0.0.1:19941", MEMORY_COURSE_PARALLEL_READ="0",
                    **{k: plan["switches"]["A"][k] for k in memory_switches("A")},
                    PYTHONPATH=str(root / "scripts/course-pilot/hindsight_observer") + os.pathsep + str(LL / "baseline-parity"),
                    MEMORY_PROFILE_ROUTES_FILE=str(base / "memory/profile.json"),
                    PROFILE_MEMORY_ROUTES_FILE=str(base / "memory/memory.json"),
                    USER_PROFILE_API_URL="http://127.0.0.1:19943", MEMORY_API_URL="http://127.0.0.1:19742",
                    COURSES_TIMINGS="1", COURSE_VOICE_TIMINGS="1", COURSE_PILOT_TRACE_SALT=(base / "trace-salt").read_text(),
                    MEMORY_READ_POOL_SIZE="8", MEMORY_COURSE_POOL_SIZE="4", PROFILE_CREDENTIAL_POOL_SIZE="4",
                    PROFILE_REUSE_VIEW_GATE="1", COURSE_PROFILE_KEEPALIVE="1", COURSES_CONTEXT_TIMEOUT="15",
                    COURSE_SEARCH_TIMEOUT="2", HINDSIGHT_FENCE_DATABASE_URL=
                    f"postgresql://companion_hindsight:h{password}@127.0.0.1:19939/companion_hindsight")
                old = launch([str(base / "memory/venv/bin/python"), "-m", "uvicorn",
                              "services.common.python_app:create_app", "--factory", "--host", "127.0.0.1",
                              "--no-access-log", "--port", "19742"], aenv, LL / "baseline-parity")
                wait_http(old, 19742)
            previous = plan["baseline"]["last"]
            remaining = dict(plan["limits"])
            for row in plan["slots"]:
                arm, slot, subject = row["arm"], row["slot"], row["subject"]
                before = ledger()
                if before["last"] != previous or before["spent"] >= cfg["total"]:
                    raise ValueError("Ledger drift or budget exhausted")
                if not remaining["memory"] or not remaining["tutor"]:
                    raise ValueError("Model budget exhausted")
                claim(base / (slot + ".start"))
                report = dict(arm=arm, scope="text_and_simulated_cursor", valid=False, reason="startup")
                stack = None
                drained = False
                try:
                    voice_secret = secrets.token_hex(32)
                    stack_env = dict(env, COURSES_TTS_SUBJECTS=json.dumps([["a", "demo", subject]]),
                                     COURSES_COMPARE_SLOT=slot, COURSES_VOICE_SECRET=voice_secret,
                                     **plan["switches"][arm])
                    stack = launch(["bash", str(root / "scripts/course-pilot/latency-stack.sh"),
                                    "--allow-paid", arm], stack_env, root)
                    port = 19750 if arm == "A" else 19950
                    wait_http(stack, port)
                    home = base / ("native-A" if arm == "A" else "native-D")
                    dsn = load_env(home / "local.env")["COURSES_DSN"]
                    origin = f"http://127.0.0.1:{port}"
                    register(base, origin, dsn, subject, arm, slot)
                    credentials = read_json(native.HOME / "credentials.json")
                    browser = browser_environment(env, base, root, arm, dsn, origin, credentials, subject, voice_secret)
                    report["reason"] = "dialogue"
                    sys.path.insert(0, str(root / "scripts/course-pilot"))
                    from latency_dialogues import STEPS
                    try:
                        proc = subprocess.run([sys.executable, "-B", str(root / "scripts/course-pilot/latency_dialogues.py"),
                                               "--execute", "--confirm-billing"], cwd=root, env=browser,
                                              capture_output=True, timeout=7200)
                    except subprocess.TimeoutExpired as exc:
                        report["partialRecords"] = partial_records(exc.stdout, STEPS)
                        raise
                    report.update(exitCode=proc.returncode, partialRecords=partial_records(proc.stdout, STEPS))
                    # A completed diagnostic remains a nonpass. Any hard failure stops the run.
                    result = decode_result(proc.stdout, proc.stderr, proc.returncode, STEPS)
                    report.pop("partialRecords")
                    report.update(result)
                    wait_drain(dsn, subject)
                    report["background"] = wait_background(credentials["memory"], subject)
                    drained = True
                    if report["valid"]:
                        report["reason"] = "complete"
                except BaseException as error:
                    report.update(valid=False, failurePhase=report["reason"], reason="execution_unproven",
                                  errorType=type(error).__name__)
                    raise
                finally:
                    if stack:
                        stop(stack)
                    rows = ledger_rows(before["last"])
                    try:
                        counts = check_delta(rows, cfg["run"], remaining)
                        report["dispatches"] = counts
                        if drained:
                            reconcile(root, old_root, router, plan["billingOpeningSha"])
                            require_reconciled(base / "cost.sqlite", max((r[0] for r in rows), default=before["last"]))
                            report["reconciled"] = True
                        billing_check(base / "cost.sqlite", before["last"], cfg["run"], cfg["total"])
                        for k, n in counts.items():
                            remaining[k] -= n
                    except ValueError:
                        report.update(valid=False, reason="accounting_unproven")
                        raise
                    finally:
                        previous = max((r[0] for r in rows), default=before["last"])
                        report["accounting"] = d.accounting()
                        private_json(base / (slot + ".json"), report)
        finally:
            for p in reversed(processes):
                stop(p)
            for home, port in reversed(started):
                d.cluster(home, port, False)
            cleanup(plan["run"])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--campaign", choices=("dialogue1", "dialogue2", "dialogue3"), default="dialogue1")
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--prepare", action="store_true")
    group.add_argument("--check-prepared", action="store_true")
    group.add_argument("--seal", action="store_true")
    group.add_argument("--check", action="store_true")
    group.add_argument("--approve", metavar="SEAL_SHA256")
    args = p.parse_args()
    os.environ["COURSES_DIALOGUE_CAMPAIGN"] = args.campaign
    os.umask(0o077)
    if args.prepare:
        from latency_runner import operator_lock
        with operator_lock():
            prepare()
    elif args.check_prepared:
        _, _, _, base = paths()
        validate(base, sealed=False)
    elif args.seal:
        _, _, _, base = paths()
        validate(base, sealed=False)
        from latency_block import private_json
        private_json(base / "seal.json", fingerprint(base))
    elif args.check:
        _, _, _, base = paths()
        validate(base)
    else:
        run(args.approve)


if __name__ == "__main__":
    main()
