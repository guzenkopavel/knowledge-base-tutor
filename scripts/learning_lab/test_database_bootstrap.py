"""Opt-in parallel bootstrap against a new, isolated PostgreSQL container."""

import json
import os
import subprocess
import sys
import uuid

import pytest

from scripts.learning_lab.database import lab_root


@pytest.mark.skipif(os.getenv("LEARNING_LAB_BOOTSTRAP_TEST") != "1", reason="requires Docker")
def test_parallel_bootstrap():
    instance = "bootstrap-" + uuid.uuid4().hex[:16]
    command = [sys.executable, "-m", "scripts.learning_lab.database"]
    workers = []
    try:
        for _ in range(3):
            workers.append(subprocess.Popen(
                [*command, "start", "--instance", instance],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ))
        for worker in workers:
            stdout, stderr = worker.communicate(timeout=300)
            assert worker.returncode == 0, stderr
            assert stdout.count("migrations verified") >= 1
        state = json.loads((lab_root() / instance / "private.json").read_text())
        port = subprocess.check_output(
            ["docker", "port", "learning-pg-" + state["id"][:16], "5432/tcp"], text=True
        ).strip().rsplit(":", 1)[-1]
        env = {**os.environ, "TEST_POOL_DSN": (
            f"postgresql://companion_courses:{state['companion_courses']}@127.0.0.1:{port}/companion_courses"
        )}
        probe = subprocess.run([sys.executable, "-c", """
import os
from services.common.pilot_pool import connection
with connection(os.environ['TEST_POOL_DSN'], 5) as db:
    assert db.execute('SELECT 1').fetchone() == (1,)
"""], env=env, capture_output=True, text=True, timeout=30, check=False)
        assert probe.returncode == 0, probe.stderr
        assert "couldn't stop thread" not in probe.stderr
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=30)
        # The session watchdog removes this registered container and volume.
