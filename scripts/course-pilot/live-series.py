"""Local paired benchmark only. See live-series.md. Never stores process output or credentials."""

import argparse
import fcntl
import hashlib
import http.client
import json
import math
import os
import platform
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOME = Path.home() / ".local/share/persea-live-dialogue"
VERSIONS = ("base", "candidate")
ENGINES = ("reference", "deeptutor")
CELLS = ("review", "auto", "role", "personal", "early", "middle", "late")
PORT = {"base": 18750, "candidate": 18850}
FLAGS = (
    "COURSES_LIVE_DIALOGUE",
    "COURSES_WARM_TUTOR",
    "COURSES_EARLY_PROOF",
    "COURSES_TUTOR_FAST",
)
ARCHIVE = "309d14fdc009e64497058350cb941a81c58abb896115a608cc058b9e4b75a5d6"
SUMS = "c3e176aca49c7f31944a4f017521ff6efc47e394527b5d223f69da2019270c3b"
MARKS = {
    "speechStart", "ticket", "socketStart", "socketOpen", "channelReady", "browserPCM",
    "openChat", "inputReady", "previousEnd",
    "content",
    "detected",
    "end",
    "final",
    "firstPCM",
    "firstScheduled",
    "interrupted",
    "listen",
    "partial",
    "receipt",
    "reply",
    "review",
    "screen",
    "sound",
    "speak",
    "start",
    "stopCall",
    "stopTrigger",
    "stopped",
    "submit",
    "verdict",
    "speechEnd",
    "interruptStart",
}
OUTCOMES = {
    "ok",
    "not_started",
    "cancelled",
    "lost",
    "text",
    "timeout",
    "denied",
    "clarify",
    "error",
}


def require(test, label):
    if not test:
        raise RuntimeError(label)


def utc():
    return datetime.now(UTC).isoformat()


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def atomic(path, text):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def tree(root, paths):
    return digest({str(f.relative_to(root)): checksum(f) for f in paths if f.is_file()})


def source(root):
    dirs = (
        "apps/courses-web/src",
        "services/courses",
        "services/common",
        "services/memory",
        "services/user_profile",
        "scripts/course-memory",
        "services/voice-input/voice_input",
        "services/voice-api/src",
        "packages",
        "scripts/course-voice",
    )
    files = [
        root / f
        for f in (
            "package-lock.json",
            "services/voice-input/uv.lock",
            "apps/courses-web/index.html",
            "apps/voice-web/public/capture-worklet.js",
        )
    ]
    for folder in dirs:
        files.extend(
            f
            for f in (root / folder).rglob("*")
            if f.suffix
            in {
                ".ts",
                ".tsx",
                ".swift",
                ".js",
                ".css",
                ".json",
                ".py",
                ".sh",
                ".sql",
                ".toml",
                ".Dockerfile",
                ".txt",
            }
            and not set(f.relative_to(root).parts)
            & {"node_modules", "__pycache__", ".venv", "dist", "tests"}
        )
    return tree(root, files)


def installed(bin_path):
    return checksum(Path(shutil.which(bin_path) or bin_path))


def binaries(root):
    chrome = Path("/Applications/Google Chrome.app/Contents")
    framework = chrome / "Frameworks/Google Chrome Framework.framework/Versions/Current"
    binaries = {name: installed(name) for name in ("node", "ffmpeg", "say")}
    for name, file in {
        "courses": root / ".venv/bin/python",
        "stt": root / "services/voice-input/.venv/bin/python",
        "speaker": root / ".venv/cv-speaker/voice.onnx",
        "whisper": root / ".venv/cv-base/weights.npz",
        "whisper_config": root / ".venv/cv-base/config.json",
        "chrome": chrome / "MacOS/Google Chrome",
        "chrome_framework": framework / "Google Chrome Framework",
    }.items():
        binaries[name] = checksum(file)
    binaries["chrome_version"] = framework.resolve().name
    binaries["system"] = (
        platform.system() + "-" + platform.release() + "-" + platform.machine()
    )
    return binaries


def build(root):
    dist = root / "apps/courses-web/dist"
    return {
        "source": source(root),
        "synth": checksum(root / ".venv/bin/course-synth") if root == ROOT else None,
        "web": tree(dist, dist.rglob("*")),
        "binaries": binaries(root),
    }


def stamp(pids):
    from dotenv import dotenv_values

    v = os.environ["LIVE_VERSION"]
    root = HOME / "source" if v == "base" else ROOT
    require(Path.cwd() == root and len(pids) == 6, "incorrect stack")
    provider = dotenv_values(os.environ["COURSES_ROUTER_ENV"])
    model = os.getenv("OPENROUTER_LLM_MODEL") or provider.get("OPENROUTER_LLM_MODEL")
    require(
        model and re.fullmatch(r"deepseek/[a-zA-Z0-9._-]{1,96}", model),
        "unexpected provider",
    )
    tutor = Path(
        os.getenv(
            "COURSES_DEEPTUTOR_ROOT", Path.home() / ".local/share/persea-deeptutor"
        )
    )
    require((tutor / "src").is_dir(), "DeepTutor not installed")
    flags = {
        f: os.environ.get(f, "unset")
        for f in (*FLAGS, "COURSES_TIMINGS", "COURSE_VOICE_TIMINGS")
    }
    require(set(flags.values()) <= {"unset", "0", "1"}, "invalid feature flags")
    meta = {
        "engine": os.environ["COURSES_ENGINE"],
        "pids": pids,
        "at": utc(),
        "build": build(root),
        "config": {
            "model": model,
            "database_port": PORT[v] - 1,
            "database_build": checksum(HOME / "native/pg/bin/postgres")
            if os.getenv("LIVE_LOCAL_PG") == "1"
            else "docker",
            "provisioner": checksum(Path(__file__).with_name("live-postgres.sh")),
            "voice_port": PORT[v] + 12,
            "voice_input_port": PORT[v] + 14,
            "context_timeout": int(os.environ["COURSES_CONTEXT_TIMEOUT"]),
            "database_timeout": int(os.environ["COURSES_DB_TIMEOUT"]),
            "flags": flags,
            "deeptutor": tree(tutor, (tutor / "src").rglob("*.py")),
            "tutorPython": checksum(tutor / "venv/bin/python"),
            "launcher": checksum(Path(__file__).with_name("live-stack.sh")),
            "runner": checksum(Path(__file__)),
        },
    }
    atomic(HOME / v / "launch.json", encode(meta))


def inputs():
    changes = ROOT / "KnowledgeBase/SDD/changes"
    feature = changes / "persea-courses-live-dialogue"
    if not feature.exists():
        (feature,) = (changes / "archive").glob("*-persea-courses-live-dialogue")
    spec = (feature / "spec.md").read_text()
    sources = {}
    for n, url, sha in re.findall(
        r"^- SRC-([2345])\. .*?\]\((.*?)\).*?SHA-256 ([a-f0-9]{64})", spec, re.MULTILINE
    ):
        require(checksum(feature / url) == sha, "source mismatch")
        sources[n] = sha
    require(len(sources) == 4, "missing source")
    require(
        checksum(HOME / "source.tar") == ARCHIVE
        and checksum(HOME / "SHA256SUMS") == SUMS,
        "archive mismatch",
    )
    for line in (HOME / "SHA256SUMS").read_text().splitlines():
        sha, path = line.split("  ", 1)
        require(checksum(HOME / "source" / path) == sha, "baseline modified")
    drivers = ROOT / "apps/courses-web/tests"
    paths = [
        drivers / ("live-" + file)
        for file in (
            "measure.ts",
            "dialogue.ts",
            "content.ts",
            "fixtures.ts",
            "observe.js",
            "timing.ts",
            "stimulus.js",
        )
    ]
    require(all(f.exists() for f in paths), "missing driver")
    return {
        "SRC": sources,
        "archive": ARCHIVE,
        "acceptance": checksum(feature / "inputs/acceptance.md"),
        "driver": tree(ROOT, paths),
        "runner": checksum(Path(__file__)),
        "verifier": checksum(Path(__file__).with_name("verify-live.mjs")),
    }


def get(port, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        c.request("GET", path)
        r = c.getresponse()
        require(r.status == 200, "endpoint not ready")
        return r.read()
    finally:
        c.close()


def launch(v, engine):
    data = json.loads((HOME / v / "launch.json").read_text())
    require(data["engine"] == engine, "wrong active engine")
    port = PORT[v]
    for pid in data["pids"]:
        os.kill(pid, 0)
    for pid, p in zip(
        [data["pids"][0], data["pids"][1], data["pids"][-1]],
        [port + 14, port + 12, port],
    ):
        require(
            subprocess.run(
                [
                    "lsof",
                    "-nP",
                    "-a",
                    "-p",
                    str(pid),
                    "-iTCP:" + str(p),
                    "-sTCP:LISTEN",
                ],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0,
            "listener mismatch",
        )
    require(
        json.loads(get(port, "/health/ready")).get("ready") is True,
        "database unavailable",
    )
    root = ROOT if v == "candidate" else HOME / "source"
    require(
        get(port, "/") == (root / "apps/courses-web/dist/index.html").read_bytes(),
        "served web mismatch",
    )
    return data


def identity(engine):
    # A missing dependency is a preflight failure, not a measured participant outcome.
    for port in range(18641, 18646):
        with socket.create_connection(("127.0.0.1", port), timeout=4):
            pass
    meta = {"inputs": inputs()}
    for v in VERSIONS:
        data = launch(v, engine)
        root = ROOT if v == "candidate" else HOME / "source"
        require(data["build"] == build(root), "build changed since launch")
        config = data["config"]
        require(
            config["runner"] == meta["inputs"]["runner"]
            and config["launcher"]
            == checksum(Path(__file__).with_name("live-stack.sh")),
            "restart launcher",
        )
        require(
            all(
                config["flags"][f] == ("1" if v == "candidate" else "unset")
                for f in FLAGS
            ),
            "nonstandard feature flags",
        )
        meta[v] = {"build": data["build"], "config": config}
    a, b = (meta[v] for v in VERSIONS)
    require(a["build"]["binaries"] == b["build"]["binaries"], "different binaries")
    require(
        all(
            a["config"][k] == b["config"][k]
            for k in (
                "model",
                "deeptutor",
                "tutorPython",
                "database_build",
                "provisioner",
            )
        ),
        "different model",
    )
    return meta


def schedule(engine, replicate_chat=False):
    for cell in CELLS if engine == "reference" else CELLS[:2]:
        step = 2 if cell in CELLS[:2] else 1
        for v in VERSIONS:
            yield cell, v, 0, 1
        for block in range(12 if replicate_chat and cell in CELLS[2:4] else 6):
            for v in VERSIONS if block % 2 == 0 else VERSIONS[::-1]:
                for i in range(1, 7, step):
                    yield cell, v, block * 6 + i, step


def metadata(engine, job):
    cell, v, start, count = job
    kind = (
        "feedback" if cell in CELLS[:2] else cell if cell in CELLS[2:4] else "interrupt"
    )
    for run in range(start or 1, (start or 1) + count):
        r = {
            "engine": engine,
            "version": v,
            "kind": kind,
            "run": run,
            "mode": "auto" if cell == "auto" else "review",
            "scenario": (("A07", "A02") if kind == "feedback" else ("hotel", "cafe"))[
                run % 2
            ],
        }
        if kind == "interrupt":
            r["phase"] = cell
        yield r


def finite(n):
    return type(n) in (float, int) and math.isfinite(n)


def sanitize(row, meta):
    require(all(row.get(k) == v for k, v in meta.items()), "wrong slot")
    require(row["outcome"] in OUTCOMES, "unknown outcome")
    marks = row["marks"]
    require(
        set(marks) <= MARKS and all(finite(n) and n >= 0 for n in marks.values()),
        "invalid marks",
    )
    gaps = row["gaps"]
    require(
        isinstance(gaps, list) and all(finite(n) and n >= 0 for n in gaps),
        "invalid gaps",
    )
    result = {**meta, "outcome": row["outcome"], "marks": marks, "gaps": gaps}
    for k in ("score", "spread", "signedStopDeltaMs", "correlation", "httpFailure"):
        if k in row:
            require(finite(row[k]), "invalid metadata")
            result[k] = row[k]
    if row.get("memory") in ("ready", "pending", "unavailable", "off"):
        result["memory"] = row["memory"]
    return result


@contextmanager
def locked(path):
    with path.open("a") as file:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield file.fileno()


def environment(v, engine):
    # Read only the generated DSN. No shell evaluation or inherited application credentials.
    from urllib.parse import urlsplit

    home = HOME / v
    cfg = (home / "local.env").read_text()
    dsn = re.search(r"^export COURSES_DSN='([^']+)'$", cfg, re.MULTILINE)[1]
    url = urlsplit(dsn)
    require(
        url.hostname == "127.0.0.1"
        and url.port == PORT[v] - 1
        and url.path == "/companion_courses",
        "wrong database",
    )
    env = {
        k: os.environ[k]
        for k in ("HOME", "PATH", "TMPDIR", "LANG", "USER")
        if k in os.environ
    }
    env.update(
        COURSES_DSN=dsn,
        COURSES_HOME=str(home),
        COURSES_ENGINE=engine,
        COURSES_MV_TEST="1",
        COURSES_PILOT="1",
        COURSES_ORIGIN="http://127.0.0.1:" + str(PORT[v]),
        LIVE_VERSION=v,
    )
    return env


def driver(engine, job, lock, emit):
    _, v, start, _ = job
    meta = next(metadata(engine, job))
    env = environment(v, engine)
    env.update(
        LIVE_MODE=meta["mode"],
        LIVE_FIRST=str(start or 1),
        LIVE_PAIRS="1",
        LIVE_COUNT="1",
        LIVE_WARMUP="0" if start else "1",
        LIVE_KIND=meta["kind"],
    )
    if "phase" in meta:
        env["LIVE_PHASE"] = meta["phase"]
    path = "live-measure.ts" if meta["kind"] == "feedback" else "live-dialogue.ts"
    cmd = ["node", "--import", "tsx", "apps/courses-web/tests/" + path]
    # The child keeps the run lock if the supervisor dies before it exits.
    with subprocess.Popen(
        cmd,
        cwd=ROOT,
        env=env,
        pass_fds=(lock,),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ) as p:
        try:
            for line in p.stdout:
                emit(json.loads(line))
            return p.wait()
        except BaseException:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGTERM)
            raise


def bind(db, manifest):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS identity(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS trials(id TEXT PRIMARY KEY,engine TEXT,job TEXT,start TEXT,launch TEXT,finish TEXT,code INTEGER);
    CREATE TABLE IF NOT EXISTS observations(trial TEXT,slot INTEGER,received TEXT,data TEXT,PRIMARY KEY(trial,slot));
    """)
    db.execute("INSERT OR IGNORE INTO identity VALUES (1,?)", (encode(manifest),))
    require(
        db.execute("SELECT data FROM identity").fetchone()[0] == encode(manifest),
        "identity changed",
    )


def finish(db, key, engine, job, code):
    expected = list(metadata(engine, job))
    with db:
        for i, meta in enumerate(expected):
            if not db.execute(
                "SELECT 1 FROM observations WHERE trial=? AND slot=?", (key, i)
            ).fetchone():
                db.execute(
                    "INSERT INTO observations VALUES (?,?,?,?)",
                    (
                        key,
                        i,
                        utc(),
                        encode(dict(meta, outcome="lost", marks={}, gaps=[])),
                    ),
                )
                if code == 0:
                    code = 125
        db.execute(
            "UPDATE trials SET finish=?,code=? WHERE id=? AND finish IS NULL",
            (utc(), code, key),
        )
    return code


def recover(db):
    for key, engine, raw in db.execute(
        "SELECT id,engine,job FROM trials WHERE finish IS NULL"
    ).fetchall():
        finish(db, key, engine, json.loads(raw), -999)


def execute(db, engine, job, launch_id, lock, run=driver):
    key = encode([engine, *job])
    if db.execute("SELECT 1 FROM trials WHERE id=?", (key,)).fetchone():
        return None
    expected = list(metadata(engine, job))
    with db:
        db.execute(
            "INSERT INTO trials VALUES (?,?,?,?,?,NULL,NULL)",
            (key, engine, encode(job), utc(), launch_id),
        )
    i = 0

    def emit(raw):
        nonlocal i
        require(i < len(expected), "extra output")
        record = sanitize(raw, expected[i])
        with db:
            db.execute(
                "INSERT INTO observations VALUES (?,?,?,?)",
                (key, i, utc(), encode(record)),
            )
        i += 1

    code = -998
    try:
        code = run(engine, job, lock, emit)
    finally:
        code = finish(db, key, engine, job, code)
    return code


def export(db, folder):
    streams = {"warm": [], "warmup": [], "receipts": []}
    for key, engine, raw, begin, launcher, ended, code in db.execute(
        "SELECT * FROM trials ORDER BY rowid"
    ):
        job = json.loads(raw)
        series = "warm" if job[2] else "warmup"
        for slot, received, text in db.execute(
            "SELECT slot,received,data FROM observations WHERE trial=? ORDER BY slot",
            (key,),
        ):
            record = encode({**json.loads(text), "series": series})
            streams[series].append(record)
            streams["receipts"].append(
                encode(
                    {
                        "engine": engine,
                        "job": job,
                        "slot": slot,
                        "started": begin,
                        "launch": launcher,
                        "received": received,
                        "finished": ended,
                        "exit": code,
                        "sha256": hashlib.sha256(record.encode()).hexdigest(),
                    }
                )
            )
    for name, lines in streams.items():
        atomic(folder / (name + ".jsonl"), "".join(line + "\n" for line in lines))
    atomic(
        folder / "identity.json",
        db.execute("SELECT data FROM identity").fetchone()[0] + "\n",
    )
    return {name: len(lines) for name, lines in streams.items()}


def key_usage():
    """Optional account-side upper-level counter. No keys, responses or labels on disk."""
    import httpx
    from dotenv import dotenv_values

    path = os.getenv("COURSES_ROUTER_ENV")
    if not path:
        return None
    try:
        token = (
            os.getenv("OPENROUTER_API_KEY") or dotenv_values(path)["OPENROUTER_API_KEY"]
        )
        result = httpx.get(
            "https://openrouter.ai/api/v1/key",
            headers={"Authorization": "Bearer " + token},
            timeout=8,
            follow_redirects=False,
        )
        result.raise_for_status()
        n = result.json()["data"]["usage"]
        return n if finite(n) and n >= 0 else None
    except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
        return None


def normal_load(idle, samples):
    return (
        idle >= 40
        and len(samples) == 2
        and all(
            len(batch) == 100 and sum(batch) <= 50 and sorted(batch)[94] <= 1.5
            for batch in samples
        )
    )


def idle_capacity(load, cores):
    if load > cores:
        return None
    try:
        output = subprocess.check_output(
            ["top", "-l", "2", "-s", "1", "-n", "0"], text=True, timeout=15
        )
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
        return None
    samples = re.findall(r"([0-9.]+)% idle", output)
    return float(samples[-1]) if len(samples) >= 2 else None


def wait_for_host(folder, engine, job):
    """Sample both stacks before assigning a trial. Never discard a started run."""
    import psycopg

    while True:
        load = os.getloadavg()[0]
        cores = os.cpu_count() or 1
        idle = idle_capacity(load, cores)
        batches = []
        for version in VERSIONS if idle is not None else ():
            dsn = environment(version, engine)["COURSES_DSN"]
            with psycopg.connect(dsn, connect_timeout=5) as conn:
                batch = []
                for _ in range(100):
                    start = time.monotonic()
                    conn.execute("SELECT 1").fetchone()
                    batch.append(1000 * (time.monotonic() - start))
                batches.append(batch)
        ready = idle is not None and normal_load(idle, batches)
        with (folder / "load.jsonl").open("a") as log:
            print(
                encode(
                    {
                        "at": utc(),
                        "engine": engine,
                        "job": job,
                        "idle": idle,
                        "load1": load,
                        "cores": cores,
                        "sql": [[sum(b) / 100, sorted(b)[94]] for b in batches],
                        "ready": ready,
                    }
                ),
                file=log,
            )
        if ready:
            return
        time.sleep(12)


def run_series(folder, engine, limit, fd, replicate_chat=False):
    manifest = identity(engine)
    manifest["chatRuns"] = 72 if replicate_chat else 36
    with closing(sqlite3.connect(folder / "journal.sqlite")) as db:
        db.execute("PRAGMA synchronous=FULL")
        bind(db, manifest)
        recover(db)
        count = 0
        counter = None
        try:
            for job in schedule(engine, replicate_chat):
                key = encode([engine, *job])
                if db.execute("SELECT 1 FROM trials WHERE id=?", (key,)).fetchone():
                    continue
                if limit and count >= limit:
                    break
                cell, v, first, size = job
                wait_for_host(folder, engine, job)
                launch_data = launch(v, engine)
                require(
                    launch_data["build"] == manifest[v]["build"]
                    and launch_data["config"] == manifest[v]["config"],
                    "stack changed",
                )
                if first == 0 or first % 6 == 1:
                    require(
                        source(ROOT) == manifest["candidate"]["build"]["source"],
                        "source changed",
                    )
                    require(inputs() == manifest["inputs"], "inputs changed")
                environment(v, engine)
                metered = engine == "deeptutor" or cell in CELLS[2:4]
                if metered and (first == 0 or first % 6 == 1 or counter is None):
                    counter = (first, key_usage())
                print(engine, cell, v, first or "warmup", flush=True)
                code = execute(db, engine, job, digest(launch_data), fd)
                count += 1
                if metered and (
                    not first or (first + size - 1) % 6 == 0 or code or limit == count
                ):
                    end = key_usage()
                    start, before = counter
                    cost = (
                        end - before
                        if end is not None and before is not None and end >= before
                        else None
                    )
                    with (folder / "usage.jsonl").open("a") as meter:
                        print(
                            encode(
                                {
                                    "engine": engine,
                                    "cell": cell,
                                    "version": v,
                                    "first": start,
                                    "last": first + size - 1,
                                    "usageDelta": cost,
                                }
                            ),
                            file=meter,
                        )
                    counter = None
                if code != 0:
                    raise RuntimeError("driver failed")
        finally:
            print(encode(export(db, folder)), flush=True)
        require(
            manifest == {**identity(engine), "chatRuns": 72 if replicate_chat else 36},
            "identity changed",
        )
        require(
            not db.execute("SELECT 1 FROM trials WHERE code!=0 LIMIT 1").fetchone(),
            "nonzero receipts",
        )


def main():
    os.umask(0o077)
    if sys.argv[1:2] == ["stamp"]:
        stamp([int(x) for x in sys.argv[2:]])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=str)
    parser.add_argument("engine", choices=(*ENGINES, "export"))
    parser.add_argument(
        "--limit", type=int, default=0, help="maximum launch count, zero means no limit"
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="stack and identity checks only, no learner or measurement",
    )
    parser.add_argument(
        "--replicate-chat",
        action="store_true",
        help="two complete chat blocks per arm, fixed before launch",
    )
    args = parser.parse_args()
    require(
        re.fullmatch("[a-z0-9][a-z0-9_-]{0,47}", args.campaign) and args.limit >= 0,
        "invalid campaign",
    )
    folder = HOME / "series" / args.campaign
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(folder.resolve() == folder, "symlink")
    with locked(HOME / "series.lock") as fd:
        if args.check:
            require(args.engine in ENGINES, "check needs engine")
            manifest = identity(args.engine)
            manifest["chatRuns"] = 72 if args.replicate_chat else 36
            for v in VERSIONS:
                environment(v, args.engine)
            if (folder / "identity.json").exists():
                require(
                    json.loads((folder / "identity.json").read_text()) == manifest,
                    "campaign mismatch",
                )
            print("Preflight OK", digest(manifest))
        elif args.engine == "export":
            with closing(sqlite3.connect(folder / "journal.sqlite")) as db:
                print(encode(export(db, folder)))
        else:
            run_series(folder, args.engine, args.limit, fd, args.replicate_chat)


if __name__ == "__main__":
    try:
        main()
    except BlockingIOError:
        sys.exit("Another campaign is active.")
    except RuntimeError as exc:
        sys.exit(str(exc))
    except (
        OSError,
        ValueError,
        IndexError,
        KeyError,
        TypeError,
        AttributeError,
        sqlite3.Error,
        http.client.HTTPException,
    ) as exc:
        sys.exit(
            "Check launch identity, dependencies, permissions and readiness: "
            + type(exc).__name__
        )
