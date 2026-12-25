"""Cross-test the pinned A1 client/server against this checkout using temporary synthetic data."""

import os
import secrets
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
import psycopg
from psycopg import sql

from services.common.migrate import migrate, verify_migrations

from .database import docker

ROOT = Path(__file__).resolve().parents[2]
BASE = "a685864229352db1df6fa3dd149e9c43d930ce90"
ORIGIN = "http://127.0.0.1:19675"
WEB = Path("apps/courses-web")

# Run each backend from its own checkout. Only swap the mounted Web distribution.
SERVE = """
import os
import uvicorn
from fastapi.staticfiles import StaticFiles
from services.courses.http.app import create_app
app = create_app()
app.router.routes[:] = [r for r in app.router.routes if not isinstance(getattr(r,'app',None),StaticFiles)]
app.mount("/",StaticFiles(directory=os.environ['WEB_DIST'],html=True))
uvicorn.run(app,host='127.0.0.1',port=19675,access_log=False,log_level="warning")
"""

FALLBACK = """
import assert from 'node:assert/strict'
import {chromium} from 'playwright'
const browser = await chromium.launch()
try {
 const page = await browser.newPage()
 const writes=[]
 page.on('request',r=>{if(r.method()!=='GET') writes.push(r.method())})
 await page.goto(process.env.COURSES_URL+'/?learning=1')
 await page.getByRole('link',{name:'Английский A1'}).click()
 await page.getByLabel('Ключ доступа').waitFor()
 assert.deepEqual(writes,[])
 console.log('New client on A1 server: fallback, no writes')
} finally {await browser.close()}
"""


def baseline(dest, env):
    archive = dest / "base.tar"
    subprocess.run(
        [
            "git",
            "archive",
            "--output",
            str(archive),
            BASE,
            "services/courses",
            "services/common",
            str(WEB),
            "apps/voice-web/public/capture-worklet.js",
            "packages/courses-contracts",
            "packages/voice-protocol",
            "tsconfig.base.json",
            "package.json",
        ],
        cwd=ROOT,
        check=True,
    )
    with tarfile.open(archive) as items:
        items.extractall(dest, filter="data")
    (dest / "node_modules").symlink_to(ROOT / "node_modules", target_is_directory=True)
    for scope, package in (
        ("@persea", "courses-contracts"),
        ("@voice", "voice-protocol"),
    ):
        directory = dest / WEB / "node_modules" / scope
        directory.mkdir(parents=True)
        (directory / package).symlink_to(
            dest / "packages" / package, target_is_directory=True
        )
    subprocess.run(
        [ROOT / "node_modules/.bin/vite", "build", "--logLevel", "error"],
        cwd=dest / WEB,
        env=env,
        check=True,
    )


@contextmanager
def running(root, client, env):
    server = subprocess.Popen(
        [sys.executable, "-B", "-c", SERVE],
        cwd=root,
        env=env | {"WEB_DIST": str(client / WEB / "dist")},
    )
    worker = None
    try:
        for _ in range(150):
            if server.poll() is not None:
                raise RuntimeError("Web startup failed")
            try:
                if httpx.get(
                    ORIGIN + "/health/ready", trust_env=False, timeout=30
                ).is_success:
                    break
            except httpx.ConnectError:
                pass
            time.sleep(0.25)
        else:
            raise TimeoutError
        worker = subprocess.Popen(
            [sys.executable, "-B", "-m", "services.courses.worker"], env=env, cwd=root
        )
        yield
    finally:
        for proc in (worker, server):
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def exercise(old, env, password, port):
    dsn = (
        f"postgresql://companion_courses:{password}@127.0.0.1:{port}/companion_courses"
    )
    env["COURSES_DSN"] = dsn
    for _ in range(90):
        try:
            admin = psycopg.connect(
                host="127.0.0.1",
                port=port,
                user="postgres",
                password=password,
                dbname="postgres",
                autocommit=True,
                connect_timeout=4,
            )
            break
        except psycopg.OperationalError:
            time.sleep(0.5)
    else:
        raise TimeoutError
    with admin:
        admin.execute(
            sql.SQL("CREATE ROLE companion_courses LOGIN PASSWORD {}").format(
                sql.Literal(password)
            )
        )
        admin.execute("CREATE DATABASE companion_courses OWNER companion_courses")
        admin.execute("REVOKE CONNECT ON DATABASE companion_courses FROM PUBLIC")
        subprocess.run(
            [sys.executable, "-B", "-m", "services.courses.pilot", "--publish"],
            cwd=old,
            env=env,
            check=True,
        )
        browser = [ROOT / "node_modules/.bin/tsx", "tests/browser.ts"]
        with running(old, old / "new", env):
            subprocess.run(
                ["node", "--input-type=module", "-e", FALLBACK],
                cwd=ROOT / WEB,
                env=env,
                check=True,
            )
            subprocess.run(
                browser,
                cwd=ROOT / WEB,
                env=env | {"COURSES_ROUTE": "independent"},
                check=True,
            )
        admin.execute("ALTER DATABASE companion_courses RENAME TO populated_a1")
        admin.execute(
            "CREATE DATABASE companion_courses TEMPLATE populated_a1 OWNER companion_courses"
        )
        admin.execute("REVOKE CONNECT ON DATABASE companion_courses FROM PUBLIC")
    with psycopg.connect(dsn) as db:
        verify_migrations(db, "courses", root=old)

        def history():
            return db.execute("SELECT doc FROM enrollments ORDER BY eid").fetchall()

        original = history()
        assert original
        migrate(db, "courses")
        verify_migrations(db, "courses")
        assert history() == original
        print("Migrated populated A1 copy, enrollment unchanged", flush=True)
    with running(ROOT, old, env | {"COURSES_LEARNING": "1"}):
        subprocess.run(
            browser, cwd=old / WEB, env=env | {"COURSES_ROUTE": "assisted"}, check=True
        )


def main():
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(Path.home()),
        "COURSES_ORIGIN": ORIGIN,
        "COURSES_URL": ORIGIN,
        "COURSES_ENGINE": "reference",
        "COURSES_ROUTES": "reference",
        "COURSES_SERVER_A": secrets.token_hex(32),
        "COURSES_SERVER_B": secrets.token_hex(32),
        "COURSES_PILOT": "1",
        "LEARNING_LAB_POOL": "1",
        "COURSES_DB_TIMEOUT": "30",
        "COURSES_TIMEOUT": "360000",
    }
    with tempfile.TemporaryDirectory(prefix="persea-mixed-") as scratch:
        old = Path(scratch)
        env["COURSES_HOME"] = scratch
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 19675))
        baseline(old, env)
        subprocess.run(
            [
                ROOT / "node_modules/.bin/vite",
                "build",
                "--logLevel",
                "error",
                "--outDir",
                old / "new" / WEB / "dist",
            ],
            cwd=ROOT / WEB,
            env=env,
            check=True,
        )
        password = secrets.token_hex(32)
        container = docker(
            "run",
            "--rm",
            "-d",
            "-p",
            "127.0.0.1::5432",
            "-e",
            "POSTGRES_PASSWORD",
            "pgvector/pgvector:pg17",
            password=password,
        )
        try:
            port = int(docker("port", container, "5432/tcp").removeprefix("127.0.0.1:"))
            exercise(old, env, password, port)
        finally:
            docker("stop", container)


if __name__ == "__main__":
    main()
