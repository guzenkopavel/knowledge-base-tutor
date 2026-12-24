"""Real HTTP processes and disposable PostgreSQL; no product operations implied."""
import hashlib
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest

import httpx

from services.common.migrate import migrate, OWNERS, ROOT
from services.common.register import register, revoke

PORT = os.environ.get("TEST_PG_PORT")
PASSWORDS = {"memory": "test-memory", "user-profile": "test-user", "agent-profile": "test-agent"}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@unittest.skipUnless(PORT, "requires disposable PostgreSQL")
class ServiceBootTest(unittest.TestCase):
    def test_separate_http_processes_and_registries(self):
        import psycopg
        processes = []
        endpoints = {}
        try:
            for service in PASSWORDS:
                owner = OWNERS[service]
                dsn = f"postgresql://{owner}:{PASSWORDS[service]}@127.0.0.1:{PORT}/{owner}"
                with psycopg.connect(dsn) as db:
                    migrate(db, service)
                    for app in ("a", "b"):
                        for suffix in (["", "-rotated"] if app == "a" else [""]):
                            token = f"{service}-{app}{suffix}"
                            register(db, {"app_id": app, "config_revision": 1,
                                "config": {"max_jobs": 1 if app == "a" else 3}, "tenants": ["studio"],
                                "credential": {"sha256": hashlib.sha256(token.encode()).hexdigest(),
                                               "principal": "backend", "permissions": ["service.diagnostics"],
                                               "tenants": ["studio"]}})
                port = free_port()
                env = os.environ | {"DATABASE_URL": dsn, "COMPANION_SERVICE": service, "PORT": str(port)}
                if service == "agent-profile":
                    cmd = ["node", "--import", "tsx", "src/server.ts"]
                    cwd = ROOT / "services/agent-profile"
                else:
                    cmd = [sys.executable, "-m", "uvicorn", "services.common.python_app:create_app", "--factory",
                           "--host", "127.0.0.1", "--port", str(port)]
                    cwd = ROOT
                process = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                processes.append(process)
                endpoints[service] = (f"http://127.0.0.1:{port}", dsn)
            for service, (base, dsn) in endpoints.items():
                for attempt in range(100):
                    try:
                        response = httpx.get(base + "/health/ready", timeout=1)
                        if response.status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(.1)
                else:
                    self.fail(f"{service} never became ready")
                self.assertEqual(httpx.get(base + "/_internal/auth-check").status_code, 401)
                for app in ("a", "b"):
                    response = httpx.get(base + "/_internal/auth-check", headers={"Authorization": f"Bearer {service}-{app}"})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["app_id"], app)
                    self.assertEqual(response.json()["tenants"], ["studio"])
                foreign = "user-profile-a" if service != "user-profile" else "memory-a"
                self.assertEqual(httpx.get(base + "/_internal/auth-check", headers={"Authorization": f"Bearer {foreign}"}).status_code, 401)
                with psycopg.connect(dsn) as db:
                    revoke(db, hashlib.sha256(f"{service}-a".encode()).hexdigest())
                self.assertEqual(httpx.get(base + "/_internal/auth-check", headers={"Authorization": f"Bearer {service}-a"}).status_code, 401)
                self.assertEqual(httpx.get(base + "/_internal/auth-check", headers={"Authorization": f"Bearer {service}-a-rotated"}).json()["app_id"], "a")
                with psycopg.connect(dsn) as db:
                    db.execute("UPDATE schema_migrations SET digest=%s WHERE name='common/0001_registry.sql'", ("0" * 64,))
                self.assertEqual(httpx.get(base + "/health/ready").status_code, 503)
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
