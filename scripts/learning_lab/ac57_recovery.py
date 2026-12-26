"""Run one interrupted real authoring job in the dedicated ac57-tests database."""

import argparse
import os
import signal
import subprocess
import sys
import time

from .ac57_config import instance
from .database import lab_instance, lab_root, start


def stop(process):
    if process and process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preview")
    args = parser.parse_args()
    if not args.preview.startswith("personal-"):
        parser.error("An existing isolated personal preview is required")
    marker = lab_root() / lab_instance(instance(), os.environ) / "after-first-draft"
    if marker.exists():
        raise RuntimeError("The interruption marker already exists. Inspect the previous run.")
    os.environ.update(start(instance()))
    os.environ["LIBRARY_URL"] = "http://127.0.0.1:19671"
    from services.courses.storage import connect

    def snapshot():
        with connect() as db:
            rows = db.execute(
                """SELECT block,draft_command,draft->>'proposal',status
                FROM learning_authoring_blocks WHERE preview=%s ORDER BY block""",
                (args.preview,),
            ).fetchall()
            jobs = db.execute(
                "SELECT id,status FROM learning_authoring_jobs WHERE preview=%s", (args.preview,)
            ).fetchall()
            spend = db.execute(
                """SELECT request,used FROM learning_authoring_spend
                WHERE preview=%s ORDER BY request""", (args.preview,)
            ).fetchall()
            return rows, jobs, spend

    rows, jobs, spend = snapshot()
    if len(jobs) != 1 or jobs[0][1] != "queued" or spend:
        raise RuntimeError("Expected a new queued preview with no previous model spend")

    def launch(module, *arguments):
        return subprocess.Popen(
            [sys.executable, "-B", "-m", module, *arguments],
            start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    worker = None
    try:
        worker = launch("scripts.learning_lab.ac57_worker")
        deadline = time.monotonic() + 600
        while not marker.exists():
            if worker.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Worker did not reach the durable draft pause")
            time.sleep(1)
        stop(worker)
        rows, jobs, spend = snapshot()
        saved = [(block, command) for block, command, proposal, _ in rows if proposal]
        if len(saved) != 1 or len(jobs) != 1 or jobs[0][1] != "sent" or not spend:
            raise RuntimeError("Unexpected interruption state")
        if any(used is None for _, used in spend):
            raise RuntimeError("The first draft has unresolved spend")
        before_spend = dict(spend)
        # Only the stopped worker's lease in this isolated test database is expired.
        with connect() as db:
            changed = db.execute(
                """UPDATE learning_authoring_jobs SET expires=clock_timestamp()-interval '1 second'
                WHERE preview=%s AND id=%s AND status='sent'""", (args.preview, jobs[0][0])
            ).rowcount
            if changed != 1:
                raise RuntimeError("The isolated lease was not expired")
        worker = launch("scripts.learning_lab.web", "--instance", instance(), "--worker", "learning")
        deadline = time.monotonic() + 900
        while True:
            rows, jobs, spend = snapshot()
            if all(status == "confirmed" for _, status in jobs):
                break
            if worker.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("Recovery did not finish")
            time.sleep(2)
        after_spend = dict(spend)
        if len(after_spend) != len(spend) or any(v is None for v in after_spend.values()):
            raise RuntimeError("Duplicate or unresolved spend")
        if any(after_spend.get(k) != v for k, v in before_spend.items()):
            raise RuntimeError("Previously settled spend changed")
        if not any((block, command) == saved[0] and proposal for block, command, proposal, _ in rows):
            raise RuntimeError("The saved draft was not preserved")
        print("Первый draft сохранён:", saved[0][0], "Запросов до остановки:", len(before_spend))
        print("После восстановления:", [(block, status) for block, _, _, status in rows],
              "Запросов:", len(spend), "Токенов:", sum(after_spend.values()))
        if any(status != "ready" for block, _, _, status in rows if not block.startswith("format-")):
            raise RuntimeError("Required blocks need review")
    finally:
        stop(worker)


if __name__ == "__main__":
    def terminate(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, terminate)
    main()
