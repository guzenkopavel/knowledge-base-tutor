"""Test-only worker that pauses after one durable draft in ac57-tests."""

import os
import runpy
import signal
import sys

from .ac57_config import instance
from .database import lab_instance, lab_root


def main():
    from services.courses.learning import authoring_jobs
    from services.courses.storage import connect

    original = authoring_jobs._load_grants
    calls = 0

    def pause_after_first(actor, refs):
        nonlocal calls
        calls += 1
        if calls == 2:
            home = lab_root() / lab_instance(instance(), os.environ)
            if os.environ.get("COURSES_HOME") != str(home):
                raise RuntimeError("This hook is restricted to ac57-tests")
            with connect() as db:
                count = db.execute(
                    "SELECT count(*) FROM learning_authoring_blocks WHERE draft->>'proposal' IS NOT NULL"
                ).fetchone()[0]
            if count != 1:
                raise RuntimeError("Expected exactly one saved draft before interruption")
            marker = home / "after-first-draft"
            with os.fdopen(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                f.write("paused\n")
            signal.pause()
            raise RuntimeError("The test worker must be stopped at the pause")
        return original(actor, refs)

    authoring_jobs._load_grants = pause_after_first
    sys.argv = ["web", "--instance", instance(), "--worker", "learning"]
    runpy.run_module("scripts.learning_lab.web", run_name="__main__")


if __name__ == "__main__":
    main()
