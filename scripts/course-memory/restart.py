"""Restart a real, independent Memory API process without interrupting another pilot."""

import os
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from services.courses.companion_client import Companion

home = Path.home() / ".local/share/persea-mv-memory"


@contextmanager
def endpoint():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        listener.listen(10)
        fd = listener.fileno()
        env = dict(
            os.environ,
            COMPANION_SERVICE="memory",
            MEMORY_PROFILE_ROUTES_FILE=str(home / "profile.json"),
            USER_PROFILE_API_URL="http://127.0.0.1:18643",
            HINDSIGHT_API_URL="http://127.0.0.1:18641",
            DATABASE_URL="postgresql://companion_memory:m"
            + (home / "password").read_text().strip()
            + "@127.0.0.1:18639/companion_memory",
        )
        p = subprocess.Popen(
            [
                str(home / "venv/bin/python"),
                "-m",
                "uvicorn",
                "services.common.python_app:create_app",
                "--factory",
                "--fd",
                str(fd),
                "--no-access-log",
                "--log-level",
                "error",
            ],
            env=env,
            pass_fds=(fd,),
        )
        try:
            url = "http://127.0.0.1:" + str(port)
            httpx.get(url + "/health/ready", timeout=60).raise_for_status()
            yield url
        finally:
            p.terminate()
            p.wait(timeout=45)


def probe(url, session):
    c = Companion(
        os.getenv("COURSE_TEST_APP", "a"),
        "demo",
        os.environ["COURSE_TEST_UID"],
        session=session,
    )
    c.cfg["memory"] = url
    packet = c.context("На чём я играю и как ты обещал объяснять?", 1024)
    assert c.valid(packet["packet_id"])
    assert "скрипк" not in str(packet)
    assert "альте" in str(packet["facts"])
    assert "русском" in str(packet["facts"])
    assert [
        (item["promised"], item["fulfilled"]) for item in packet["commitments"]
    ] == [(2, 2), (1, 0)]
    return packet["facts"], packet["commitments"]


if __name__ == "__main__":
    started = time.monotonic()
    with endpoint() as url:
        before = probe(url, "restart-one")
    with endpoint() as url:
        after = probe(url, "restart-two")
    assert before == after
    print(
        "two independent Memory API processes, same facts, same evidence, same deliveries PASS",
        round(time.monotonic() - started, 2),
    )
