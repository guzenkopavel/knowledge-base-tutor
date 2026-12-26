"""A bounded, single-use cold A/D diagnostic. Preparation never calls a model."""
import argparse
import hashlib
import json
import math
import os
import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4, uuid5

ROOT = Path(__file__).resolve().parents[2]
LL = Path.home() / ".local/share/persea-tts-pilot/ll5"
BASE = LL / ("dry1" if os.getenv("COURSES_LATENCY_DRY") == "1" else "block1")
OLD = LL.parent
EXPECTED = {"G": 455, "X": 459, "F": 452, "tutor": 512, "grader": 2266, "memory": 3193}
EXTRA = {"G": 4, "X": 4, "F": 4, "tutor": 16, "grader": 0, "memory": 96}
PORTS = (19742, 19750, 19762, 19764, 19939, 19940, 19941, 19942, 19943,
         19944, 19945, 19946, 19950, 19962, 19964)


def ledger(path=None):
    path = (path or OLD / "cost.sqlite").resolve(strict=True)
    with sqlite3.connect("file:" + str(path) + "?mode=ro", uri=True) as db:
        counts = dict(db.execute("SELECT route,count(*) FROM dispatch WHERE state!='unsent' GROUP BY route"))
        pending = db.execute("SELECT count(*) FROM dispatch WHERE state IN ('reserved','dispatched')").fetchone()[0]
        row = db.execute("SELECT through_id,router_micro,xai_bound FROM billing_window ORDER BY seq DESC LIMIT 1").fetchone()
        if not row or pending:
            raise ValueError("Unsettled ledger")
        tail = db.execute("""SELECT coalesce(sum(coalesce((m.nano+999)/1000,d.actual,d.reserve)),0)
            FROM dispatch d LEFT JOIN memory_receipt m USING(run,slot,ordinal)
            WHERE d.rowid>? AND d.state!='unsent'""", (row[0],)).fetchone()[0]
        return dict(counts=counts, spent=int(row[1]+row[2]+tail), through=row[0],
                    last=db.execute("SELECT max(rowid) FROM dispatch").fetchone()[0])


def plan(run):
    seed = UUID(run)
    rows = []
    for i, profile in enumerate("LGXF"):
        for arm in ("AD" if i % 2 == 0 else "DA"):
            slot = uuid5(seed, f"{profile}/{arm}")
            rows.append(dict(slot=str(slot), subject=str(uuid5(slot, "subject")),
                             profile=profile, arm=arm, kind="personal", start="first", run=1))
    return rows


def dry_plan(run):
    seed = UUID(run)
    return [dict(slot=str(slot := uuid5(seed, arm)), subject=str(uuid5(slot, "subject")),
                 profile="L", arm=arm, kind="personal", start="first", run=1) for arm in "ABCD"]


def config(old, snapshot):
    if snapshot["counts"] != EXPECTED or snapshot["spent"] != 2297753:
        raise ValueError("Ledger changed; obtain a new approved calculation")
    out = json.loads(json.dumps(old))
    for route in EXPECTED:
        policy = out["profiles"][route] if route in "GXF" else out[route]
        n = EXPECTED[route] + EXTRA[route]
        policy["requests"] = n
        policy["microUsd"] = n * policy["perRequest"]
    if out["total"] != 10_000_000:
        raise ValueError("Global ceiling changed")
    return out


def private_json(path, obj):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())


def prepare():
    snap = ledger()
    old = json.loads((OLD / "pilot.json").read_text())
    cfg = config(old, snap)
    if BASE.exists() and (set(x.name for x in BASE.iterdir()) != {"memory"} or
                          not set(x.name for x in (BASE / "memory").iterdir()) <= {"derived", "venv"}):
        raise ValueError("Block already exists; never overwrite a registered block")
    BASE.mkdir(mode=0o700, exist_ok=True)
    (BASE / "memory").mkdir(mode=0o700, exist_ok=True)
    (BASE / "review").mkdir(mode=0o700)
    (BASE / "cost.sqlite").symlink_to((OLD / "cost.sqlite").resolve())
    private_json(BASE / "pilot.json", cfg)
    run = str(uuid4())
    private_json(BASE / "plan.json", dict(run=run, baseline=snap, slots=plan(run)))
    for path in (BASE / "trace-salt", BASE / "memory/proxy"):
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(os.urandom(32).hex())
    subprocess.run([sys.executable, str(ROOT / "scripts/course-pilot/latency_memory.py")],
                   check=True, stdout=subprocess.DEVNULL)
    env = dict(os.environ, VITE_COURSES_LIVE_PREPARE="1")
    subprocess.run([str(ROOT / "node_modules/.bin/vite"), "build", "--outDir", str(BASE / "web-on")],
                   cwd=ROOT / "apps/courses-web", env=env, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print("Prepared immutable cold block; no paid requests")



def tree_hash(root, folders):
    h = hashlib.sha256()
    suffixes = {".py", ".ts", ".tsx", ".js", ".mjs", ".sh", ".json", ".sql", ".css", ".html"}
    files = []
    for folder in folders:
        p = root / folder
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            for base, dirs, names in os.walk(p, followlinks=False):
                dirs[:] = sorted(d for d in dirs if d not in
                                 {".venv","node_modules","__pycache__", ".git", "dist"})
                files.extend(Path(base) / n for n in names if Path(n).suffix in suffixes)
    for file in sorted(files):
        h.update(str(file.relative_to(root)).encode() + b"\0")
        with file.open("rb") as f:
            for chunk in iter(lambda: f.read(1024*1024), b""):
                h.update(chunk)
    return h.hexdigest()


def fingerprint():
    folders = ("apps/courses-web/src", "apps/courses-web/tests", "services/common",
               "services/courses", "services/memory", "services/user_profile",
               "services/agent-profile/src", "services/voice-api/src",
               "services/voice-input/voice_input", "packages", "scripts/course-memory",
               "scripts/course-voice", "scripts/course-pilot", "package-lock.json")
    web = ("web-on", "web-off")
    return dict(source=tree_hash(ROOT, folders), baseline=tree_hash(LL / "baseline-observed", folders),
                baselineWeb=tree_hash(LL / "baseline-observed", ("apps/courses-web/dist/index.html",
                            "apps/courses-web/dist/assets")),
                web=tree_hash(BASE, web), config=hashlib.sha256((BASE / "pilot.json").read_bytes()).hexdigest(),
                plan=hashlib.sha256((BASE / "plan.json").read_bytes()).hexdigest())


def seal():
    validate(need_seal=False)
    if list(BASE.glob("*.start")) or (BASE / "seal.json").exists():
        raise ValueError("Block already sealed or started")
    for name, flag in (("web-on", "1"), ("web-off", "0")):
        env = dict(os.environ, VITE_COURSES_LIVE_PREPARE=flag)
        subprocess.run([str(ROOT / "node_modules/.bin/vite"), "build", "--emptyOutDir",
                        "--outDir", str(BASE / name)], cwd=ROOT / "apps/courses-web",
                       env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    private_json(BASE / "seal.json", fingerprint())
    print("Sealed source and builds; no paid requests")

def validate(need_seal=True):
    p = json.loads((BASE / "plan.json").read_text())
    if p["slots"] != plan(p["run"]) or p["baseline"] != ledger():
        raise ValueError("Plan or ledger drift")
    expected = config(json.loads((OLD / "pilot.json").read_text()), p["baseline"])
    if json.loads((BASE / "pilot.json").read_text()) != expected:
        raise ValueError("Configuration drift")
    if (BASE / "cost.sqlite").resolve() != (OLD / "cost.sqlite").resolve():
        raise ValueError("Wrong ledger")
    for path in (BASE, BASE / "memory"):
        if path.stat().st_mode & 0o777 != 0o700 or path.stat().st_uid != os.getuid():
            raise ValueError("Unsafe directory")
    if not (BASE / "web-on/index.html").is_file():
        raise ValueError("Missing build")
    if need_seal and (not (BASE / "seal.json").is_file() or
                      json.loads((BASE / "seal.json").read_text()) != fingerprint()):
        raise ValueError("Source or build drift; a new sealed block is required")
    return p


def probe_ports():
    for port in PORTS:
        with socket.socket() as s:
            s.bind(("127.0.0.1", port))
    prefix = "persea-latency5-dry" if os.getenv("COURSES_LATENCY_DRY") == "1" else "persea-latency5"
    for name in (prefix + "-pg", prefix + "-hs", prefix + "-net"):
        if subprocess.run(["docker", "inspect", name], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0:
            raise ValueError("Existing isolated Docker resource")


def stop(proc):
    if proc.poll() is None:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()


COURSE_STAGES = {
    "courses": frozenset("""authorize authorize_generation previous_receipts journal journal_observe
        context validate_before style_wait model completion_http validate_completion validate_after
        prompt policy_bytes save semantic_ready semantic_empty semantic_unavailable semantic_disabled
        companion_operator companion_memory companion_agent bytes_scene bytes_style bytes_activeExercise
        bytes_facts bytes_disputed bytes_commitments bytes_history""".split()),
    "memory": frozenset("authorize assemble recheck capture recall serial_search join_search cold_bank_wait history facts_and_commitments".split()),
}
VOICE_STAGES = frozenset("""admission connectPipecat permission dispatch_permission dispatch headers slot
    release provider_pcm normalize first_send audio_end cancel synthesis vad_to_cancel vad_to_endpoint
    speaker_wait""".split())


def filtered(line):
    """Retain only known instrumentation fields, with validated types and values."""
    if not isinstance(line, str):
        return None
    prefix = next((p for p in ("course_span ", "voice_span ") if line.startswith(p)), None)
    if prefix is None:
        return None
    try:
        d = json.loads(line[len(prefix):])
        if not isinstance(d, dict) or not isinstance(d.get("stage"), str):
            return None
        ids = ("trace",) if prefix == "course_span " else ("call", "turn")
        required = "trace" if prefix == "course_span " else "call"
        if required not in d or any(not isinstance(d[k], str) or not re.fullmatch("[0-9a-f]{32}", d[k])
                                     for k in ids if k in d):
            return None
        result = {k: d[k] for k in ids if k in d}
        stage = d["stage"]
        if prefix == "course_span ":
            service = d.get("service")
            if not isinstance(service, str) or service not in COURSE_STAGES or stage not in COURSE_STAGES[service]:
                return None
            if type(d.get("ok")) is not bool:
                return None
            result.update(service=service, ok=d["ok"])
            numbers, count = ("offset_us", "duration_us"), "size"
        else:
            if stage not in VOICE_STAGES:
                return None
            numbers, count = ("offset", "duration"), "samples"
        for key in numbers:
            value = d.get(key)
            if type(value) not in (int, float) or not math.isfinite(value) or ("duration" in key and value < 0):
                return None
            result[key] = value
        if count in d:
            if type(d[count]) is not int or d[count] < 0:
                return None
            result[count] = d[count]
        result["stage"] = stage
        return result
    except (ValueError, TypeError, OverflowError):
        return None


def start_process(args, env, cwd, log):
    # Drain all output, retaining only whitelisted, pseudonymous spans.
    import threading
    proc = subprocess.Popen(args, env=env, cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, start_new_session=True, text=True)
    def drain():
        with log.open("a") as f:
            for line in proc.stdout:
                data = filtered(line.rstrip())
                if data:
                    print(json.dumps(data, separators=(",", ":")), file=f, flush=True)
                elif os.getenv("COURSES_LATENCY_DRY") == "1":
                    match = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception)):", line)
                    if match:
                        print(json.dumps({"errorType": match.group(1)}), file=f, flush=True)
    threading.Thread(target=drain, daemon=True).start()
    return proc


def wait_http(proc, port, path="/health/ready", seconds=240):
    import urllib.request
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise RuntimeError("Pilot process stopped")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=1) as r:
                if r.status == 200:
                    return
        except OSError:
            time.sleep(1)
    raise RuntimeError("Pilot startup timeout")


def load_env(path):
    # Read only the trusted owner-only shell environment. Never print it.
    raw = subprocess.check_output(["bash", "-c", 'set -a; source "$1"; env -0', "_", str(path)])
    return dict(x.split("=",1) for x in raw.decode().split("\0") if "=" in x)



def correlated(data, directory=None):
    trace = data.get("trace") or {}
    message = trace.get("message")
    call, turn = trace.get("call"), trace.get("turn")
    if not message:
        return "unknown", []
    events = []
    path = (directory or BASE) / "spans.jsonl"
    if path.exists():
        for line in path.read_text().splitlines():
            event = json.loads(line)
            if event.get("trace") == message or (call and turn and event.get("call") == call and event.get("turn") in (None, turn)):
                events.append(event)
    states = [e["stage"][9:] for e in events if e.get("stage", "").startswith("semantic_")]
    state = states[-1] if states else "unknown"
    return state, events

def wait_drain(dsn, subject, seconds=20):
    """Wait for scoped dispatch receipts only; Hindsight consolidation stays asynchronous."""
    import psycopg
    deadline = time.monotonic() + seconds
    stable = 0
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as db:
        while time.monotonic() < deadline:
            rows = dict(db.execute(
                "SELECT state,count(*) FROM memory_dispatch WHERE subject_id=%s GROUP BY state",
                (subject,)).fetchall())
            pending = sum(n for state, n in rows.items() if state not in ("committed", "revoked"))
            stable = stable + 1 if rows and not pending else 0
            if stable >= 3:
                return rows
            time.sleep(0.25)
    raise RuntimeError("Scoped dispatch did not settle; no next slot")


def run(p, dry=False):
    if not os.environ.get("COURSES_ROUTER_ENV"):
        raise ValueError("Private router configuration required")
    router = Path(os.environ["COURSES_ROUTER_ENV"]).resolve(strict=True)
    if router.stat().st_mode & 0o077:
        raise ValueError("Unsafe router configuration permissions")
    probe_ports()
    env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR","USER","SHELL") if k in os.environ}
    env.update(COURSES_LATENCY_ROOT=str(ROOT), COURSES_TTS_DIRECTORY=str(BASE),
               COURSES_ROUTER_ENV=str(router), PYTHONDONTWRITEBYTECODE="1")
    if dry:
        env["COURSES_LATENCY_DRY"] = "1"
    env["COURSES_LATENCY_MEMORY_PARALLEL"] = "1"
    review = BASE / "review"
    review.mkdir(mode=0o700, exist_ok=True)
    memory = start_process([sys.executable, str(ROOT / "scripts/course-pilot/latency_memory.py"),
                            "--start", "--allow-paid"], env, ROOT, BASE / "spans.jsonl")
    try:
        wait_http(memory, 19942, "/health/ready", 360)
        wait_http(memory, 19941, "/health", 180)
        deadline = time.monotonic() + 60
        while not (BASE / "memory/client.json").is_file():
            if memory.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Memory operator unavailable")
            time.sleep(.2)
        with socket.create_connection(("127.0.0.1", 19945), timeout=2):
            pass
        source = json.loads((BASE / "memory/client.json").read_text())
        source["a"]["memory"] = "http://127.0.0.1:19742"
        private_json(BASE / "memory/client-A.json", source)
        source["a"]["memory"] = "http://127.0.0.1:19946"
        private_json(BASE / "memory/client-C.json", source)
        # A and D use the same isolated Memory database, with disjoint subjects.
        # A runs the frozen Memory HTTP code with serial reads.
        pw = (BASE / "memory/password").read_text().strip()
        dburl = "postgresql://companion_memory:m" + pw + "@127.0.0.1:19939/companion_memory"
        aenv = {k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","PYTHONDONTWRITEBYTECODE") if k in env}
        aenv.update(COMPANION_SERVICE="memory", DATABASE_URL=dburl,
                    COURSE_MEMORY_DB_PORT="19939", HINDSIGHT_API_URL="http://127.0.0.1:19941",
                    MEMORY_COURSE_PARALLEL_READ="0", PYTHONPATH=str(LL / "baseline-observed"),
                    MEMORY_PROFILE_ROUTES_FILE=str(BASE / "memory/profile.json"),
                    PROFILE_MEMORY_ROUTES_FILE=str(BASE / "memory/memory.json"),
                    USER_PROFILE_API_URL="http://127.0.0.1:19943",
                    MEMORY_API_URL="http://127.0.0.1:19742", COURSES_TIMINGS="1",
                    MEMORY_READ_POOL_SIZE="8", MEMORY_COURSE_POOL_SIZE="4",
                    PROFILE_CREDENTIAL_POOL_SIZE="4", PROFILE_REUSE_VIEW_GATE="1",
                    COURSE_PROFILE_KEEPALIVE="1", COURSES_CONTEXT_TIMEOUT="15")
        fence = "postgresql://companion_hindsight:h" + pw + "@127.0.0.1:19939/companion_hindsight"
        aenv["HINDSIGHT_FENCE_DATABASE_URL"] = fence
        oldmem = start_process([str(BASE / "memory/venv/bin/python"), "-m", "uvicorn",
                               "services.common.python_app:create_app", "--factory",
                               "--host", "127.0.0.1", "--port", "19742", "--no-access-log"],
                              aenv, LL / "baseline-observed", BASE / "spans.jsonl")
        serial_env = dict(aenv, PYTHONPATH=str(ROOT), MEMORY_COURSE_PARALLEL_READ="0",
                          MEMORY_API_URL="http://127.0.0.1:19946")
        serial = start_process([str(BASE / "memory/venv/bin/python"), "-m", "uvicorn",
                                "services.common.python_app:create_app", "--factory",
                                "--host", "127.0.0.1", "--port", "19946", "--no-access-log"],
                               serial_env, ROOT, BASE / "spans.jsonl")
        try:
            wait_http(oldmem, 19742)
            wait_http(serial, 19946)
            for row in p["slots"]:
                slot = row["slot"]
                marker = BASE / (slot + ".start")
                if marker.exists() or (BASE / (slot + ".json")).exists():
                    raise ValueError("Slot already started")
                stack = start_process(["bash", str(ROOT / "scripts/course-pilot/latency-stack.sh"),
                                       "--allow-paid", row["arm"]], env, ROOT, BASE / "spans.jsonl")
                try:
                    port = 19750 if row["arm"] == "A" else 19950
                    wait_http(stack, port)
                    with marker.open("x") as f:
                        f.write(str(time.time_ns()))
                        f.flush()
                        os.fsync(f.fileno())
                    home = (("native-A" if row["arm"] == "A" else "native") if dry
                            else ("native-canonical-A" if row["arm"] == "A" else "native-canonical-D"))
                    client = load_env((LL / home) / "local.env")
                    browser = {k:client[k] for k in ("COURSES_DSN",)}
                    browser.update({k:env[k] for k in ("HOME","PATH","COURSES_TTS_DIRECTORY")})
                    if dry:
                        browser["COURSES_LATENCY_DRY"] = "1"
                    browser.update(COURSES_TTS_ISOLATED="1", COURSES_MV_TEST="1",
                                   COURSES_ENGINE="reference", COURSES_COMPANION_CONFIG=str(BASE / "memory" /
                                       ("client-A.json" if row["arm"] == "A" else "client-C.json" if row["arm"] == "C" else "client.json")),
                                   LATENCY_ARM=row["arm"],
                                   LATENCY_START="first", LIVE_VERSION="base" if row["arm"]=="A" else "candidate",
                                   COURSES_ORIGIN=f"http://127.0.0.1:{port}", LIVE_KIND="personal",
                                   LIVE_FIRST="1", LIVE_COUNT="1", PILOT_VOICE=row["profile"],
                                   PILOT_NEW_SUBJECT=row["subject"], PILOT_SLOT_1=slot,
                                   COURSE_PILOT_TRACE_SALT=(BASE / "trace-salt").read_text(),
                                   COURSE_PILOT_ACOUSTIC_REVIEW=str(review),
                                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
                    result = subprocess.run(["node", "--import", "tsx", "apps/courses-web/tests/live-dialogue.ts"],
                                            cwd=ROOT, env=browser, capture_output=True, timeout=480)
                    if result.returncode:
                        raise RuntimeError("Browser failed; slot remains started")
                    data = json.loads(result.stdout)
                    binding_ok = data.get("binding") == {"profile":row["profile"],"slot":slot}
                    data["bindingVerified"] = binding_ok
                    state, events = correlated(data)
                    data["semanticState"] = state
                    data["semanticAvailable"] = state in ("ready", "empty")
                    private_json(BASE / (slot + ".json"), dict(slot=slot, observation=data, spans=events))
                    if dry:
                        print("Dry arm", row["arm"], "browser stage", data.get("stage"),
                              "outcome", data.get("outcome"), "binding", binding_ok,
                              "http", data.get("httpFailure"), "semantic", state,
                              "context", any(e.get("stage") == "context" for e in events), flush=True)
                        if data.get("stage") != "message" or data.get("httpFailure") != 503:
                            raise RuntimeError("Unexpected dry failure; inspect observations")
                    elif (not binding_ok or data.get("outcome") != "ok" or not data.get("fullCursor")
                            or not data.get("semanticMatch") or state != "ready"
                            or data.get("acoustic") != "verified"):
                        raise RuntimeError("Incomplete observation; no retry")
                except BaseException:
                    if marker.exists() and not (BASE / (slot + ".json")).exists():
                        private_json(BASE / (slot + ".json"), dict(slot=slot, outcome="unknown"))
                    raise
                finally:
                    try:
                        if marker.exists():
                            if client is None:
                                raise RuntimeError("Cannot verify dispatch drain")
                            drain = wait_drain(client["COURSES_DSN"], row["subject"])
                            private_json(BASE / (slot + ".drain.json"), drain)
                    finally:
                        stop(stack)
                        try:
                            private_json(BASE / (slot + ".accounting.json"), ledger(BASE / "cost.sqlite"))
                        except (ValueError, sqlite3.Error):
                            private_json(BASE / (slot + ".accounting.json"), {"status": "unknown"})
        finally:
            stop(serial)
            stop(oldmem)
    finally:
        stop(memory)
        try:
            private_json(BASE / "accounting-final.json", ledger(BASE / "cost.sqlite"))
        except (ValueError, sqlite3.Error):
            private_json(BASE / "accounting-final.json", {"status": "unknown"})
        # Only the dedicated resources created by this run may be stopped.
        prefix = "persea-latency5-dry" if dry else "persea-latency5"
        for name in (prefix + "-hs", prefix + "-pg"):
            subprocess.run(["docker", "stop", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=("prepare", "seal", "check", "run", "dry", "dry-worker"))
    ap.add_argument("--allow-paid", action="store_true")
    a = ap.parse_args()
    if a.action == "dry":
        # Copy the ledger with SQLite's consistent backup API. Never open the
        # live ledger for writing and never read real provider credentials.
        dry = LL / "dry1"
        if dry.exists():
            raise ValueError("Dry directory already exists; inspect before repeating")
        dry.mkdir(mode=0o700)
        (dry / "memory").mkdir(mode=0o700)
        with sqlite3.connect("file:" + str((OLD / "cost.sqlite").resolve()) + "?mode=ro", uri=True) as src:
            with sqlite3.connect(dry / "cost.sqlite") as dst:
                src.backup(dst)
        (dry / "cost.sqlite").chmod(0o600)
        run_id = str(uuid4())
        rows = dry_plan(run_id)
        real = json.loads((LL / "block1/plan.json").read_text())["slots"]
        if {r["slot"] for r in rows} & {r["slot"] for r in real} or {r["subject"] for r in rows} & {r["subject"] for r in real}:
            raise ValueError("Dry subjects overlap paid plan")
        private_json(dry / "plan.json", dict(run=run_id, slots=rows))
        (dry / "trace-salt").write_text(os.urandom(32).hex())
        (dry / "trace-salt").chmod(0o600)
        for name, flag in (("web-on", "1"), ("web-off", "0")):
            env = dict(os.environ, VITE_COURSES_LIVE_PREPARE=flag)
            subprocess.run([str(ROOT / "node_modules/.bin/vite"), "build", "--outDir", str(dry / name)],
                           cwd=ROOT / "apps/courses-web", env=env, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cfg = json.loads((LL / "block1/pilot.json").read_text())
        for route in EXPECTED:
            policy = cfg["profiles"][route] if route in "GXF" else cfg[route]
            policy["requests"] = EXPECTED[route]
            policy["microUsd"] = EXPECTED[route] * policy["perRequest"]
        private_json(dry / "pilot.json", cfg)
        (dry / "router.env").write_text("OPENROUTER_API_KEY=offline\nXAI_API_KEY=offline\nOPENROUTER_LLM_MODEL=deepseek/deepseek-v4.1-flash-1214\n")
        (dry / "router.env").chmod(0o600)
        (dry / "memory/proxy").write_text(os.urandom(32).hex())
        (dry / "memory/proxy").chmod(0o600)
        env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR","USER","SHELL") if k in os.environ}
        env.update(COURSES_LATENCY_DRY="1", COURSES_ROUTER_ENV=str(dry / "router.env"))
        profile = '(version 1)(allow default)(deny network-outbound)(allow network-outbound (remote ip "localhost:*"))(allow network-outbound (remote unix))'
        subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, sys.executable, __file__, "dry-worker"],
                       env=env, check=True)
    elif a.action == "dry-worker":
        import ctypes
        lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
        lib.sandbox_check.restype = ctypes.c_int
        if os.getenv("COURSES_LATENCY_DRY") != "1" or lib.sandbox_check(os.getpid(), b"network-outbound", 0) != 1:
            raise ValueError("Dry worker requires OS outbound sandbox")
        subprocess.run([sys.executable, str(ROOT / "scripts/course-pilot/latency_memory.py")],
                       check=True, stdout=subprocess.DEVNULL)
        run(json.loads((BASE / "plan.json").read_text()), dry=True)
    elif a.action == "seal":
        seal()
    elif a.action == "prepare":
        prepare()
    elif a.action == "check":
        validate()
        probe_ports()
        print("Block and isolated ports verified; no paid requests")
    else:
        if not a.allow_paid:
            ap.error("Explicit paid authorization required")
        from latency_runner import operator_lock
        with operator_lock():
            run(validate())
