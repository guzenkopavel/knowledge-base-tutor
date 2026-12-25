"""Local-only lab. A new instance gives a clean reset without deleting any data."""

import argparse
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path

import psycopg
from psycopg import sql

from services.common.migrate import OWNERS, migrate, migration_files, verify_migrations

ROOT = Path.home() / ".local/share/persea-learning-lab"


def docker(*args, password=None):
    env = os.environ.copy()
    if password:
        env["POSTGRES_PASSWORD"] = password
    return subprocess.check_output(["docker", *args], text=True, env=env).strip()


def settings(instance):
    if not re.fullmatch("[a-z0-9-]{1,40}", instance):
        raise ValueError("Invalid lab instance")
    home = ROOT / instance
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "private.json"
    state = json.loads(path.read_text()) if path.exists() else {}
    for key in ["id", "postgres", "a", "b", *OWNERS.values()]:
        if key not in state:
            state[key] = secrets.token_hex(32)
    temp = home / (".private-" + secrets.token_hex(8))
    with os.fdopen(
        os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
    ) as f:
        json.dump(state, f)
    temp.replace(path)
    return home, state


def start(instance):
    home, state = settings(instance)
    name = "learning-pg-" + state["id"][:16]
    if not docker("ps", "-aq", "--filter", f"name=^/{name}$"):
        docker(
            "run",
            "-d",
            "--name",
            name,
            "-p",
            "127.0.0.1::5432",
            "-e",
            "POSTGRES_PASSWORD",
            "pgvector/pgvector:pg17",
            "-c",
            "track_commit_timestamp=on",
            "-c",
            "max_prepared_transactions=32",
            password=state["postgres"],
        )
    elif docker("inspect", "-f", "{{.State.Running}}", name) != "true":
        docker("start", name)
    port = int(docker("port", name, "5432/tcp").removeprefix("127.0.0.1:"))

    def dsn(role):
        return f"postgresql://{role}:{state[role]}@127.0.0.1:{port}/{role}"

    for attempt in range(90):
        try:
            admin = psycopg.connect(dsn("postgres"), autocommit=True, connect_timeout=2)
            break
        except psycopg.OperationalError:
            if attempt == 89:
                raise
            time.sleep(0.5)
    env = {
        "COURSES_HOME": str(home),
        "KNOWLEDGE_LIBRARY_ASSETS": str(home / "objects"),
        "COURSES_ORIGIN": "http://127.0.0.1:19550",
        "COURSES_PILOT": "1",
        "COURSES_SERVER_A": state["a"],
        "COURSES_SERVER_B": state["b"],
    }
    with admin:
        for service, owner in OWNERS.items():
            ident = sql.Identifier(owner)
            if not admin.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (owner,)
            ).fetchone():
                admin.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        ident, sql.Literal(state[owner])
                    )
                )
            if not admin.execute(
                "SELECT 1 FROM pg_database WHERE datname=%s", (owner,)
            ).fetchone():
                admin.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(ident, ident)
                )
            admin.execute(
                sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(ident)
            )
            if service == "memory":
                with psycopg.connect(dsn("postgres"), dbname=owner) as memory:
                    memory.execute("CREATE EXTENSION IF NOT EXISTS vector")
            env[service.upper().replace("-", "_") + "_DSN"] = dsn(owner)
            with psycopg.connect(dsn(owner)) as db:
                migrate(db, service)
                verify_migrations(db, service)
                denied = db.execute(
                    "SELECT datname FROM pg_database WHERE datname=ANY(%s) AND datname<>current_database() AND has_database_privilege(datname,'CONNECT')",
                    (list(OWNERS.values()),),
                ).fetchall()
                if denied:
                    raise RuntimeError("Unexpected access to another service database")
            print(service, len(migration_files(service)), "migrations verified")
    return env


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop"])
    parser.add_argument("--instance", default="demo")
    args = parser.parse_args()
    if args.action == "stop":
        _, state = settings(args.instance)
        docker("stop", "learning-pg-" + state["id"][:16])
    else:
        start(args.instance)
