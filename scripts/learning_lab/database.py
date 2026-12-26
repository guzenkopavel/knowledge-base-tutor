"""Local-only lab. A new instance gives a clean reset without deleting any data."""

import argparse
import fcntl
import json
import os
import re
import secrets
import subprocess
import time
from contextvars import ContextVar
from pathlib import Path

import psycopg
from psycopg import sql

from services.common.migrate import OWNERS, migrate, migration_files, verify_migrations

ROOT = Path.home() / ".local/share/persea-learning-lab"
_bootstrap_fd = ContextVar("lab_bootstrap_fd", default=None)


def lab_root():
    from .pytest_resources import active_root

    return active_root() or ROOT


def docker(*args, password=None):
    env = os.environ.copy()
    if password:
        env["POSTGRES_PASSWORD"] = password
    fd = _bootstrap_fd.get()
    return subprocess.check_output(["docker", *args], text=True, env=env,
                                   pass_fds=() if fd is None else (fd,)).strip()


def lab_instance(instance, environ):
    """Separate reusable test databases without changing ordinary CLI names."""
    if environ.get("LEARNING_LAB_TEST") != "1":
        return instance
    match = re.fullmatch(r"(.+-tests)(?:-([a-z0-9]{1,20}))?", instance)
    if not match:
        # Per-run instances already have unique names.
        return instance
    namespace = environ.get("LEARNING_LAB_TEST_NAMESPACE", "v2")
    if not re.fullmatch(r"[a-z][a-z0-9]{0,9}", namespace):
        raise ValueError("Invalid LEARNING_LAB_TEST_NAMESPACE")
    base, suffix = match.groups()
    if suffix == namespace:
        return instance
    return "-".join(part for part in (base, namespace, suffix) if part)


def settings(instance, *, existing_only=False):
    instance = lab_instance(instance, os.environ)
    if not re.fullmatch("[a-z0-9-]{1,40}", instance):
        raise ValueError("Invalid lab instance")
    home = lab_root() / instance
    if existing_only:
        path = home / "private.json"
        if not path.is_file():
            raise ValueError("Existing lab state required")
        state = json.loads(path.read_text())
        if any(not re.fullmatch(r"[0-9a-f]{64}", str(state.get(k, "")))
               for k in ("id", "postgres", "a", "b", *OWNERS.values())):
            raise ValueError("Incomplete existing lab state")
        return home, state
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


def start(instance, *, disposable_token=None):
    # Workers can start together before the container or private state exists.
    # Serialize that first local bootstrap as well as the PostgreSQL DDL below.
    name = lab_instance(instance, os.environ)
    if not re.fullmatch("[a-z0-9-]{1,40}", name):
        raise ValueError("Invalid lab instance")
    from .pytest_resources import active_root, register

    managed = active_root() is not None
    if os.getenv("LEARNING_LAB_TEST") == "1" and not managed:
        raise ValueError("Test labs require a pytest-owned resource session")
    owner = register(name, disposable_token) if managed else disposable_token
    home = lab_root() / name
    if os.getenv("LEARNING_LAB_REQUIRE_EXISTING") == "1" and not (home / "private.json").is_file():
        raise ValueError("Existing lab state required")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (home / "bootstrap.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if disposable_token is not None:
            _test_owner(instance, disposable_token)
            if (home / "private.json").exists():
                raise ValueError("Disposable lab already exists")
        marker = _bootstrap_fd.set(lock.fileno())
        try:
            return _start(instance, disposable_token=owner, allow_existing=managed and disposable_token is None)
        finally:
            _bootstrap_fd.reset(marker)


def _start(instance, *, disposable_token=None, allow_existing=False):
    require_existing = os.getenv("LEARNING_LAB_REQUIRE_EXISTING") == "1"
    home, state = settings(instance, existing_only=require_existing)
    name = "learning-pg-" + state["id"][:16]
    existing = docker("ps", "-aq", "--filter", f"name=^/{name}$")
    if not existing and require_existing:
        raise ValueError("Existing lab container required")
    if require_existing:
        container = json.loads(docker("inspect", name))[0]
        expected_id = os.getenv("LEARNING_LAB_EXPECT_CONTAINER_ID")
        if (container.get("Name") != "/" + name
            or (expected_id and container.get("Id") != expected_id)
            or not container.get("State", {}).get("Running")):
            raise ValueError("Expected running lab container required")
    if existing and disposable_token is not None:
        if not allow_existing:
            raise ValueError("Disposable container already exists")
        container = json.loads(docker("inspect", name))[0]
        if (container.get("Name") != "/" + name
            or (container.get("Config", {}).get("Labels") or {}).get("persea.test.owner") != disposable_token
            or (container.get("Config", {}).get("Labels") or {}).get("persea.test.instance") != state["id"]):
            raise ValueError("Refusing to reuse an unowned test container")
    if not existing:
        ownership = []
        if disposable_token is not None:
            ownership = [
                "--label", f"persea.test.owner={disposable_token}",
                "--label", f"persea.test.instance={state['id']}",
                "--mount", ("type=volume,dst=/var/lib/postgresql/data,"
                            f"volume-label=persea.test.owner={disposable_token},"
                            f"volume-label=persea.test.instance={state['id']}"),
            ]
        docker(
            "run",
            "-d",
            *(["--pull=never"] if disposable_token is not None else []),
            "--name",
            name,
            *ownership,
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
        if require_existing:
            raise ValueError("Running lab container required")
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
        # Session-scoped because CREATE DATABASE cannot run in a transaction.
        # Closing the connection also releases the lock on failure.
        admin.execute("SELECT pg_advisory_lock(%s)", (721304890156,))
        for service, owner in OWNERS.items():
            ident = sql.Identifier(owner)
            if not admin.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (owner,)
            ).fetchone():
                if require_existing:
                    raise ValueError("Existing lab role required")
                admin.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        ident, sql.Literal(state[owner])
                    )
                )
            if not admin.execute(
                "SELECT 1 FROM pg_database WHERE datname=%s", (owner,)
            ).fetchone():
                if require_existing:
                    raise ValueError("Existing lab database required")
                admin.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(ident, ident)
                )
            if not require_existing:
                admin.execute(
                    sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(ident)
                )
            if service == "memory" and not require_existing:
                with psycopg.connect(dsn("postgres"), dbname=owner) as memory:
                    memory.execute("CREATE EXTENSION IF NOT EXISTS vector")
            env[service.upper().replace("-", "_") + "_DSN"] = dsn(owner)
            with psycopg.connect(dsn(owner)) as db:
                if not require_existing:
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


def _test_owner(instance, token):
    if not re.fullmatch(r"mastery-(?:author|binding)-[0-9]+-[0-9a-f]{6}", instance):
        raise ValueError("Not a disposable mastery test instance")
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("Invalid disposable ownership token")


def dispose_test_database(instance, token):
    """Remove only a newly created, explicitly owned test container and its volume."""
    _test_owner(instance, token)
    dispose_owned_lab(lab_root() / instance, token)


def dispose_owned_lab(home, token):
    """Remove only the container and volume identified by this owned lab."""
    path = home / "private.json"
    if not path.exists():
        return
    state = json.loads(path.read_text())
    ident = state.get("id", "")
    if not re.fullmatch(r"[0-9a-f]{64}", ident):
        raise ValueError("Invalid lab identity")
    if not re.fullmatch(r"[0-9a-f]{32}|[0-9a-f]{64}", token):
        raise ValueError("Invalid lab owner")
    name = "learning-pg-" + ident[:16]

    def owned_labels(labels):
        return (labels or {}).get("persea.test.owner") == token and (
            labels or {}).get("persea.test.instance") == ident

    def verified_volume(volume_name):
        if not re.fullmatch(r"[0-9a-f]{64}", volume_name):
            raise ValueError("Unexpected disposable volume name")
        volume = json.loads(docker("volume", "inspect", volume_name))[0]
        if (volume.get("Name") != volume_name or volume.get("Driver") != "local"
            or volume.get("Scope") != "local" or volume.get("Options")
            or not owned_labels(volume.get("Labels"))):
            raise ValueError("Disposable volume ownership mismatch")
        return volume

    selector = f"label=persea.test.instance={ident}"
    containers = docker("ps", "-aq", "--no-trunc", "--filter", selector).splitlines()
    named = docker("ps", "-aq", "--no-trunc", "--filter", f"name=^/{name}$").splitlines()
    if containers != named or len(named) > 1:
        raise ValueError("Unexpected disposable container identity")

    def verified():
        container = json.loads(docker("inspect", name))[0]
        if (container.get("Name") != "/" + name
            or not re.fullmatch(r"[0-9a-f]{64}", container.get("Id", ""))
            or not owned_labels(container.get("Config", {}).get("Labels"))):
            raise ValueError("Disposable container ownership mismatch")
        mounts = container.get("Mounts", [])
        if (len(mounts) != 1 or mounts[0].get("Type") != "volume"
            or mounts[0].get("Destination") != "/var/lib/postgresql/data"
            or not re.fullmatch(r"[0-9a-f]{64}", mounts[0].get("Name", ""))):
            raise ValueError("Unexpected disposable volume mount")
        volume_name = mounts[0]["Name"]
        verified_volume(volume_name)
        users = docker("ps", "-aq", "--no-trunc", "--filter", f"volume={volume_name}").splitlines()
        if users != [container["Id"]]:
            raise ValueError("Disposable volume is shared")
        return container["Id"], volume_name

    if named:
        identity = verified()
        docker("stop", identity[0])
        if verified() != identity:
            raise ValueError("Disposable ownership changed after stop")
        docker("rm", "-v", identity[0])

    # docker run can allocate an anonymous volume before creating a container.
    # The instance label distinguishes it from other labs in the same session.
    if docker("ps", "-aq", "--no-trunc", "--filter", selector):
        raise ValueError("Disposable container remains")
    volumes = docker("volume", "ls", "-q", "--filter", selector).splitlines()
    for volume_name in volumes:
        verified_volume(volume_name)
        if docker("ps", "-aq", "--no-trunc", "--filter", f"volume={volume_name}"):
            raise ValueError("Disposable volume is shared")
        docker("volume", "rm", volume_name)
    if (docker("ps", "-aq", "--no-trunc", "--filter", selector)
        or docker("volume", "ls", "-q", "--filter", selector)):
        raise ValueError("Disposable resources remain")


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
