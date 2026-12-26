"""Offline dry2 Memory/Profile probe. No browser, model or paid requests."""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from uuid import uuid4

from latency_block import LL, ROOT, filtered, private_json, start_process, stop, wait_http
from latency_native_memory import HOME, PORT, ctl, prepare, write_private

BASE = LL / "dry2"
SANDBOX = '(version 1)(allow default)(deny network-outbound)(allow network-outbound (remote ip "localhost:*"))(allow network-outbound (remote unix))'


def client_probe(arm):
    from services.courses.companion_client import Companion, CompanionError
    from services.common.course_timing import trace
    subject = os.environ["COURSES_PROBE_SUBJECT"]
    session = str(uuid4())
    client = Companion("a", "demo", subject, "tutor", None, session)
    results = []
    try:
        # Same new synthetic stimulus in both arms. No manual profile writes.
        for text in ("Я занимаюсь виолончелью по выходным.",
                     "Уточню, я учусь играть на виолончели каждый четверг."):
            client.write(str(uuid4()), str(uuid4()), "user", text, datetime.now(UTC).isoformat())
        for _ in range(2):
            start = time.monotonic()
            try:
                with trace("courses", uuid4().hex):
                    result = client.context("When do I practise the cello?")
                status = result.get("coverage", {}).get("semantic", "unknown")
                elapsed = round((time.monotonic()-start)*1000, 1)
                checks = []
                references = []
                ref = client.check_reference()
                for _ in range(3):
                    fresh = Companion("a", "demo", subject, "tutor", None, session)
                    tick = time.monotonic()
                    valid = fresh.valid(result["packet_id"])
                    checks.append(dict(valid=valid, ms=round((time.monotonic()-tick)*1000, 1)))
                    tick = time.monotonic()
                    valid = fresh.validate_reference(ref, result["packet_id"])
                    references.append(dict(valid=valid, ms=round((time.monotonic()-tick)*1000, 1)))
                results.append(dict(semantic=status, ms=elapsed, freshValid=checks, referenceValid=references))
            except CompanionError as error:
                results.append(dict(error="http_" + str(error.status)))
    except CompanionError as error:
        results.append(dict(error="http_" + str(error.status)))
    print(json.dumps(dict(arm=arm, reads=results)))


def worker():
    import ctypes
    lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
    lib.sandbox_check.restype = ctypes.c_int
    if lib.sandbox_check(os.getpid(), b"network-outbound", 0) != 1:
        raise ValueError("OS outbound sandbox required")
    env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR","COURSES_LATENCY_DRY",
           "COURSES_LATENCY_DRY_DIR","COURSES_LATENCY_NATIVE_MEMORY",
           "COURSES_LATENCY_NATIVE_DSN_FILE","COURSES_ROUTER_ENV","COURSES_PROBE_OWNER",
           "COURSE_PILOT_TRACE_SALT") if k in os.environ}
    env.update(COURSES_LATENCY_MEMORY_PARALLEL="1", COURSE_SEARCH_TIMEOUT="2",
               COURSES_CONTEXT_TIMEOUT="15", COURSES_TIMINGS="1", COURSE_VOICE_TIMINGS="1",
               PYTHONDONTWRITEBYTECODE="1")
    import uuid
    owner = env["COURSES_PROBE_OWNER"]
    if str(uuid.UUID(owner)) != owner:
        raise ValueError("Invalid probe owner")
    names = ("persea-latency5-dry-hs", "persea-latency5-dry-pg",
             "persea-latency5-dry-stub", "persea-latency5-dry-net")
    for name in names:
        if subprocess.run(["docker","inspect",name], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0:
            raise ValueError("Existing dry resource; refusing to start")
    memory = start_process([sys.executable, str(ROOT / "scripts/course-pilot/latency_memory.py"),
                            "--start", "--allow-paid"], env, ROOT, BASE / "spans.jsonl")
    old = serial = None
    try:
        wait_http(memory, 19942, "/health/ready", 360)
        wait_http(memory, 19941, "/health", 180)
        deadline = time.monotonic() + 60
        while not (BASE / "memory/client.json").exists():
            if memory.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Memory configuration unavailable")
            time.sleep(.2)
        source = json.loads((BASE / "memory/client.json").read_text())
        native = json.loads((HOME / "credentials.json").read_text())
        # Source code for the serial historical service remains a separate tree.
        baseline = LL / "baseline-next"
        pw = (BASE / "memory/password").read_text().strip()
        aenv = {k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","PYTHONDONTWRITEBYTECODE") if k in env}
        aenv.update(COMPANION_SERVICE="memory", DATABASE_URL=native["memory"],
                    HINDSIGHT_API_URL="http://127.0.0.1:19941",
                    MEMORY_COURSE_PARALLEL_READ="0", PYTHONPATH=str(baseline),
                    MEMORY_PROFILE_ROUTES_FILE=str(BASE / "memory/profile.json"),
                    PROFILE_MEMORY_ROUTES_FILE=str(BASE / "memory/memory.json"),
                    USER_PROFILE_API_URL="http://127.0.0.1:19943",
                    MEMORY_API_URL="http://127.0.0.1:19742", COURSES_TIMINGS="1",
                    MEMORY_READ_POOL_SIZE="8", MEMORY_COURSE_POOL_SIZE="4",
                    PROFILE_CREDENTIAL_POOL_SIZE="4", PROFILE_REUSE_VIEW_GATE="1",
                    COURSE_PROFILE_KEEPALIVE="1", COURSES_CONTEXT_TIMEOUT="15",
                    COURSE_SEARCH_TIMEOUT="2",
                    COURSE_VOICE_TIMINGS="1", COURSE_PILOT_TRACE_SALT=env["COURSE_PILOT_TRACE_SALT"],
                    HINDSIGHT_FENCE_DATABASE_URL=f"postgresql://companion_hindsight:h{pw}@127.0.0.1:19939/companion_hindsight")
        old = start_process([str(BASE / "memory/venv/bin/python"), "-m", "uvicorn",
                             "services.common.python_app:create_app", "--factory",
                             "--host", "127.0.0.1", "--port", "19742", "--no-access-log"],
                            aenv, baseline, BASE / "spans.jsonl")
        wait_http(old, 19742)
        for arm, port in (("A",19742),("D",19942)):
            cfg = json.loads(json.dumps(source))
            cfg["a"]["memory"] = f"http://127.0.0.1:{port}"
            config = BASE / "memory" / ("probe-" + arm + ".json")
            private_json(config, cfg)
            probe_env = {k:env[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in env}
            probe_env.update(COURSES_COMPANION_CONFIG=str(config), COURSES_PROBE_SUBJECT=str(uuid4()),
                             PYTHONPATH=str(ROOT), COURSES_TIMINGS="1", COURSES_CONTEXT_TIMEOUT="15",
                             COURSE_PILOT_TRACE_SALT=env["COURSE_PILOT_TRACE_SALT"])
            result = subprocess.run([str(ROOT / ".venv/bin/python"), __file__, "--client", arm],
                                    env=probe_env, cwd=ROOT, capture_output=True, check=True, timeout=180)
            # Timings are written to stdout before the one JSON result.
            lines = result.stdout.decode("utf-8").splitlines()
            if not lines:
                raise ValueError("Missing probe result")
            data = json.loads(lines[-1])
            if not isinstance(data, dict) or data.get("arm") != arm or not isinstance(data.get("reads"), list):
                raise ValueError("Invalid probe result")
            spans = [filtered(line) for line in lines[:-1]]
            if any(span is None for span in spans):
                raise ValueError("Unexpected probe output")
            with (BASE / "spans.jsonl").open("a") as log:
                for span in spans:
                    print(json.dumps(span, separators=(",", ":")), file=log)
            private_json(BASE / ("probe-" + arm + ".json"), data)
            print(json.dumps(data), flush=True)
    finally:
        if serial: stop(serial)
        if old: stop(old)
        stop(memory)
        for name in names[:3]:
            label = subprocess.run(["docker","inspect","--format",
                '{{index .Config.Labels "persea.probe"}}',name], capture_output=True, text=True)
            if label.returncode == 0 and label.stdout.strip() == owner:
                subprocess.run(["docker","stop",name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        label = subprocess.run(["docker","network","inspect","--format",
            '{{index .Labels "persea.probe"}}',names[3]], capture_output=True, text=True)
        if label.returncode == 0 and label.stdout.strip() == owner:
            subprocess.run(["docker","network","rm",names[3]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--client", choices=("A","D"))
    p.add_argument("--worker", action="store_true")
    p.add_argument("--dry2", action="store_true")
    p.add_argument("--resume-dry2", action="store_true")
    p.add_argument("--inspect-dry2", action="store_true")
    args = p.parse_args()
    if args.client:
        client_probe(args.client)
    elif args.worker:
        worker()
    elif args.dry2 or args.resume_dry2 or args.inspect_dry2:
        if sum((args.dry2, args.resume_dry2, args.inspect_dry2)) != 1:
            p.error("Choose one dry operation")
        if args.dry2:
            BASE.mkdir(mode=0o700)
            (BASE / "memory").mkdir(mode=0o700)
            write_private(BASE / "memory/proxy", os.urandom(32).hex())
            write_private(BASE / "router.env", "OPENROUTER_API_KEY=offline\n")
        elif args.inspect_dry2:
            import socket
            if (not (BASE / "probe-run-1").is_dir() or list(BASE.glob("probe-*.json"))
                or any((BASE / "memory" / ("probe-" + arm + ".json")).exists() for arm in ("A", "D"))
                or (HOME / "data/postmaster.pid").exists() or (HOME / ".provisioned").exists()):
                raise ValueError("Inspection requires archived results and stopped native database")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", PORT))
            ctl("-l", HOME / "pg.log", "-o",
                f"-h 127.0.0.1 -p {PORT} -c unix_socket_directories= -c track_commit_timestamp=on -c max_prepared_transactions=32",
                "-w", "start")
            try:
                private_json(HOME / ".provisioned", dict(data=str(HOME / "data"), port=PORT,
                    pid=int((HOME / "data/postmaster.pid").read_text().splitlines()[0]), version=17))
            except BaseException:
                ctl("-m", "fast", "-w", "stop")
                raise
        elif (not (BASE / "startup-failure-1").is_dir() or list(BASE.glob("probe-*.json"))
              or (BASE / "native-pg").exists()):
            raise ValueError("Dry resume requires archived startup failure and no probe results")
        if not args.inspect_dry2:
            prepare()
        env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
        env.update(COURSES_LATENCY_DRY="1", COURSES_LATENCY_DRY_DIR="dry2",
                   COURSES_LATENCY_NATIVE_MEMORY="1",
                   COURSES_LATENCY_NATIVE_DSN_FILE=str(HOME / "credentials.json"),
                   COURSES_PROBE_OWNER=str(uuid4()),
                   COURSE_PILOT_TRACE_SALT=os.urandom(32).hex(),
                   COURSES_ROUTER_ENV=str(BASE / "router.env"))
        try:
            subprocess.run(["/usr/bin/sandbox-exec", "-p", SANDBOX, sys.executable, __file__, "--worker"],
                           env=env, cwd=ROOT, check=True)
        finally:
            ctl("-m", "fast", "-w", "stop")
    else:
        p.error("Explicit offline mode required")


if __name__ == "__main__":
    main()
