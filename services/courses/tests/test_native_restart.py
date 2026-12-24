"""Isolated live test. Kill a worker after the native grade and before Courses.finish."""

import os
import subprocess
import sys
import time

import pytest

from .. import worker
from ..http.auth import hashed
from ..storage import connect, uid
from .client import Client, fixture
from .test_editions import ack, enroll, submissions

pytestmark = pytest.mark.skipif(
    os.getenv("COURSES_RESTART_TEST") != "1", reason="dedicated idle DeepTutor pilot"
)


def test_crash_after_native_receipt():
    assert os.environ["COURSES_ENGINE"] == "deeptutor"
    assert os.environ["COURSES_WARM_TUTOR"] == "1"
    login = uid() + uid()
    with connect() as db:
        db.execute(
            "INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES('a','demo',%s,'{learn}',%s)",
            (uid(), hashed(login)),
        )
    client = Client(login)
    path = enroll(client, fixture())
    client.post(path + "/actions", {"action": "start"}, client.get(path)["version"])
    script = """
from services.courses import worker,lesson
from services.courses.engine.deeptutor.lease import pool
import sys,os
assert worker.tick(lesson.apply)
assert pool.idle is not None
print("parked",pool.idle.value[2].child.pid,flush=True)
assert sys.stdin.readline().strip()=="evaluate"
claimed=worker.claim()
assert claimed.action=="evaluate"
answer=worker.dispatch(claimed)
assert answer.state=="confirmed" and answer.data["native"]
os._exit(71)
"""
    with subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "COURSES_TIMINGS": "0"},
    ) as proc:
        try:
            line = proc.stdout.readline().strip()
            assert line.startswith("parked ")
            pid = int(line.split()[1])
            v = ack(client, path)
            key = uid()
            body = {"action": "answer", "text": "Could I get a cup of tea, please?"}
            op = client.post(submissions(path, v), body, v["version"], key)[
                "operationId"
            ]
            proc.stdin.write("evaluate\n")
            proc.stdin.flush()
            assert proc.wait(timeout=170) == 71
        finally:
            if proc.poll() is None:
                proc.kill()
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.1)
    else:
        pytest.fail("Child survived worker crash")
    assert not worker.claim()
    with connect() as db:
        assert (
            db.execute(
                "UPDATE outbox SET available=now() WHERE op=%s AND tries=1", (op,)
            ).rowcount
            == 1
        )
    # A second worker can read the local evidence without an API key or model.
    child = """
from services.courses import worker,lesson
lease=worker.claim()
assert lease.tries==2
result=worker.dispatch(lease)
assert result.state=="confirmed" and result.data["native"]
worker.finish(lease,result,lesson.apply)
"""
    env = {k: v for k, v in os.environ.items() if "ROUTER" not in k}
    subprocess.run([sys.executable, "-c", child], env=env, timeout=10, check=True)
    assert (
        client.post(submissions(path, v), body, v["version"], key)["operationId"] == op
    )
    assert client.get("/operations/" + op)["state"] == "confirmed"
    assert len(client.get(path + "/progress")["attempts"]) == 1
    with connect() as db:
        assert db.execute(
            "SELECT count(*) FROM verdicts WHERE op=%s", (op,)
        ).fetchone() == (1,)
        assert db.execute(
            "SELECT count(*) FROM inbox WHERE op=%s", (op,)
        ).fetchone() == (1,)
