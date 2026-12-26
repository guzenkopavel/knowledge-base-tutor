"""Own disposable pytest labs until the parent exits, even after SIGKILL.

The watchdog receives EOF when the pytest process dies. It removes only
registered, labeled containers and their verified volumes. An interrupted
watchdog or host shutdown leaves the private registry for manual inspection.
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
from pathlib import Path

from .owned_tree import remove_owned_tree

ROOT_ENV = "PERSEA_PYTEST_LAB_ROOT"
TOKEN_ENV = "PERSEA_PYTEST_LAB_TOKEN"
_watchdog = None
_original = None


def active_root():
    value, token = os.getenv(ROOT_ENV), os.getenv(TOKEN_ENV)
    if not value and not token:
        return None
    if not value or not token or not re.fullmatch(r"[0-9a-f]{64}", token):
        raise ValueError("Invalid pytest lab ownership")
    root = Path(value)
    if (root.is_symlink() or not root.is_dir() or root.stat().st_uid != os.getuid()
        or root.parent.resolve() != Path(tempfile.gettempdir()).resolve()
        or not re.fullmatch(r"persea-pytest-[a-z0-9_]+", root.name)
        or (root / ".owner").read_text() != token):
        raise ValueError("Unverified pytest lab root")
    return root


def register(instance, token=None):
    """Register before creation. Existing records must belong to this session."""
    root = active_root()
    if root is None:
        return None
    if not re.fullmatch(r"[a-z0-9-]{1,40}", instance):
        raise ValueError("Invalid pytest lab name")
    token = token or os.environ[TOKEN_ENV]
    if not re.fullmatch(r"[0-9a-f]{32}|[0-9a-f]{64}", token):
        raise ValueError("Invalid pytest lab token")
    records = root / ".records"
    records.mkdir(mode=0o700, exist_ok=True)
    with (root / ".records.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = records / (instance + ".json")
        if path.exists():
            if json.loads(path.read_text()) != {"instance": instance, "token": token}:
                raise ValueError("Conflicting pytest lab ownership")
        else:
            if (root / instance / "private.json").exists():
                raise ValueError("Refusing to adopt an existing lab")
            temporary = records / (".pending-" + secrets.token_hex(16))
            with temporary.open("x") as f:
                json.dump({"instance": instance, "token": token}, f)
            temporary.replace(path)
    return token


def cleanup():
    root = active_root()
    if root is None:
        return
    from .database import dispose_owned_lab

    records = root / ".records"
    failures = []
    if records.exists():
        for path in sorted(records.glob("*.json")):
            try:
                record = json.loads(path.read_text())
                name, token = record["instance"], record["token"]
                if path.name != name + ".json" or not re.fullmatch(r"[a-z0-9-]{1,40}", name):
                    raise ValueError("Invalid pytest lab record")
                if not re.fullmatch(r"[0-9a-f]{32}|[0-9a-f]{64}", token):
                    raise ValueError("Invalid pytest lab record token")
                home = root / name
                if home.is_symlink():
                    raise ValueError("Unexpected pytest lab symlink")
                if home.exists():
                    with (home / "bootstrap.lock").open("a") as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX)
                        dispose_owned_lab(home, token)
            except Exception as exc:  # noqa: BLE001
                failures.append((path.name, type(exc).__name__))
    if failures:
        raise RuntimeError(f"Uncleaned pytest labs; private registry retained: {failures}")
    # The root was created exclusively by this session, and all registered
    # Docker resources have been removed or were never created.
    remove_owned_tree(root)


def start_watchdog():
    global _watchdog, _original
    if _watchdog is not None:
        return
    _original = {k: os.environ.get(k) for k in (ROOT_ENV, TOKEN_ENV)}
    if active_root() is not None:
        raise ValueError("Nested pytest lab sessions must use the existing owner")
    root = Path(tempfile.mkdtemp(prefix="persea-pytest-"))
    token = secrets.token_hex(32)
    (root / ".owner").write_text(token)
    os.chmod(root / ".owner", 0o600)
    os.environ[ROOT_ENV], os.environ[TOKEN_ENV] = str(root), token
    try:
        _watchdog = subprocess.Popen(
            [sys.executable, "-m", "scripts.learning_lab.pytest_resources", "--watch"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, close_fds=True, start_new_session=True,
            cwd=Path(__file__).resolve().parents[2],
        )
        ready, _, _ = select.select([_watchdog.stdout], [], [], 15)
        if not ready or _watchdog.stdout.readline() != b"ready\n":
            _watchdog.kill()
            _watchdog.wait()
            _watchdog = None
            raise RuntimeError("Pytest lab watchdog did not start")
        _watchdog.stdout.close()
    except BaseException:
        cleanup()
        for key, value in (_original or {}).items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        _original = None
        raise


def stop_watchdog():
    global _watchdog, _original
    if _watchdog is None:
        return
    proc, _watchdog = _watchdog, None
    try:
        proc.stdin.close()
        status = proc.wait(timeout=180)
        if status:
            raise RuntimeError("Pytest lab cleanup failed; private registry retained")
    finally:
        for key, value in (_original or {}).items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        _original = None


if __name__ == "__main__" and sys.argv[1:] == ["--watch"]:
    if active_root() is None:
        raise ValueError("Missing pytest lab ownership")
    print("ready", flush=True)
    sys.stdin.buffer.read()
    cleanup()
