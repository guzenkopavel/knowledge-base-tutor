"""Reproduce the sanitized T012 export using stopped PG copies and fixed ledger windows.

Only disposable Unix-socket PG clones are started. No application or worker runs.
"""
from collections import Counter
from contextlib import contextmanager, closing
import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile

import psycopg

from latency_block import LL, OLD, ROOT


def read(path):
    return json.loads(path.read_text())


@contextmanager
def clone(base, courses="native-A"):
    binary = LL / "build-pg17/install/bin/pg_ctl"
    with tempfile.TemporaryDirectory(prefix="pdr-", dir="/tmp") as name:
        tmp = Path(name)
        sock = tmp / "sock"
        sock.mkdir()
        started = []
        try:
            for index, directory in enumerate((courses, "native-pg")):
                src = base / directory / "data"
                if (src / "postmaster.pid").exists() or any(p.is_symlink() for p in src.rglob("*")):
                    raise ValueError("Stopped, standalone PG copy required")
                dst = tmp / directory
                shutil.copytree(src, dst)
                port = 25449 + index
                subprocess.run([str(binary), "-D", str(dst), "-l", str(tmp / (directory + ".log")),
                    "-o", f"-c listen_addresses='' -c unix_socket_directories={sock} -c autovacuum=off "
                          f"-c default_transaction_read_only=on -p {port}", "-w", "start"],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                started.append(dst)
            def connect(database):
                port = 25449 if database == "companion_courses" else 25450
                return psycopg.connect(host=str(sock), port=port, user=database, dbname=database,
                    autocommit=True, options="-c default_transaction_read_only=on")
            yield connect
        finally:
            for dst in reversed(started):
                subprocess.run([str(binary), "-D", str(dst), "-m", "fast", "-w", "stop"],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def database_snapshot(base, subject):
    with clone(base) as connect:
        with connect("companion_courses") as db:
            messages, shown, packets = db.execute("""SELECT count(*),count(*) FILTER (WHERE shown_at IS NOT NULL),
                count(*) FILTER (WHERE packet_id IS NOT NULL) FROM lesson_messages WHERE subject_id=%s""",
                (subject,)).fetchone()
            states = dict(db.execute("""SELECT memory_state,count(*) FROM lesson_messages
                WHERE subject_id=%s GROUP BY 1 ORDER BY 1""", (subject,)).fetchall())
            committed = db.execute("""SELECT count(*) FROM memory_dispatch WHERE subject_id=%s
                AND state='committed'""", (subject,)).fetchone()[0]
        with connect("companion_memory") as db:
            sources = db.execute("SELECT count(*) FROM memory_event_sources WHERE user_id=%s",
                                 (subject,)).fetchone()[0]
            jobs = dict(db.execute("""SELECT j.status,count(*) FROM memory_engine_jobs j
                JOIN memory_event_sources s ON s.service_id=j.source_id
                WHERE s.user_id=%s GROUP BY 1 ORDER BY 1""", (subject,)).fetchall())
            windows = dict(db.execute("""SELECT r.status,count(*) FROM memory_engine_windows w
                JOIN memory_engine_window_runs r USING(window_id) WHERE w.user_id=%s
                GROUP BY 1 ORDER BY 1""", (subject,)).fetchall())
            extraction = dict(db.execute("""SELECT x.status,count(*) FROM memory_profile_extraction_jobs x
                JOIN memory_engine_windows w USING(window_id) WHERE w.user_id=%s GROUP BY 1 ORDER BY 1""",
                (subject,)).fetchall())
        with connect("companion_user_profile") as db:
            claims = db.execute("SELECT count(*) FROM user_profile_claims WHERE user_id=%s",
                                (subject,)).fetchone()[0]
    result = {"coursesMessages": messages, "memoryStates": states, "packetsPresent": packets,
              "shown": shown, "dispatchCommitted": committed, "memorySources": sources,
              "jobs": jobs, "windows": windows, "profileClaims": claims}
    if extraction:
        result["profileExtraction"] = extraction
    return result


def billing_snapshot(opening, closing_id, expected):
    path = (OLD / "cost.sqlite").resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        def window(through):
            rows = db.execute("""SELECT run,router_micro,xai_bound,covered,key_tag,checked FROM billing_window
                WHERE through_id=? ORDER BY seq DESC""", (through,)).fetchall()
            if not rows:
                raise ValueError("Missing reconciled billing window")
            return rows[0]
        before, after = window(opening["through"]), window(closing_id)
        if before[0] != after[0] or before[4] != after[4] or not before[5] or not after[5]:
            raise ValueError("Billing owner or source changed")
        for through, control in ((opening["through"], before), (closing_id, after)):
            covered, last = db.execute("""SELECT count(*),max(rowid) FROM dispatch
                WHERE state!='unsent' AND rowid<=?""", (through,)).fetchone()
            if covered != control[3] or last != through:
                raise ValueError("Missing covered dispatches")
        rows = db.execute("""SELECT run,route,state,actual,count(*) FROM dispatch
            WHERE rowid>? AND rowid<=? GROUP BY run,route,state,actual""",
            (opening["last"], closing_id)).fetchall()
        used = dict.fromkeys(expected, 0)
        for run, route, state, actual, count in rows:
            # The shared ledger preserves unknown dispatches after aggregate reconciliation.
            if run != before[0] or route not in used or state != "unknown" or actual is not None:
                raise ValueError("Unexpected dispatch state or owner")
            used[route] += count
        if used != expected or int(before[1] + before[2]) != opening["spent"]:
            raise ValueError("Billing window does not match recorded dispatches")
        return int(after[1] + after[2]), used


def export():
    campaigns = [LL / "dialogue1", LL / "dialogue2"]
    plans = [read(p / "plan.json") for p in campaigns]
    out = []
    for base, plan in zip(campaigns, plans):
        arm = next(x for x in plan["slots"] if x["arm"] == "A")
        d = next(x for x in plan["slots"] if x["arm"] == "D")
        report = read(base / (arm["slot"] + ".json"))
        if not (base / (arm["slot"] + ".start")).exists() or (base / (d["slot"] + ".start")).exists():
            raise ValueError("Unexpected campaign starts")
        fields = ("step", "scope", "status", "semanticState", "window", "errorType", "failureStage")
        steps = [{k: r[k] for k in fields if k in r} for r in report["partialRecords"]]
        if len(steps) != 25 or [s["step"] for s in steps] != list(range(1, 26)):
            raise ValueError("Incomplete recorded steps")
        opening = plan["baseline"]
        closing_id = report["accounting"]["last"]
        expected = {k: report["dispatches"].get(k, 0) for k in opening["counts"]}
        spent, used = billing_snapshot(opening, closing_id, expected)
        out.append({"attempt": base.name, "A": {"started": True, "valid": False,
            "failurePhase": report["failurePhase"], "exitCode": report["exitCode"],
            "steps": steps, "statusCounts": dict(Counter(s["status"] for s in steps)),
            "databaseSnapshot": database_snapshot(base, arm["subject"])}, "D": {"started": False},
            "billing": {"openingMicroUsd": opening["spent"], "closingReconciledMicroUsd": spent,
                "deltaMicroUsd": spent - opening["spent"], "dispatches": used,
                "openingThrough": opening["through"], "closingThrough": closing_id}})
    return {"feature": "Persea Courses Low Latency Dialogue", "scope": "T012 diagnostic only",
        "attempts": out, "limitations": [
            "No acceptance claim. D was not started in either attempt.",
            "Steps are preserved from sanitized driver output. Per-step memoryState was not recorded.",
            "Database snapshots are post-run aggregates and do not prove readiness at response time.",
            "Semantic unavailable and unproven are distinct from a proven empty result.",
            "Playback was a simulated protocol cursor. No acoustic quality claim is made.",
            "Earlier source and accounting failures are preserved; reconciliation uses the shared ledger."
        ]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    target = ROOT / "KnowledgeBase/SDD/changes/persea-courses-low-latency-dialogue/inputs/dialogue-diagnostics.json"
    if export() != read(target):
        raise SystemExit("Export differs")
    print("Sanitized export matches read-only PG and fixed billing windows")
