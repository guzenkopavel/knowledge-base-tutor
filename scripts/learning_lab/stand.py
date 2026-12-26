"""Loopback demo process manager. Never stop a process started outside this launcher."""

import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
import time

import httpx

from .database import ROOT, start

LAB = ROOT / "demo"
RUN = LAB / "run"
OLLAMA = ROOT / "ollama"
MODEL = "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"
COMMANDS = {
    "ollama": ["ollama", "serve"],
    "companions": ["scripts.learning_lab.companions", "serve"],
    "library": ["scripts.learning_lab.library", "--serve"],
    "enrichment": ["services.knowledge_library.worker"],
    "voice": ["scripts.learning_lab.voice"],
    **{
        worker: ["scripts.learning_lab.web", "--worker", worker]
        for worker in ("learning", "meeting-review", "a1", "transfer")
    },
    "web": ["scripts.learning_lab.web"],
}
PORTS = {
    "ollama": [19554],
    "companions": [19542, 19543, 19544, 19545],
    "library": [19551],
    "voice": [19562, 19564],
    "web": [19550],
}


def listening(port):
    # Opening and immediately closing a WebSocket causes spurious handshake errors.
    reply = subprocess.run(
        ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fn"],
        check=False,
        capture_output=True,
        text=True,
    )
    return f"n127.0.0.1:{port}" in reply.stdout.splitlines()


def healthy(name):
    # DB connection slots can be briefly unavailable after an unusually heavy
    # migration or a worker restart. Retry only the read-only readiness probes.
    for _ in range(3):
        if probe(name):
            return True
        if name not in PORTS or not listening(PORTS[name][0]):
            break
        time.sleep(0.5)
    return False


def probe(name):
    if not all(listening(port) for port in PORTS.get(name, ())):
        return False
    if name == "companions" and not (LAB / "companions/seeded").exists():
        return False
    if name == "library":
        # OpenAPI remains available when the Library database is disconnected.
        # Use the same read-only authenticated operation as Courses.
        from services.knowledge_library.auth import Failure

        from .library import client

        try:
            with client(
                {"COURSES_HOME": str(LAB)}, "courses", "learner", timeout=5
            ) as library:
                library.call("capabilities")
            return True
        except (Failure, OSError, ValueError):
            return False
    if name == "voice" or name not in PORTS:
        return True
    try:
        with httpx.Client(trust_env=False, timeout=12) as client:
            for port in PORTS[name]:
                path = "/api/tags" if name == "ollama" else "/health/ready"
                result = (
                    client.get(f"http://127.0.0.1:{port}{path}")
                    .raise_for_status()
                    .json()
                )
                if name == "ollama":
                    return any(
                        m["digest"] == MODEL
                        and m["name"] == "qwen3:4b-instruct-2507-q4_K_M"
                        for m in result["models"]
                    )
        return True
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return False


def identity(pid):
    reply = subprocess.run(
        ["ps", "-p", str(pid), "-o", "lstart=,pgid=,comm="],
        check=False,
        capture_output=True,
        text=True,
    )
    return reply.stdout.strip()


def managed(name):
    state = RUN / (name + ".json")
    if state.is_file():
        record = json.loads(state.read_text())
        pid = record["pid"]
        try:
            if (
                record["identity"]
                and identity(pid) == record["identity"]
                and os.getpgid(pid) == pid
            ):
                return pid
        except ProcessLookupError:
            pass
    return None


def external(name):
    if name in PORTS:
        return healthy(name)
    suffix = " -m " + " ".join(COMMANDS[name])
    return any(
        line.endswith(suffix)
        for line in subprocess.check_output(
            ["ps", "ax", "-o", "command="], text=True
        ).splitlines()
    )


def launch(name, env):
    if managed(name):
        if not healthy(name):
            raise RuntimeError(f"{name} is unhealthy; restart this owned service")
        return
    if external(name):
        print(name, "already running outside manager", flush=True)
        return
    if any(listening(port) for port in PORTS.get(name, ())):
        raise RuntimeError(f"Occupied or unhealthy port for {name}")
    child = {
        k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ
    }
    if os.environ.get("LEARNING_LAB_REQUIRE_EXISTING") == "1":
        child["LEARNING_LAB_REQUIRE_EXISTING"] = "1"
        child["LEARNING_LAB_EXPECT_CONTAINER_ID"] = os.environ["LEARNING_LAB_EXPECT_CONTAINER_ID"]
    args = COMMANDS[name]
    if name == "ollama":
        OLLAMA.mkdir(exist_ok=True)
        child.update(
            HOME=str(OLLAMA),
            OLLAMA_HOST="127.0.0.1:19554",
            OLLAMA_MODELS=str(OLLAMA / "models"),
            OLLAMA_NO_CLOUD="1",
            OLLAMA_CONTEXT_LENGTH="16384",
        )
    else:
        args = [sys.executable, "-B", "-u", "-m", *args]
        if name == "companions":
            child.update(
                {
                    k: os.environ[k]
                    for k in ("LAB_NODE", "LAB_COMMON_PYTHON")
                    if k in os.environ
                }
            )
        elif name == "enrichment":
            child.update(
                {k: v for k, v in env.items() if k.startswith("KNOWLEDGE_LIBRARY_")}
            )
        elif name == "learning" and os.environ.get("COURSES_MASTERY_DIAGNOSTICS") == "1":
            child["COURSES_MASTERY_DIAGNOSTICS"] = "1"
        elif name == "voice" and os.environ.get("COURSE_VOICE_TIMINGS") == "1":
            child["COURSE_VOICE_TIMINGS"] = "1"
    log = RUN / (name + ".log")
    with log.open("a") as out:
        p = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            env=child,
        )
    state = RUN / (name + ".json")

    def record():
        temp = state.with_suffix(".tmp")
        temp.write_text(json.dumps({"pid": p.pid, "identity": identity(p.pid)}))
        temp.replace(state)

    record()
    deadline = time.monotonic() + 240
    while time.monotonic() < deadline:
        time.sleep(1)
        if p.poll() is not None:
            break
        if healthy(name):
            record()
            print(name, "started", flush=True)
            return
    raise RuntimeError(f"{name} failed startup, see {log}")


def stop(name):
    pid = managed(name)
    if not pid:
        print(name, "no owned process")
        return
    os.kill(pid, signal.SIGTERM)
    for _ in range(150):
        if not managed(name) and not any(
            listening(port) for port in PORTS.get(name, ())
        ):
            (RUN / (name + ".json")).unlink(missing_ok=True)
            print(name, "stopped")
            return
        time.sleep(0.2)
    raise RuntimeError(f"{name} did not stop")


def check(names):
    failed = []
    for name in names:
        if managed(name):
            status = "managed" if healthy(name) else "unhealthy"
        else:
            status = "external" if external(name) else "unavailable"
        print(name, status, flush=True)
        if status in ("unhealthy", "unavailable"):
            failed.append(name)
    if failed:
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "restart", "check"))
    parser.add_argument(
        "services", nargs="*", metavar="SERVICE", help=", ".join(COMMANDS)
    )
    options = parser.parse_args()
    if set(options.services) - COMMANDS.keys():
        parser.error("Unknown lab service")
    names = [n for n in COMMANDS if not options.services or n in options.services]
    os.umask(0o077)
    RUN.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (RUN / "manager.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if options.action in ("stop", "restart"):
            for name in reversed(names):
                stop(name)
        if options.action in ("start", "restart"):
            env = start("demo")
            for name in names:
                launch(name, env)
        if options.action != "stop":
            check(names)


if __name__ == "__main__":
    main()
