"""Explicitly gated adapter to a verified, disposable copy of the pilot harness."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys

sys.dont_write_bytecode = True

from episode_at03 import STEP_IDS, MESSAGE_STEPS, VOICE_STEPS, COMMITMENT_COUNTS
from episode_source import CAMPAIGN, valid_sha
from episode_stage import ROOT, LL, stage_path, preview, build_stage, verify_stage, episode_hash


def private(path):
    path = Path(path)
    if path.resolve(strict=True) != path:
        raise ValueError("unsafe_path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or st.st_mode & 0o077 or st.st_nlink != 1):
            raise ValueError("unsafe_file")
        return f.read()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prove_stopped(ops, run=subprocess.run):
    """A cleanup error permits reconciliation only after independent stop proof."""
    if ops.processes or ops.clusters or ops.last_arm not in ("A", "D") or ops.base.name != CAMPAIGN:
        raise ValueError("stop_unproven")
    owner = ops.plan["run"]
    prefix = "persea-latency5-" + CAMPAIGN + "-" + ops.last_arm
    for suffix in ("-hs", "-pg"):
        name = prefix + suffix
        result = run(["docker", "container", "inspect", "--format",
                      '{{.State.Running}} {{index .Config.Labels "persea.diag"}}', name],
                     capture_output=True, text=True, timeout=15)
        if result.returncode:
            if result.stderr.strip() not in ("Error: No such container: " + name,
                    "Error response from daemon: No such container: " + name):
                raise ValueError("stop_unproven")
        elif result.stdout.strip() != "false " + owner:
            raise ValueError("stop_unproven")


def pilot_imports():
    stage = stage_path()
    for path in (str(ROOT / "scripts/course-episodes"), str(stage / "scripts/course-pilot"), str(ROOT)):
        if path in sys.path:
            sys.path.remove(path)
        sys.path.insert(0, path)


def arm_state(base, arm, continuation, plan, snapshot, seal_sha):
    """D is first. A needs an independently approved, fully settled D receipt."""
    base = Path(base)
    if arm not in ("D", "A") or (base / "quarantine.start").exists():
        raise ValueError("wrong_arm")
    if arm == "D":
        if continuation is not None or list(base.glob("*.start")):
            raise ValueError("campaign_consumed")
        return plan["baseline"], {}
    if not valid_sha(continuation):
        raise ValueError("continuation_required")
    raw = private(base / "D.ready.json")
    if sha(raw) != continuation:
        raise ValueError("wrong_continuation")
    ready = json.loads(raw)
    if (set(ready) != {"planSha", "sealSha", "resultSha", "accountingSha", "snapshot"}
            or ready["planSha"] != plan["sha"] or ready["sealSha"] != seal_sha
            or ready["snapshot"] != snapshot
            or ready["resultSha"] != sha(private(base / "D.result.json"))
            or ready["accountingSha"] != sha(private(base / "D.accounting.json"))
            or not (base / "run.start").is_file()
            or not (base / "D.approved.start").is_file()
            or not (base / "D.started.json").is_file()
            or (base / "A.approved.start").exists() or (base / "A.started.json").exists()):
        raise ValueError("continuation_changed")
    row = next(r for r in plan["slots"] if r["arm"] == "A")
    if (base / (row["slot"] + ".start")).exists():
        raise ValueError("arm_consumed")
    result = json.loads(private(base / "D.result.json"))
    accounting = json.loads(private(base / "D.accounting.json"))
    if (result.get("arm") != "D" or result.get("evidence", {}).get("status") not in ("complete", "unproven")
            or set(accounting) != {"counts", "spent", "through", "last"}
            or set(accounting["counts"]) != set(plan["armUpper"])
            or any(type(n) is not int or n < 0 or n > plan["armUpper"][r]
                   for r, n in accounting["counts"].items())
            or any(accounting[k] != snapshot[k] for k in ("spent", "through", "last"))):
        raise ValueError("invalid_continuation_evidence")
    return snapshot, accounting["counts"]


def claim_run(ops, plan_sha, cfg):
    from latency_dialogue_run import claim
    if plan_sha != ops.plan["sha"] or cfg != ops.cfg:
        raise ValueError("wrong_registration")
    if ops.phase == "D":
        claim(ops.base / "run.start")
        claim(ops.base / "D.approved.start")
    elif ops.phase == "A":
        claim(ops.base / "A.approved.start")
    else:
        raise ValueError("wrong_arm")


def finish_arm(ops, plan_sha, result):
    if (plan_sha != ops.plan["sha"] or result["arm"] != ops.phase
            or result["evidence"]["status"] not in ("complete", "unproven")
            or not ops.drained or ops.processes or ops.clusters):
        raise ValueError("arm_not_settled")
    accounting = json.loads(private(ops.base / (ops.phase + ".accounting.json")))
    snapshot = ops.snapshot()
    if any(accounting[k] != snapshot[k] for k in ("spent", "through", "last")):
        raise ValueError("accounting_changed")
    ops._private_json(ops.base / (ops.phase + ".result.json"), result)
    if ops.phase == "D":
        ops._private_json(ops.base / "D.ready.json", dict(planSha=plan_sha, sealSha=ops.approval,
            resultSha=sha(private(ops.base / "D.result.json")),
            accountingSha=sha(private(ops.base / "D.accounting.json")), snapshot=snapshot))


def runtime_guard():
    env = os.environ
    arm = env.get("LATENCY_ARM")
    if (arm not in ("A", "D") or env.get("COURSE_EPISODE_ID") != CAMPAIGN
            or env.get("COURSES_EPISODE_HARNESS") != str(stage_path())
            or env.get("COURSES_DIALOGUE_CAMPAIGN") != CAMPAIGN + "-" + arm):
        raise ValueError("wrong_episode")
    base, folder = LL / CAMPAIGN, LL / (CAMPAIGN + "-" + arm)
    if env.get("COURSES_TTS_DIRECTORY") != str(folder):
        raise ValueError("wrong_directory")
    for path in (LL, base, folder):
        st = path.lstat()
        if (path.resolve(strict=True) != path or not stat.S_ISDIR(st.st_mode)
                or st.st_uid != os.getuid() or st.st_mode & 0o077):
            raise ValueError("unsafe_directory")
    seal = private(base / "seal.json")
    if not valid_sha(env.get("COURSE_EPISODE_SEAL")) or sha(seal) != env["COURSE_EPISODE_SEAL"]:
        raise ValueError("wrong_seal")
    plan = json.loads(private(base / "plan.json"))
    payload = dict(plan)
    digest = payload.pop("sha")
    pin = plan["source"]["episode"]
    verify_stage(stage_path(), ROOT, pin["stageSha"])
    pilot_imports()
    from episode_source import digest as hash_object, selected_source
    if (digest != hash_object(payload) or plan.get("campaign") != CAMPAIGN
            or plan["source"] != selected_source(plan["sourceApproval"], LL)):
        raise ValueError("wrong_plan")
    if private(folder / "plan.json") != private(base / "plan.json"):
        raise ValueError("wrong_arm_plan")
    arm_seal = json.loads(private(folder / "seal.json"))
    if (arm_seal.get("parentSeal") != sha(seal)
            or arm_seal.get("pilotSha") != sha(private(folder / "pilot.json"))
            or arm_seal.get("config", {}).get("plan.json") != sha(private(folder / "plan.json"))):
        raise ValueError("wrong_arm_seal")
    rows = [r for r in plan["slots"] if r["arm"] == arm]
    if len(rows) != 1:
        raise ValueError("wrong_slot")
    row = rows[0]
    if (not (base / "run.start").is_file() or not (base / (row["slot"] + ".start")).is_file()
            or (base / "quarantine.start").exists() or not (base / (arm + ".approved.start")).is_file()
            or not (base / (arm + ".started.json")).is_file()):
        raise ValueError("arm_not_claimed")
    return plan, row, digest, sha(seal)


def browser_guard():
    plan, row, digest, seal_sha = runtime_guard()
    env = os.environ
    arm = row["arm"]
    folder = LL / (CAMPAIGN + "-" + arm)
    if (env.get("COURSE_EPISODE_DIR") != str(folder)
            or env.get("COURSE_EPISODE_CONTEXT") != str(folder / "episode-context.json")):
        raise ValueError("wrong_directory")
    context = json.loads(private(folder / "episode-context.json"))
    expected = dict(subject=row["subject"], slots=plan["voices"][arm]["slots"], arm=arm,
                    planSha=digest, sealSha=seal_sha)
    if context != expected:
        raise ValueError("wrong_context")
    from latency_dialogues import guard
    guard(env, purpose="voice")
    return {k: expected[k] for k in ("subject", "slots", "arm")}


def validate_browser(raw):
    if not isinstance(raw, str) or len(raw) > 100_000:
        raise ValueError("invalid_browser")
    result = json.loads(raw)
    if set(result) != {"status", "results"} or result["status"] not in ("complete", "unproven"):
        raise ValueError("invalid_browser")
    rows = result["results"]
    if (not isinstance(rows, list) or len(rows) != len(STEP_IDS)
            or any(set(r) != {"step", "status"} or r["step"] != step
                   or r["status"] not in ("confirmed", "unproven")
                   for step, r in zip(STEP_IDS, rows))):
        raise ValueError("incomplete_browser")
    expected = "complete" if all(r["status"] == "confirmed" for r in rows) else "unproven"
    if result["status"] != expected:
        raise ValueError("inconsistent_browser")
    return result


def browser(ops, arm, row, slots, caps):
    from latency_voice_ops import browser_environment
    if row != ops.current or arm != row["arm"] or ops.base.name != CAMPAIGN:
        raise ValueError("wrong_browser_owner")
    salt = (ops.arm_dir / "trace-salt").read_text()
    env = browser_environment(ops.arm_dir, row, ops.trusted, ops.dsn, ops.credentials,
                              ops.secret, salt, caps, slots, campaign=CAMPAIGN)
    context = dict(subject=row["subject"], slots=slots, arm=arm, planSha=ops.plan["sha"], sealSha=ops.approval)
    ops._private_json(ops.arm_dir / "episode-context.json", context)
    env.update(COURSE_EPISODE_ID=CAMPAIGN, COURSE_EPISODE_DIR=str(ops.arm_dir),
               COURSE_EPISODE_CONTEXT=str(ops.arm_dir / "episode-context.json"),
               COURSE_EPISODE_SEAL=ops.approval, COURSES_EPISODE_HARNESS=str(stage_path()))
    proc = subprocess.Popen(["node", "--import", "tsx", "scripts/course-episodes/at03-browser.ts"],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)
    try:
        stdout, _ = proc.communicate(timeout=7200)
        raw = stdout.decode()
        result = validate_browser(raw)
        if proc.returncode not in (0, 1) or (proc.returncode == 0) != (result["status"] == "complete"):
            raise ValueError("browser_exit_mismatch")
        progress = progress_evidence(ops.arm_dir, result)
        ops.last_metrics = progress
        ops.browser_proven = result["status"] == "complete"
        ops._private_json(ops.base / (arm + ".browser.json"), dict(result=result, progress=progress))
        return raw
    except BaseException:
        diagnostic = dict(status="unproven", stage="browser", category="browser_or_evidence")
        failure = ops.arm_dir / "episode-browser.failure.json"
        if failure.exists():
            try:
                detail = json.loads(private(failure))
                allowed = {"receipt_integrity", "contradiction", "scope_leakage", "voice_transport",
                           "budget", "message_transport", "response_unavailable",
                           "integrity_or_transport", "unknown_failure", "permission", "provenance"}
                if (set(detail) == {"step", "category"} and detail["step"] in (*STEP_IDS, "guard")
                        and detail["category"] in allowed):
                    diagnostic.update(stage=detail["step"], category=detail["category"])
            except (OSError, ValueError, TypeError):
                pass
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                continue
        proc.wait()
        # Keep only ordered, typed step outcomes from a partial journal.
        diagnostic.update(partial_progress(ops.arm_dir))
        # A diagnostic write must never prevent cleanup or mask the failure.
        try:
            ops._private_json(ops.base / (arm + ".browser-failure.json"), diagnostic)
        except OSError:
            pass
        raise



def partial_progress(folder):
    """Sanitize partial outcomes without accepting an incomplete browser run."""
    unknown = dict(completedSteps=0, unprovenSteps=0, failedStep=None)
    try:
        rows = [json.loads(line) for line in private(folder / "episode-browser.progress.jsonl").splitlines()]
        steps = [r for r in rows if r.get("event") == "step"]
        if len(steps) > len(STEP_IDS):
            return unknown
        for i, row in enumerate(steps):
            if (set(row) != {"event", "step", "status"} or row["step"] != STEP_IDS[i]
                    or row["status"] not in ("confirmed", "unproven", "failed")
                    or row["status"] == "failed" and i != len(steps)-1):
                return unknown
        return dict(completedSteps=sum(r["status"] == "confirmed" for r in steps),
                    unprovenSteps=sum(r["status"] == "unproven" for r in steps),
                    failedStep=steps[-1]["step"] if steps and steps[-1]["status"] == "failed" else None)
    except (OSError, ValueError, TypeError, AttributeError):
        return unknown

def progress_evidence(folder, result):
    rows = [json.loads(line) for line in private(folder / "episode-browser.progress.jsonl").splitlines()]
    safe = []
    pos = 0
    for outcome in result["results"]:
        step = outcome["step"]
        expected = (["evidence"] if step in MESSAGE_STEPS else []) + (
            ["audio"] if step in VOICE_STEPS else []) + ["step"]
        for event in expected:
            if pos >= len(rows) or rows[pos].get("event") != event or rows[pos].get("step") != step:
                raise ValueError("progress_order")
            pos += 1
    if pos + 1 != len(rows) or rows[pos] != dict(event="finish", status=result["status"]):
        raise ValueError("progress_length")
    steps = [r for r in rows if r.get("event") == "step"]
    if steps != [dict(event="step", **r) for r in result["results"]]:
        raise ValueError("progress_mismatch")
    statuses = {r["step"]: r["status"] for r in result["results"]}
    for row in rows:
        event = row.get("event")
        if event == "step" and set(row) == {"event", "step", "status"}:
            safe.append(row)
        elif event == "evidence" and set(row) == {
                "event", "step", "journal", "provenance", "commitments",
                "expectedCommitments", "observedCommitments", "commitmentState"}:
            expected_count = COMMITMENT_COUNTS.get(row["step"])
            state = row["commitmentState"]
            observed = row["observedCommitments"]
            if (row["step"] not in MESSAGE_STEPS or row["journal"] is not True or row["provenance"] is not True
                    or row["expectedCommitments"] != expected_count
                    or not (observed is None or type(observed) is int and 0 <= observed <= 3)
                    or state not in ("confirmed", "not_required", "unproven")):
                raise ValueError("invalid_evidence")
            if state == "not_required":
                valid = expected_count is None and observed is None and row["commitments"] is True
            elif state == "confirmed":
                valid = (expected_count is not None and type(observed) is int
                         and observed == expected_count and row["commitments"] is True)
            else:
                valid = row["commitments"] is False and statuses[row["step"]] == "unproven"
            if not valid:
                raise ValueError("invalid_commitment_evidence")
            safe.append(row)
        elif event == "audio" and set(row) == {"event", "step", "audio"}:
            audio = row["audio"]
            if (row["step"] not in STEP_IDS or set(audio) != {
                    "sound", "complete", "partial", "asr", "cursorSamples", "queuedSamples",
                    "sampleRate", "firstPcmMs"}
                    or any(type(audio[k]) is not bool for k in ("sound", "complete", "partial", "asr"))
                    or not audio["sound"] or type(audio["cursorSamples"]) is not int
                    or audio["cursorSamples"] <= 0 or type(audio["queuedSamples"]) is not int
                    or audio["queuedSamples"] < 0 or type(audio["sampleRate"]) is not int
                    or audio["sampleRate"] <= 0 or type(audio["firstPcmMs"]) not in (int, float)
                    or not math.isfinite(audio["firstPcmMs"]) or audio["firstPcmMs"] < 0):
                raise ValueError("invalid_audio")
            if step_is_partial(row["step"]):
                proven = (audio["partial"] and not audio["complete"] and audio["asr"]
                          and audio["queuedSamples"] > 0)
                missed = (statuses[row["step"]] == "unproven" and audio["complete"]
                          and not audio["partial"] and not audio["asr"] and audio["queuedSamples"] == 0)
                unrecognized = (statuses[row["step"]] == "unproven" and audio["partial"]
                                and not audio["complete"] and not audio["asr"] and audio["queuedSamples"] > 0)
                if not (proven or missed or unrecognized):
                    raise ValueError("invalid_partial_audio")
            elif not audio["complete"] or audio["partial"] or audio["queuedSamples"] != 0:
                raise ValueError("invalid_complete_audio")
            safe.append(row)
        elif event == "finish" and row == dict(event="finish", status=result["status"]):
            safe.append(row)
        else:
            raise ValueError("unknown_progress")
    if not safe or safe[-1].get("event") != "finish":
        raise ValueError("missing_finish")
    return safe


def step_is_partial(step):
    return step == "weather_first"


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--build", action="store_true")
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--seal", action="store_true")
    mode.add_argument("--run", choices=("A", "D"))
    parser.add_argument("--source-approval")
    parser.add_argument("--stage-sha")
    parser.add_argument("--seal-sha")
    parser.add_argument("--continuation-sha")
    parser.add_argument("--router-file")
    parser.add_argument("--authorize", action="store_true")
    args = parser.parse_args()
    if args.preview:
        print(json.dumps(dict(episodeTree=episode_hash(), stageSha=preview()), sort_keys=True))
        return
    if not args.authorize or not valid_sha(args.source_approval):
        parser.error("explicit authorization and source approval required")
    sys.path.insert(0, str(ROOT / "scripts/course-pilot"))
    from episode_source import selected_source
    pin = selected_source(args.source_approval, LL)["episode"]
    if args.build:
        if args.stage_sha != pin["stageSha"]:
            parser.error("approved stage SHA required")
        build_stage(stage_path(), ROOT, args.stage_sha)
        return
    verify_stage(stage_path(), ROOT, pin["stageSha"])
    os.environ["COURSES_EPISODE_HARNESS"] = str(stage_path())
    os.environ["COURSE_EPISODE_ID"] = CAMPAIGN
    pilot_imports()
    from latency_voice_prepare import prepare, seal, approve
    if args.prepare:
        prepare(campaign=CAMPAIGN, source_approval=args.source_approval)
    elif args.seal:
        print(seal(campaign=CAMPAIGN))
    else:
        if not valid_sha(args.seal_sha) or not args.router_file:
            parser.error("separate seal and router authorization required")
        if args.run == "A" and not valid_sha(args.continuation_sha):
            parser.error("A requires separate continuation approval")
        if args.run == "D" and args.continuation_sha:
            parser.error("D cannot use continuation")
        router = Path(args.router_file)
        private(router)
        trusted = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "USER", "CHROME_CHANNEL")
                   if k in os.environ}
        approve(args.seal_sha, router, trusted, arm=args.run,
                continuation=args.continuation_sha, campaign=CAMPAIGN)


if __name__ == "__main__":
    main()
