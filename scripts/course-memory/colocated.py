"""Optional local pilot transport. Credentials travel only over stdin."""

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import requests


def start_http(stack, root, url):
    cache = Path(
        os.getenv("TIKTOKEN_CACHE_DIR")
        or Path(tempfile.gettempdir()) / "data-gym-cache"
    )
    name = "persea-mv-http-" + os.urandom(6).hex()
    cmd = [
        "docker",
        "run",
        "-i",
        "--rm",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--name",
        name,
        "--network",
        "persea-mv-net",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=32m,mode=1777",
        "--log-driver=none",
    ]
    for port in (18642, 18643):
        cmd.extend(["-p", f"127.0.0.1:{port}:{port}"])
    for path in ("common", "memory", "user_profile", "user-profile/migrations"):
        cmd.extend(["-v", f"{Path.cwd()}/services/{path}:/app/services/{path}:ro"])
    cmd.extend(
        [
            "-v",
            f"{Path(__file__).with_name('runtime.py').resolve()}:/app/runtime.py:ro",
            "-v",
            f"{cache.resolve()}:/tmp/data-gym-cache:ro",
            "persea-course-memory:local",
        ]
    )
    settings = {
        k: os.environ[k]
        for k in (
            "COURSES_TIMINGS",
            "COURSE_SEARCH_TIMEOUT",
            "MEMORY_READ_POOL_SIZE",
            "MEMORY_COURSE_POOL_SIZE",
            "PROFILE_CREDENTIAL_POOL_SIZE",
            "PROFILE_REUSE_VIEW_GATE",
            "COURSE_PROFILE_KEEPALIVE",
            "MEMORY_API_URL",
            "USER_PROFILE_API_URL",
        )
        if k in os.environ
    }
    settings["HINDSIGHT_API_URL"] = "http://persea-mv-hs:8888"

    def internal(value):
        return value.replace("@127.0.0.1:18639/", "@persea-mv-pg:5432/")

    settings["HINDSIGHT_FENCE_DATABASE_URL"] = internal(
        os.environ["HINDSIGHT_FENCE_DATABASE_URL"]
    )
    payload = {
        "settings": settings,
        "urls": {s: internal(url(s)) for s in ("memory", "user-profile")},
        "routes": {
            k: Path(os.environ[k]).read_text()
            for k in ("MEMORY_PROFILE_ROUTES_FILE", "PROFILE_MEMORY_ROUTES_FILE")
        },
    }
    log = stack.enter_context((root / "local-http.log").open("a"))
    child = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT
    )

    def close():
        if child.poll() is None:
            subprocess.run(
                ["docker", "stop", "-t", "3", name],
                check=False,
                timeout=15,
                stdout=subprocess.DEVNULL,
            )
            child.wait(timeout=10)

    stack.callback(close)
    with child.stdin:
        child.stdin.write(json.dumps(payload).encode() + b"\n")
    for _ in range(160):
        if child.poll() is not None:
            break
        try:
            if all(
                requests.get(f"http://127.0.0.1:{port}/health/ready", timeout=1).ok
                for port in (18642, 18643)
            ):
                return child
        except requests.RequestException:
            pass
        time.sleep(0.2)
    raise RuntimeError("colocated Memory/Profile startup")
