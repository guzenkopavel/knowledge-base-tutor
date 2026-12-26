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

from latency_block import LL, OLD, ROOT, ledger, private_json
from latency_matrix import decode_action


@contextmanager
def operator_lock():
    """Hold for the whole stack lifecycle, including dispatch drain."""
    LL.mkdir(mode=0o700, exist_ok=True)
    with (LL / "operator.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def budget_check(directory, meta):
    """Require the entire registered action allocation before starting it.

    The block controller also checks its approved policy and the dispatcher
    enforces the cumulative limits at each actual request.
    """
    from coordinator import ROUTES, hold, upper
    cfg = json.loads((directory / "pilot.json").read_text())
    dbpath = (directory / "cost.sqlite").resolve(strict=True)
    if dbpath != (OLD / "cost.sqlite").resolve(strict=True) or cfg["total"] != 10_000_000:
        raise ValueError("Wrong shared budget")
    snapshot = ledger(dbpath)
    needed = {k: upper(meta, revision=2)[k] for k in ROUTES}
    tariffs = {}
    with sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        for route in ROUTES:
            n = needed[route]
            if not n:
                tariffs[route] = 0
                continue
            policy = cfg.get("profiles", {}).get(route) if route in ("G", "X", "F") else cfg.get(route)
            if not isinstance(policy, dict):
                raise ValueError("Missing route allowance")
            rate = policy.get("perRequest")
            if type(rate) is not int or rate < 0:
                raise ValueError("Invalid route tariff")
            tariffs[route] = rate
            calls, spent = db.execute("""SELECT count(*),coalesce(sum(coalesce(actual,reserve)),0)
                FROM dispatch WHERE route=? AND state!='unsent'""", (route,)).fetchone()
            if calls != snapshot["counts"].get(route, 0):
                raise ValueError("Concurrent route accounting")
            if calls + n > policy["requests"] or spent + n * rate > policy["microUsd"]:
                raise ValueError("Route budget exhausted")
    if snapshot["spent"] + hold(needed, tariffs) > min(cfg["total"], 10_000_000):
        raise ValueError("Global budget exhausted")
    return snapshot


def action_environment(action, trusted_env):
    """Only registered stimulus fields may come from an action."""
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
    reuse = trusted_env.get("COURSES_TURN_DISPATCH_REUSE")
    if (trusted_env.get("COURSES_DIALOGUE_CAMPAIGN") == "matrix3" or
        "COURSES_MATRIX3_GENERATION" in trusted_env or "COURSES_MATRIX3_APPROVED" in trusted_env):
        from latency_campaign import campaign
        if campaign(trusted_env) != "matrix3":
            raise ValueError("Invalid Matrix3 generation")
        if reuse != ("0" if arm == "A" else "1"):
            raise ValueError("Invalid Matrix3 dispatch reuse scope")
    elif reuse not in (None, "0"):
        raise ValueError("Dispatch reuse requires Matrix3 candidate")
    env = {k:trusted_env[k] for k in (
        "HOME","PATH","LANG","TMPDIR","COURSES_DSN","COURSES_TTS_DIRECTORY",
        "COURSES_COMPANION_CONFIG","COURSE_PILOT_TRACE_SALT","COURSE_PILOT_ACOUSTIC_REVIEW",
        "COURSES_MATRIX_APPROVED","COURSES_DIALOGUE_CAMPAIGN","MEMORY_ENGINE_WAKEUP","MEMORY_COURSE_COLD_BANK_WAIT",
        "COURSES_MATRIX3_APPROVED","COURSES_MATRIX3_GENERATION","COURSES_MATRIX_BLOCK","COURSES_MATRIX_STAGE","COURSES_MATRIX_APPROVAL_SHA",
        "COURSES_ASSESSMENT_EARLY_DISPATCH","COURSES_CONFIRMED_PREDECESSOR_DISPATCH",
    ) if k in trusted_env}
    if trusted_env.get("COURSES_DIALOGUE_CAMPAIGN") == "matrix3":
        env["COURSES_TURN_DISPATCH_REUSE"] = reuse
    env.update(expected)
    env.update(COURSES_ORIGIN="http://127.0.0.1:" + ("19750" if arm == "A" else "19950"),
               COURSE_PILOT_ASR="turbo", HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    return env


def load_sample():
    """Cheap host load context only. Never used to select or adjust samples."""
    import math
    try:
        values=os.getloadavg()
        if len(values)!=3 or any(not math.isfinite(v) or v < 0 for v in values):
            values=(None,None,None)
    except (AttributeError,OSError):
        values=(None,None,None)
    try:
        cpus=os.cpu_count()
    except (AttributeError,OSError):
        cpus=None
    return dict(zip(("load1","load5","load15"),(round(v,3) if v is not None else None for v in values)),
                cpuCount=cpus if type(cpus) is int and cpus>0 else None)


def execute_action(directory, action, trusted_env, *, preflight, setup):
    """Caller holds operator_lock across the stack and this call. Never retry a start."""
    if "COURSES_MATRIX3_APPROVED" in trusted_env or trusted_env.get("COURSES_DIALOGUE_CAMPAIGN") == "matrix3":
        raise ValueError("Matrix3 requires its own runner")
    directory = Path(directory).resolve(strict=True)
    if directory.parent != LL.resolve() or directory.name != "matrix2":
        raise ValueError("Unknown registered matrix directory")
    if directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o777 != 0o700:
        raise ValueError("Unsafe matrix directory")
    meta = action["metadata"]
    slot = str(UUID(action["slot"]))
    if slot != meta["slot"]:
        raise ValueError("Slot mismatch")
    preflight(directory, meta)
    env = action_environment(action, trusted_env)
    env["COURSES_MATRIX_APPROVED"] = "1"
    dest = directory / "results"
    dest.mkdir(mode=0o700, exist_ok=True)
    with (dest / (slot + ".start")).open("x") as f:
        f.write("started\n")
        f.flush()
        os.fsync(f.fileno())
    return _execute_started(directory, action, env, setup, dest, slot)


def execute_tail_action(directory, action, trusted_env, *, preflight, setup, plan_sha, approval_sha):
    """Execute one Matrix3 slot after its independently approved stage claim."""
    from latency_matrix_guard import tail_slot_scope, tail_stage_scope
    from latency_campaign import campaign
    from ledger_controller import write_private_once
    from matrix_provision import read
    directory = Path(directory)
    if (directory != LL / "matrix3-r1" or directory.resolve(strict=True) != directory or
        directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o777 != 0o700):
        raise ValueError("Unsafe Matrix3 directory")
    if (campaign(trusted_env) != "matrix3" or trusted_env.get("COURSES_MATRIX3_GENERATION") != "r1" or
        trusted_env.get("COURSES_MATRIX3_APPROVED") != "1" or
        "COURSES_MATRIX_APPROVED" in trusted_env or
        trusted_env.get("COURSES_DIALOGUE_CAMPAIGN") != "matrix3" or
        not isinstance(plan_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", plan_sha) or
        not isinstance(approval_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", approval_sha) or
        trusted_env.get("COURSES_MATRIX_APPROVAL_SHA") != approval_sha):
        raise ValueError("Invalid Matrix3 approval")
    def index(name):
        value = trusted_env.get(name, "")
        if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]*", value):
            raise ValueError("Invalid Matrix3 stage")
        return int(value)
    block, stage = index("COURSES_MATRIX_BLOCK"), index("COURSES_MATRIX_STAGE")
    meta = action["metadata"]
    slot = str(UUID(action["slot"]))
    if slot != action["slot"] or slot != meta["slot"]:
        raise ValueError("Slot mismatch")
    rows = tail_stage_scope(directory, block, stage, meta["version"], approval=approval_sha)
    if [r for r in rows if r["slot"] == slot] != [action]:
        raise ValueError("Unregistered Matrix3 action")
    claim = read(directory / f"block-{block}.start")
    if claim.get("planSha") != plan_sha:
        raise ValueError("Matrix3 plan mismatch")
    preflight(directory, meta)
    env = action_environment(action, trusted_env)
    dest = directory / "results"
    if (not dest.is_dir() or dest.resolve(strict=True) != dest or dest.stat().st_uid != os.getuid()
        or dest.stat().st_mode & 0o777 != 0o700):
        raise ValueError("Unsafe Matrix3 results")
    if any(os.path.lexists(dest / (slot + suffix)) for suffix in (".json", ".accounting.json")):
        raise ValueError("Matrix3 result already exists")
    if not env.get("COURSES_ORIGIN") or not env.get("COURSES_DSN"):
        raise ValueError("Missing Matrix3 connection scope")
    write_private_once(dest / (slot + ".start"),
                       dict(planSha=plan_sha, approvalSha=approval_sha, slot=slot, subject=action["subject"]))
    def guarded_setup(row):
        verified = tail_slot_scope(directory, slot, action["subject"], meta["version"],
                                   env["COURSES_ORIGIN"], env["COURSES_DSN"], claim=(block, stage, approval_sha))
        if verified != action:
            raise ValueError("Matrix3 slot changed")
        setup(row)
    return _execute_started(directory, action, env, guarded_setup, dest, slot)


def _execute_started(directory, action, env, setup, dest, slot):
    meta = action["metadata"]
    result, state, binding_verified = None, "unknown", False
    hindsight = {"state": "unknown", "counts": {}, "classes": {}}
    from matrix_correlation import observation_offset, hindsight_evidence
    observation_start = observation_offset(directory, action["metadata"]["version"])
    load = None
    try:
        setup(action)
        import time
        before=load_sample()
        started=time.monotonic_ns()
        try:
            proc = subprocess.run(action["argv"], cwd=ROOT, env=env, capture_output=True, timeout=480)
        finally:
            elapsed=(time.monotonic_ns()-started)/1_000_000
            load=dict(before=before,after=load_sample(),elapsedMs=round(elapsed,3))
        if proc.returncode == 0:
            raw = json.loads(proc.stdout)
            from matrix_correlation import correlate
            state = correlate(raw, directory)
            hindsight = hindsight_evidence(directory, action["metadata"]["version"], observation_start, raw)
            decoded = decode_action(action, proc.stdout.decode(), state)
            binding_verified = raw.get("binding") == {"profile": meta["profile"], "slot": slot}
            if decoded["outcome"] == "ok" and not binding_verified:
                raise ValueError("Missing verified voice binding")
            # Browser output is synthetic. Retain only the decoder's input fields.
            keys = {"version","engine","mode","kind","phase","run","scenario","outcome","start",
                    "marks","gaps","binding","httpFailure","fullCursor","semanticMatch","memory",
                    "acoustic","acousticReview","trace","setup"}
            cleaned = {k:v for k,v in raw.items() if k in keys}
            if not isinstance(cleaned.get("acousticReview"), str) or not re.fullmatch(
                r"[0-9a-f]{32}", cleaned["acousticReview"]
            ):
                cleaned.pop("acousticReview", None)
            if "setup" in cleaned:
                setup = cleaned["setup"]
                if not isinstance(setup, dict) or not set(setup) <= {"durations", "failure"}:
                    raise ValueError("Invalid setup evidence")
                durations = setup.get("durations", {})
                if (not isinstance(durations, dict)
                    or not set(durations) <= {"initial", "hotel_prepare", "controls"}
                    or any(type(v) is not int or not 0 <= v <= 900000 for v in durations.values())):
                    raise ValueError("Invalid setup duration")
                failure = setup.get("failure")
                if failure is not None and (not isinstance(failure, dict)
                    or set(failure) != {"phase", "kind"}
                    or failure["phase"] not in {"initial", "hotel_prepare", "controls"}
                    or failure["kind"] not in {"timeout", "error"}):
                    raise ValueError("Invalid setup failure")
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
                     semanticState=state, bindingVerified=binding_verified, hindsight=hindsight, load=load))
        try:
            accounting = ledger(directory / "cost.sqlite")
        except (ValueError, sqlite3.Error):
            accounting = {"status":"unknown"}
        private_json(dest / (slot + ".accounting.json"), accounting)
    return result
