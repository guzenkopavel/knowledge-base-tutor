"""Disposable local A/D Courses Web UI rehearsal; no pilot registration or ledger."""
import ctypes
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
os.umask(0o077)
ROOT = Path(__file__).resolve().parents[2]
LL = Path(os.environ.get("REHEARSAL_LL", str(Path.home() / ".local/share/persea-tts-pilot/ll5")))
BASE = LL / "quality-ui-rehearsal"
PG = LL / "build-pg17/install/bin"
PY = ROOT / ".venv/bin/python"
SERVE = """
import os, uvicorn
from fastapi.staticfiles import StaticFiles
from starlette.routing import Mount
from services.courses.http import create_app
app = create_app()
mounts = [r for r in app.routes if isinstance(r, Mount) and r.path == ""]
assert len(mounts) == 1
mounts[0].app = StaticFiles(directory=os.environ["REHEARSAL_WEB"], html=True)
uvicorn.run(app, host="127.0.0.1", port=int(os.environ["REHEARSAL_PORT"]), access_log=False, log_level="error")
"""


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def stop_pg(data, number):
    pidfile = data / "postmaster.pid"
    if not pidfile.exists():
        return
    lines = pidfile.read_text().splitlines()
    if len(lines) < 4 or lines[1] != str(data) or int(lines[3]) != number:
        raise RuntimeError("Unexpected PostgreSQL identity")
    subprocess.run([str(PG / "pg_ctl"), "-D", str(data), "-m", "fast", "-w", "stop"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)


def run_group(args, *, cwd, env, stdout, stderr, timeout, check=False, text=False):
    proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=stdout, stderr=stderr,
                            start_new_session=True, text=text)
    try:
        out, err = proc.communicate(timeout=timeout)
    except BaseException:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        raise
    result = subprocess.CompletedProcess(args, proc.returncode, out, err)
    if check:
        result.check_returncode()
    return result


def worker(arm, folder, dbport, webport):
    lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
    lib.sandbox_check.restype = ctypes.c_int
    if lib.sandbox_check(os.getpid(), b"network-outbound", 0) != 1:
        raise RuntimeError("Network sandbox required")
    import psycopg
    from psycopg import sql

    root = LL / "baseline-parity" if arm == "A" else ROOT
    if root.resolve(strict=True) != root:
        raise ValueError("Unsafe source root")
    data = folder / "pg"
    home = folder / "courses"
    home.mkdir(mode=0o700)
    password, admin = secrets.token_hex(32), secrets.token_hex(32)
    pw = folder / "init-password"
    pw.write_text(admin)
    processes, logs = [], []
    stage = "init"

    def run(args, *, cwd=root, env=None, timeout=120):
        with (folder / "commands.log").open("ab") as log:
            return run_group(args, cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT,
                             check=True, timeout=timeout)

    def spawn(args, env):
        log = (folder / ("process-" + str(len(processes)) + ".log")).open("xb")
        logs.append(log)
        proc = subprocess.Popen(args, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                                start_new_session=True)
        processes.append(proc)
        return proc

    try:
        try:
            run([str(PG / "initdb"), "-D", str(data), "-U", "postgres",
                 "--auth-host=scram-sha-256", "--auth-local=reject", "--pwfile", str(pw)])
        finally:
            pw.unlink(missing_ok=True)
        run([str(PG / "pg_ctl"), "-D", str(data), "-l", str(folder / "pg.log"),
             "-o", f"-h 127.0.0.1 -p {dbport} -c unix_socket_directories=", "-w", "start"])
        with psycopg.connect(host="127.0.0.1", port=dbport, user="postgres", password=admin,
                             dbname="postgres", autocommit=True) as db:
            db.execute(sql.SQL("CREATE ROLE companion_courses LOGIN PASSWORD {}").format(sql.Literal(password)))
            db.execute("CREATE DATABASE companion_courses OWNER companion_courses")
        env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG") if k in os.environ}
        origin = f"http://127.0.0.1:{webport}"
        env.update(PYTHONPATH=str(root), PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
                   TMPDIR=str(folder), COURSES_HOME=str(home), COURSES_PILOT="1",
                   COURSES_DSN=f"postgresql://companion_courses:{password}@127.0.0.1:{dbport}/companion_courses",
                   COURSES_ORIGIN=origin, COURSES_SERVER_A=secrets.token_hex(32),
                   COURSES_SERVER_B=secrets.token_hex(32), COURSES_ENGINE="reference",
                   COURSES_ROUTES="reference", REHEARSAL_PORT=str(webport),
                   REHEARSAL_WEB=str(folder / "web"), TSX_DISABLE_CACHE="1",
                   COURSES_LIVE_DIALOGUE="1", COURSES_VOICE_SECRET=secrets.token_hex(32),
                   COURSES_VOICE_URL=f"ws://127.0.0.1:{webport}/course.v1",
                   COURSES_LIVE_PREPARE="1" if arm == "D" else "0",
                   COURSES_COMPANION_CONFIG=str(folder / "no-memory.json"))
        (folder / "no-memory.json").write_text("{}")
        stage = "build"
        buildenv = dict(env, VITE_COURSES_LIVE_PREPARE="1" if arm == "D" else "0")
        run([str(ROOT / "node_modules/.bin/vite"), "build", "--outDir", str(folder / "web")],
            cwd=root / "apps/courses-web", env=buildenv)
        stage = "publish"
        run([str(PY), "-B", "-m", "services.courses.pilot", "--publish"], env=env)
        for module in ("worker", "transfer", "interaction.dispatch"):
            spawn([str(PY), "-B", "-m", "services.courses." + module], env)
        web = spawn([str(PY), "-B", "-c", SERVE], env)
        stage = "ready"
        deadline = time.monotonic() + 30
        while True:
            if any(p.poll() is not None for p in processes):
                raise RuntimeError("Service exited")
            try:
                with socket.create_connection(("127.0.0.1", webport), timeout=.2):
                    owner = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-p", str(web.pid),
                                            f"-iTCP:{webport}", "-sTCP:LISTEN", "-t"],
                                           capture_output=True, timeout=5)
                    if owner.returncode == 0 and owner.stdout.strip() == str(web.pid).encode():
                        break
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError("Web readiness or ownership")
            time.sleep(.1)
        results = []
        for mode, case in (("review", "assisted"), ("review", "independent"), ("review", "retry"),
                           ("review", "standard"), ("auto", "standard"),
                           ("review", "hotel-retry"), ("review", "skip")):
            stage = "register"
            # Disposable database, one new identity per mode, never a campaign identity.
            run([str(PY), "-B", "-m", "services.courses.pilot", "--new-learner"], env=env)
            stage = "browser"
            browserenv = dict(env, REHEARSAL_MODE=mode, REHEARSAL_CASE=case)
            if os.environ.get("CHROME_CHANNEL"):
                browserenv["CHROME_CHANNEL"] = os.environ["CHROME_CHANNEL"]
            proc = run_group(["node", "--import", "tsx", str(ROOT / "scripts/course-quality-review/rehearsal.ts")],
                             cwd=ROOT, env=browserenv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, timeout=120)
            try:
                result = json.loads(proc.stdout)
            except ValueError:
                category = next((name for name, pattern in (
                    ("timeout", "Timeout"), ("assertion", "AssertionError"),
                    ("rejection", "UnhandledPromiseRejection"), ("browser", "TargetClosedError"),
                    ("type", "TypeError")) if pattern in proc.stderr), "unknown")
                result = {"status": "failed", "stage": "browser_process",
                          "exit": proc.returncode, "category": category}
            results.append({"mode": mode, "case": case, **result})
            if proc.returncode or result.get("status") != "passed":
                break
        return {"arm": arm, "engine": "reference", "modes": results,
                "passed": len(results) == 7 and all(r.get("status") == "passed" for r in results)}
    except Exception as exc:
        return {"arm": arm, "passed": False, "stage": stage, "category": type(exc).__name__}
    finally:
        for proc in reversed(processes):
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
        for log in logs:
            log.close()
        stop_pg(data, dbport)


def launch():
    if BASE.resolve() != BASE:
        raise ValueError("Unsafe rehearsal directory")
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if BASE.stat().st_uid != os.getuid() or BASE.stat().st_mode & 0o077:
        raise ValueError("Private rehearsal directory required")
    results = []
    with tempfile.TemporaryDirectory(prefix="run-", dir=BASE) as temp:
        for arm in ("A", "D"):
            folder = Path(temp) / arm
            folder.mkdir(mode=0o700)
            (folder / "home").mkdir(mode=0o700)
            dbport, webport = port(), port()
            while webport == dbport:
                webport = port()
            profile = (f'(version 1)(allow default)(deny network-outbound)'
                       f'(allow network-outbound (remote ip "localhost:{dbport}"))'
                       f'(allow network-outbound (remote ip "localhost:{webport}"))')
            env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "CHROME_CHANNEL") if k in os.environ}
            env.update(HOME=str(folder / "home"), REHEARSAL_LL=str(LL),
                       PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
            try:
                with (folder / "worker.log").open("xb") as log:
                    proc = subprocess.Popen(["/usr/bin/sandbox-exec", "-p", profile, str(PY), "-B",
                                             str(Path(__file__).resolve()), "--worker", arm, str(folder),
                                             str(dbport), str(webport)], env=env, cwd=ROOT,
                                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                    try:
                        proc.wait(timeout=600)
                    except BaseException:
                        os.killpg(proc.pid, signal.SIGTERM)
                        try:
                            proc.wait(timeout=45)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid, signal.SIGKILL)
                            proc.wait()
                        raise
                summary = folder / "summary.json"
                result = json.loads(summary.read_text()) if summary.exists() else {"arm": arm, "passed": False, "workerExit": proc.returncode}
                results.append(result)
            finally:
                stop_pg(folder / "pg", dbport)
                for number in (dbport, webport):
                    with socket.socket() as s:
                        s.settimeout(.2)
                        if s.connect_ex(("127.0.0.1", number)) == 0:
                            raise RuntimeError("Rehearsal port still listening")
    print(json.dumps({"results": results, "cleaned": True}, sort_keys=True))
    return int(not all(r.get("passed") for r in results))


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--worker":
        def interrupted(signum, frame):
            raise TimeoutError("Worker terminated")
        signal.signal(signal.SIGTERM, interrupted)
        result = worker(sys.argv[2], Path(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]))
        (Path(sys.argv[3]) / "summary.json").write_text(json.dumps(result))
    elif len(sys.argv) == 1:
        sys.exit(launch())
    else:
        raise SystemExit("No arguments expected")
