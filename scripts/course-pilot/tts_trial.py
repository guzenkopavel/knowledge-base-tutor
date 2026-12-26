"""Execute a registered slot locally, once. The caller starts the matching stack."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path
from uuid import UUID

from tts_series import LIVE, ROOT, manifest


def ready():
    import psycopg

    idle = LIVE["idle_capacity"](os.getloadavg()[0], os.cpu_count() or 1)
    if idle is None:
        return False
    probes = []
    for _ in range(2):
        with psycopg.connect(os.environ["COURSES_DSN"], connect_timeout=5) as db:
            batch = []
            for _ in range(100):
                start = time.monotonic()
                db.execute("SELECT 1").fetchone()
                batch.append((time.monotonic() - start) * 1000)
            probes.append(batch)
    return LIVE["normal_load"](idle, probes)


def observation(row, result):
    outcome = result["outcome"]
    marks = result.get("marks", {})
    correct = outcome == "ok"
    if not correct:
        outcome = {
            "cancelled": "cancelled",
            "not_started": "not_started",
            "lost": "unknown",
        }.get(outcome, "interrupted" if "sound" in marks else "before_audio")
    data = dict(
        slot=row["slot"],
        outcome=outcome,
        verified=correct,
        marks=marks,
        gaps=result.get("gaps"),
    )
    if row["cell"] in ("role", "personal"):
        data.update(
            semanticMatch=result.get("semanticMatch") is True,
            scope=row["cell"] if result.get("memory") == "ready" else None,
        )
    return data


def matches_trial(row, result):
    if result.get("binding") != {"profile": row["profile"], "slot": row["slot"]}:
        return False
    index = row["index"] or 1
    if (
        result.get("version") != "candidate"
        or result.get("engine") != row["engine"]
        or result.get("run") != index
    ):
        return False
    if row["series"] == "warm":
        return result.get("kind") == (
            "feedback" if row["cell"] in {"review", "auto"} else row["cell"]
        ) and result.get("mode") == ("auto" if row["cell"] == "auto" else "review")
    return (result.get("phase") or None) == row.get("phase") and all(
        result.get(k) == row.get(k) for k in ("kind", "mode", "scenario")
    )


def execute(folder, plan, row, subject):
    if (
        os.environ.get("COURSES_ENGINE") != row["engine"]
        or os.environ.get("COURSES_TTS_ISOLATED") != "1"
    ):
        raise ValueError("Wrong engine or environment")
    if os.environ.get("COURSES_ORIGIN") != "http://127.0.0.1:18850":
        raise ValueError("Wrong candidate origin")
    config = json.loads((folder / "pilot.json").read_text())
    if config["run"] != plan["run"] or (
        row["profile"] != "L" and row["profile"] not in config["profiles"]
    ):
        raise ValueError("Missing registered profile")
    if ["a", "demo", subject] not in json.loads((folder / "cohort.json").read_text()):
        raise ValueError("Unregistered synthetic subject")
    if not ready():
        raise RuntimeError("Host busy; slot has not started")
    slot = row["slot"]
    index = row["index"] or 1
    kind = row["cell"]
    feedback = kind in ("review", "auto")
    env = {
        k: os.environ[k]
        for k in (
            "HOME",
            "LANG",
            "TMPDIR",
            "PATH",
            "COURSES_DSN",
            "COURSES_ENGINE",
            "COURSES_TTS_ISOLATED",
            "COURSES_ORIGIN",
            "COURSES_COMPANION_CONFIG",
            "COURSES_TTS_DIRECTORY",
        )
        if k in os.environ
    }
    env.update(
        COURSES_MV_TEST="1",
        LIVE_VERSION="candidate",
        PILOT_SINGLE="1",
        PILOT_CASE=row.get("case", "success"),
        PILOT_VOICE=row["profile"],
        PILOT_NEW_SUBJECT=subject,
        LIVE_FIRST=str(index),
        LIVE_COUNT="1",
        LIVE_MODE=kind if feedback else "review",
        LIVE_KIND="interrupt" if row.get("phase") else kind,
        LIVE_PHASE=row.get("phase", ""),
    )
    env["PILOT_BUTTON"] = "1" if row["series"] == "button" else "0"
    env["PILOT_SLOT_" + str(index)] = slot
    dest = folder / "trials"
    dest.mkdir(mode=0o700, exist_ok=True)
    with (dest / (slot + ".start")).open("x") as f:
        print(time.time_ns(), file=f, flush=True)
        os.fsync(f.fileno())
    data = dict(slot=slot, outcome="unknown")
    try:
        target = "live-measure" if feedback else "live-dialogue"
        proc = subprocess.run(
            ["node", "--import", "tsx", f"apps/courses-web/tests/{target}.ts"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            env=env,
            timeout=480,
        )
        result = json.loads(proc.stdout)
        if matches_trial(row, result):
            data = observation(row, result)
    finally:
        with (dest / (slot + ".json")).open("x") as f:
            json.dump(data, f)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("slot", type=UUID)
    parser.add_argument("subject", type=UUID)
    args = parser.parse_args()
    path = Path(os.environ["COURSES_TTS_DIRECTORY"])
    plan = json.loads((path / "series.json").read_text())
    if plan != manifest(plan["run"], plan.get("extra", [])):
        raise ValueError("Input drift")
    execute(
        path,
        plan,
        next(r for r in plan["slots"] if r["slot"] == str(args.slot)),
        str(args.subject),
    )
