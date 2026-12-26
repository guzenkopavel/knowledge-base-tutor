"""Own the mixed-version test's temporary container and checkout.

The watchdog survives the caller and cleans up on pipe EOF. It only removes
resources carrying this run's random label, after checking the volume is private.
"""

import fcntl
import json
import os
import re
import secrets
import select
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .owned_tree import remove_owned_tree

ROOT = Path(__file__).resolve().parents[2]
LABEL = "persea.mixed.owner"


def _docker(*args, fd=None, password=None):
    env = os.environ.copy()
    if password is not None:
        env["POSTGRES_PASSWORD"] = password
    return subprocess.check_output(
        ["docker", *args], text=True, env=env,
        pass_fds=() if fd is None else (fd,),
    ).strip()


def _check_root(root, token):
    if (not re.fullmatch(r"[0-9a-f]{32}", token)
        or root.is_symlink() or not root.is_dir() or root.stat().st_uid != os.getuid()
        or root.parent.resolve() != Path(tempfile.gettempdir()).resolve()
        or not re.fullmatch(r"persea-mixed-[a-z0-9_]+", root.name)
        or (root / ".owner").is_symlink() or (root / ".owner").read_text() != token):
        raise ValueError("Unverified mixed lab ownership")


def _volume(name, token):
    if not re.fullmatch(r"[0-9a-f]{64}", name):
        raise ValueError("Unexpected mixed lab volume")
    v = json.loads(_docker("volume", "inspect", name))[0]
    if (v.get("Name") != name or v.get("Driver") != "local" or v.get("Scope") != "local"
        or v.get("Options") or (v.get("Labels") or {}).get(LABEL) != token):
        raise ValueError("Mixed lab volume ownership mismatch")


def _container(token):
    name = "persea-mixed-" + token
    ids = _docker("ps", "-aq", "--filter", "name=^/" + name + "$").splitlines()
    if not ids:
        return None
    c = json.loads(_docker("inspect", name))[0]
    mounts = c.get("Mounts", [])
    if (c.get("Name") != "/" + name or not re.fullmatch(r"[0-9a-f]{64}", c.get("Id", ""))
        or (c.get("Config", {}).get("Labels") or {}).get(LABEL) != token
        or len(mounts) != 1 or mounts[0].get("Type") != "volume"
        or mounts[0].get("Destination") != "/var/lib/postgresql/data"):
        raise ValueError("Mixed lab container ownership mismatch")
    volume = mounts[0]["Name"]
    _volume(volume, token)
    users = _docker("ps", "-aq", "--no-trunc", "--filter", "volume=" + volume).splitlines()
    if users != [c["Id"]]:
        raise ValueError("Mixed lab volume is shared")
    return c["Id"], volume


def cleanup(root, token):
    _check_root(root, token)
    with (root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        identity = _container(token)
        if identity:
            _docker("stop", identity[0])
            if _container(token) != identity:
                raise ValueError("Mixed lab ownership changed")
            _docker("rm", "-v", identity[0])
        # A failed create may leave an owned volume without a container.
        volumes = _docker("volume", "ls", "-q", "--filter", f"label={LABEL}={token}").splitlines()
        for name in volumes:
            _volume(name, token)
            if _docker("ps", "-aq", "--filter", "volume=" + name):
                raise ValueError("Mixed lab volume is still in use")
            _docker("volume", "rm", name)
    remove_owned_tree(root)


@contextmanager
def owned_mixed_lab():
    root = Path(tempfile.mkdtemp(prefix="persea-mixed-"))
    token = secrets.token_hex(16)
    (root / ".owner").write_text(token)
    os.chmod(root / ".owner", 0o600)
    _check_root(root, token)
    env = os.environ | {"PERSEA_MIXED_OWNER": token}
    try:
        watcher = subprocess.Popen(
            [sys.executable, "-B", "-m", "scripts.learning_lab.mixed_resources", str(root)],
            cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            close_fds=True, start_new_session=True,
        )
        if not select.select([watcher.stdout], [], [], 10)[0]:
            watcher.terminate()
            try:
                watcher.wait(timeout=5)
            except subprocess.TimeoutExpired:
                watcher.kill()
                watcher.wait(timeout=5)
            watcher.stdin.close()
            watcher.stdout.close()
            raise TimeoutError("Mixed lab watchdog startup timed out")
        if watcher.stdout.readline().strip() != b"ready":
            watcher.stdin.close()
            watcher.wait(timeout=30)
            raise RuntimeError("Mixed lab watchdog failed to start")
        watcher.stdout.close()
    except BaseException:
        # No container creation has been attempted yet.
        _check_root(root, token)
        remove_owned_tree(root)
        raise

    def start_container(password):
        _check_root(root, token)
        with (root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if _container(token):
                raise ValueError("Mixed lab container already exists")
            ident = _docker(
                "create", "--pull=never", "--name", "persea-mixed-" + token,
                "--label", f"{LABEL}={token}",
                "--mount", f"type=volume,dst=/var/lib/postgresql/data,volume-label={LABEL}={token}",
                "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD",
                "pgvector/pgvector:pg17", fd=lock.fileno(), password=password,
            )
            verified = _container(token)
            if not verified or verified[0] != ident:
                raise ValueError("Mixed lab container was not verified")
            _docker("start", ident, fd=lock.fileno())
            return ident

    try:
        yield root, start_container
    finally:
        watcher.stdin.close()
        if watcher.wait(timeout=180):
            raise RuntimeError("Mixed lab cleanup failed; private directory retained")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.environ.get("PERSEA_MIXED_OWNER"):
        raise SystemExit("Missing mixed lab ownership")
    root, token = Path(sys.argv[1]), os.environ["PERSEA_MIXED_OWNER"]
    _check_root(root, token)
    print("ready", flush=True)
    sys.stdin.buffer.read()
    cleanup(root, token)
