"""One-shot execution of a registered matrix action. No service lifecycle or CLI."""
import fcntl
import json
import os
import re
import sqlite3
import subprocess
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from latency_block import LL, OLD, ROOT, correlated, ledger, private_json
from latency_matrix import decode_action


@contextmanager
def operator_lock():
    """Hold for the whole stack lifecycle, including dispatch drain."""
    LL.mkdir(mode=0o700, exist_ok=True)
    with (LL / "operator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def budget_check(directory, meta):
    """Read-only conservative preflight. Dispatch also enforces the shared ledger."""
    cfg = json.loads((directory / "pilot.json").read_text())
    dbpath = (directory / "cost.sqlite").resolve(strict=True)
    if dbpath != (OLD / "cost.sqlite").resolve(strict=True) or cfg["total"] != 10_000_000:
        raise ValueError("Wrong shared budget")
    snapshot = ledger(dbpath)
    routes = ["memory", "tutor"]
    if meta["kind"] == "feedback":
        routes.append("grader")
    if meta["profile"] != "L":
        routes.append(meta["profile"])
    with sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True) as db:
        need = 0
        for route in routes:
            policy = cfg["profiles"][route] if route in "GXF" else cfg[route]
            calls, spent = db.execute("""SELECT count(*),coalesce(sum(coalesce(actual,reserve)),0)
                FROM dispatch WHERE route=? AND state!='unsent'""", (route,)).fetchone()
            if calls >= policy["requests"] or spent + policy["perRequest"] > policy["microUsd"]:
                raise ValueError("Route budget exhausted")
            need += policy["perRequest"]
        if snapshot["spent"] + need > cfg["total"]:
            raise ValueError("Global budget exhausted")
    return snapshot


def action_environment(action, trusted_env):
    """Only registered stimulus fields may come from an action."""
    if "COURSES_QUALITY_TAIL" in trusted_env:
        raise ValueError("Quality tail requires its sealed quality operator")
    meta = action["metadata"]
    arm = meta["version"]
    slot = str(UUID(meta["slot"]))
    subject = str(UUID(action["subject"]))
    index = meta["run"]
    if (arm not in ("A", "D") or meta["profile"] not in ("L", "G", "X", "F")
        or meta["engine"] not in ("reference", "deeptutor")
        or meta["kind"] not in ("feedback", "role", "personal", "interrupt")
        or type(index) is not int or not 1 <= index <= 36):
        raise ValueError("Invalid registered action")
    expected = {
        "LATENCY_ARM": arm, "LIVE_VERSION": "base" if arm == "A" else "candidate",
        "COURSES_ENGINE": meta["engine"], "COURSES_MV_TEST": "1", "COURSES_TTS_ISOLATED": "1",
        "COURSES_TTS_PILOT": "synthetic", "PILOT_VOICE": meta["profile"],
        "PILOT_NEW_SUBJECT": subject, "PILOT_SLOT_" + str(index): slot, "LIVE_FIRST": str(index),
    }
    if meta["kind"] == "feedback":
        expected.update(LIVE_MODE=meta["mode"], LIVE_PAIRS="1", PILOT_SINGLE="1", PILOT_CASE=meta["case"])
        script = "live-measure.ts"
    else:
        expected.update(LIVE_KIND=meta["kind"], LIVE_COUNT="1")
        if meta.get("phase"):
            expected["LIVE_PHASE"] = meta["phase"]
            if meta["action"] == "button":
                expected["PILOT_BUTTON"] = "1"
        else:
            expected["LATENCY_START"] = meta["start"]
        script = "live-dialogue.ts"
    if action["env"] != expected or action["argv"] != ["node", "--import", "tsx", "apps/courses-web/tests/" + script]:
        raise ValueError("Action attempted to override registered settings")
    env = {k:trusted_env[k] for k in (
        "HOME","PATH","LANG","TMPDIR","COURSES_DSN","COURSES_TTS_DIRECTORY",
        "COURSES_COMPANION_CONFIG","COURSE_PILOT_TRACE_SALT","COURSE_PILOT_ACOUSTIC_REVIEW",
        "COURSES_MATRIX_APPROVED","COURSES_QUALITY_APPROVED",
    ) if k in trusted_env}
    env.update(expected)
    env.update(COURSES_ORIGIN="http://127.0.0.1:" + ("19750" if arm == "A" else "19950"),
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    return env


def execute_action(directory, action, trusted_env):
    """Caller holds operator_lock across the stack and this call. Never retry a start."""
    if "COURSES_MATRIX3_APPROVED" in trusted_env or trusted_env.get("COURSES_DIALOGUE_CAMPAIGN") == "matrix3":
        raise ValueError("Matrix3 requires its own runner")
    directory = Path(directory).resolve(strict=True)
    if ("COURSES_QUALITY_TAIL" in trusted_env or directory.parent != LL.resolve()
        or directory.name != "quality1"):
        raise ValueError("Unknown registered matrix directory")
    if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("Unsafe matrix directory")
    meta = action["metadata"]
    slot = str(UUID(action["slot"]))
    if slot != meta["slot"]:
        raise ValueError("Slot mismatch")
    budget_check(directory, meta)
    env = action_environment(action, trusted_env)
    dest = directory / "results"
    dest.mkdir(mode=0o700, exist_ok=True)
    with (dest / (slot + ".start")).open("x") as f:
        f.write("started\n")
        f.flush()
        os.fsync(f.fileno())
    result, state, binding_verified = None, "unknown", False
    try:
        proc = subprocess.run(action["argv"], cwd=ROOT, env=env, capture_output=True, timeout=480)
        if proc.returncode == 0:
            raw = json.loads(proc.stdout)
            state, _ = correlated(raw, directory)
            decoded = decode_action(action, proc.stdout.decode(), state)
            binding_verified = raw.get("binding") == {"profile": meta["profile"], "slot": slot}
            if decoded["outcome"] == "ok" and not binding_verified:
                raise ValueError("Missing verified voice binding")
            # Browser output is synthetic. Retain only the decoder's input fields.
            keys = {"version","engine","mode","kind","phase","run","scenario","outcome","start",
                    "marks","gaps","binding","httpFailure","fullCursor","semanticMatch","memory",
                    "acoustic","acousticReview","trace"}
            cleaned = {k:v for k,v in raw.items() if k in keys}
            if not isinstance(cleaned.get("acousticReview"), str) or not re.fullmatch(
                r"[0-9a-f]{32}", cleaned["acousticReview"]
            ):
                cleaned.pop("acousticReview", None)
            if isinstance(cleaned.get("trace"), dict):
                cleaned["trace"] = {k:v for k,v in cleaned["trace"].items()
                    if (k == "sameSocket" and type(v) is bool) or
                    (k in ("message","call","turn","delivery") and isinstance(v,str)
                     and re.fullmatch(r"[0-9a-f]{32}",v))}
            result = json.dumps(cleaned, sort_keys=True)
            # Verify exactly the persisted representation, not only the browser object.
            decode_action(action, result, state)
    except (ValueError, TypeError, KeyError, subprocess.TimeoutExpired, OSError):
        result = None
        pass
    finally:
        private_json(dest / (slot + ".json"), dict(slot=slot, stdout=result,
                     semanticState=state, bindingVerified=binding_verified))
        try:
            accounting = ledger(directory / "cost.sqlite")
        except (ValueError, sqlite3.Error):
            accounting = {"status":"unknown"}
        private_json(dest / (slot + ".accounting.json"), accounting)
    return result
