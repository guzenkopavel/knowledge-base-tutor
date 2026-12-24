"""Run the two unchanged pilot HTTP owners next to their PostgreSQL server."""

import json
import os
import sys
import threading
import time
from pathlib import Path

import tiktoken
import uvicorn

from services.common.python_app import create_app


def main():
    os.umask(0o077)
    data = json.loads(sys.stdin.buffer.readline())
    os.environ.update(data["settings"])
    for key, route in data["routes"].items():
        file = Path("/tmp") / key
        file.write_text(route)
        os.environ[key] = str(file)
    tiktoken.get_encoding("o200k_base")
    threads = []
    for service, port in (("memory", 18642), ("user-profile", 18643)):
        os.environ.update(COMPANION_SERVICE=service, DATABASE_URL=data["urls"][service])
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(),
                host="0.0.0.0",
                port=port,
                access_log=False,
                log_level="error",
            )
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        threads.append(thread)
        for _ in range(300):
            if server.started:
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("startup")
    while all(t.is_alive() for t in threads):
        time.sleep(1)
    raise RuntimeError("HTTP worker exited")


if __name__ == "__main__":
    main()
