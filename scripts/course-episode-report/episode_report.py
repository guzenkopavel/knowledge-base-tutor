"""Read-only, privacy-preserving AT-03 episode evidence report."""
import argparse
import ast
from collections import Counter
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from uuid import UUID, uuid5

STEPS = (
    "fact_violin", "correction_viola", "addition_guitar", "pad_before_1", "pad_before_2",
    "pad_before_3", "correction_window", "promise_cafe", "scene_cafe", "grade_cafe",
    "weather_first", "weather_repeat", "weather_other", "advance_hotel", "scene_hotel",
    "mentor_hotel", "resume_cafe", "personal_check", "withdrawal_viola", "fact_check",
    "pad_after_1", "pad_after_2", "withdrawal_window",
)
NON_MESSAGES = {"correction_window", "grade_cafe", "advance_hotel", "withdrawal_window"}
VOICES = {"scene_cafe": "L", "weather_first": "G", "weather_repeat": "X", "weather_other": "F",
          "scene_hotel": "L", "mentor_hotel": "L", "resume_cafe": "L", "personal_check": "L"}
COMMITMENTS = dict(promise_cafe=0, weather_first=1, weather_repeat=1, weather_other=2,
                   personal_check=2, withdrawal_viola=2, fact_check=2, pad_after_1=2, pad_after_2=2)
FACTS = {"correction_viola", "addition_guitar", "personal_check", "withdrawal_viola", "fact_check"}
TARIFF = dict(G=120000, F=0, X=15360, tutor=22000, grader=22000, memory=22000)
UPPER = dict(G=3, F=3, X=3, tutor=38, grader=6, memory=256)


def require(ok):
    if not ok:
        raise ValueError("invalid_evidence")


def valid_sha(s):
    return isinstance(s, str) and re.fullmatch(r"[0-9a-f]{64}", s) is not None


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(obj):
    return sha(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def source_tree(root):
    require(root.resolve(strict=True) == root and root.is_dir())
    inventory = {}
    for path in sorted(root.rglob("*")):
        if "__pycache__" in path.relative_to(root).parts:
            continue
        require(not path.is_symlink())
        if path.is_file() and path.suffix in (".py", ".ts"):
            require(path.stat().st_size <= 4_000_000)
            inventory[str(path.relative_to(root))] = sha(path.read_bytes())
    require(bool(inventory))
    return digest(inventory)


def stimulus_sha(root):
    # Read the literal contract without executing the episode entrypoint.
    path = root / "episode_at03.py"
    require(path.resolve(strict=True) == path and path.stat().st_size <= 4_000_000)
    tree = ast.parse(path.read_text())
    nodes = [n for n in tree.body if isinstance(n, ast.Assign)
             and any(isinstance(t, ast.Name) and t.id == "STEPS" for t in n.targets)]
    require(len(nodes) == 1)
    steps = ast.literal_eval(nodes[0].value)
    require(len(steps) == len(STEPS) and all(isinstance(x, (tuple, list)) and len(x) == 2
            and isinstance(x[1], str) for x in steps))
    return digest(steps)


def directory(path):
    st = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISDIR(st.st_mode)
            and st.st_uid == os.getuid() and not st.st_mode & 0o077)


def read(path, limit=2_000_000):
    require(path.resolve(strict=True) == path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                and not st.st_mode & 0o077 and st.st_nlink == 1 and st.st_size <= limit)
        raw = f.read(limit + 1)
        require(len(raw) <= limit)
        return raw


def obj(path):
    raw = read(path)
    return json.loads(raw), sha(raw)


def optional(path):
    if not path.exists() and not path.is_symlink():
        return None
    return obj(path)[0]


def marker(path):
    raw = read(path, 64)
    require(re.fullmatch(rb"[0-9]{1,24}\n", raw) is not None)


def integer(n, maximum):
    return type(n) is int and 0 <= n <= maximum


def allocation(run):
    seed = UUID(run)
    rows, voices = [], {}
    for arm in "AD":
        ns = uuid5(seed, "voice/" + arm)
        subject = str(uuid5(ns, "at03/learner"))
        rows.append(dict(run=run, arm=arm, slot=str(uuid5(ns, "account")),
                         subject=subject, phase="voice_memory"))
        voices[arm] = dict(subject=subject, slots=[str(uuid5(ns, f"at03/slot/{i}")) for i in range(24)],
            profiles=list("GXFL"), stages=["scene1", "partial", "repeat", "other", "scene2", "mentor", "resume", "personal"],
            maxMessages=19, maxTutorDispatches=38, maxExternalSpeechDispatches=9,
            maxDispatchesPerProfile=dict(G=3, X=3, F=3),
            preflight="count exact product phrases and reserve against live ledger before speak",
            maxSpokenCharacters=240, automaticRetries=0, requiresOperatorBudgetAndExclusiveJournal=True)
    return rows, voices


def verify_plan(base, source_path, source_sha, seal_sha, tree_sha, tree):
    require(valid_sha(source_sha) and valid_sha(seal_sha) and valid_sha(tree_sha))
    source, actual_source = obj(source_path)
    plan, plan_file_sha = obj(base / "plan.json")
    seal, actual_seal = obj(base / "seal.json")
    require(actual_source == source_sha and actual_seal == seal_sha)
    require(set(source) == {"baseApproval", "episodeTree", "stageSha", "predecessor", "reviewer", "verdict"}
            and all(valid_sha(source[k]) for k in ("baseApproval", "episodeTree", "stageSha"))
            and source["reviewer"] == "Astra" and source["verdict"] == "approved")
    require(source["episodeTree"] == tree_sha and source_tree(tree) == tree_sha)
    payload = dict(plan)
    plan_sha = payload.pop("sha")
    require(valid_sha(plan_sha) and digest(payload) == plan_sha
            and plan["campaign"] == "at03-episode1" and plan["sourceApproval"] == source_sha
            and plan["source"]["episode"] == source)
    rows, voices = allocation(plan["run"])
    require(plan["slots"] == rows and plan["voices"] == voices
            and plan["armUpper"] == UPPER and plan["upper"] == {k: 2*v for k, v in UPPER.items()}
            and plan["tariffs"] == TARIFF and plan["total"] == 10_000_000)
    require(plan["voiceCaps"] == {a: {p: dict(requests=3, microUsd=3*TARIFF[p])
                                     for p in "GXF"} for a in "AD"})
    scenario = dict(version="at03-episode1", steps=list(STEPS), stimulusSha=stimulus_sha(tree),
                    profiles=["G", "X", "F", "L"], automaticRetries=0,
                    correction=["viola", "guitar"], withdrawal=["guitar"])
    require(plan["scenario"] == scenario and set(plan["nominal"]) == set(TARIFF)
            and all(integer(n, 10**15) for n in plan["nominal"].values()))
    require(plan["genesis"] == digest(dict(version="at03-episode1", source=plan["source"],
        predecessor=plan["predecessor"], baseline=plan["baseline"], nominal=plan["nominal"],
        scenario=scenario, approval=source_sha, armUpper=UPPER, tariffs=TARIFF, total=10_000_000)))
    pilot, pilot_sha = obj(base / "pilot.json")
    require(seal["protocol"] == plan_file_sha and seal["config"]["plan.json"] == plan_file_sha
            and seal["config"]["pilot.json"] == pilot_sha
            and seal["config"]["manifest-setup.json"] == sha(read(base / "manifest-setup.json")))
    require(pilot["total"] == plan["total"] and str(UUID(pilot["run"])) == pilot["run"])
    for key in ("source", "baseline", "learningEngine", "deepTutorSource"):
        require(valid_sha(seal[key]))
    return plan, pilot, dict(sourceApprovalSha=source_sha, episodeTreeSha=source["episodeTree"],
        stageSha=source["stageSha"], sealSha=seal_sha, planFileSha=plan_file_sha,
        planCanonicalSha=plan_sha, sealedSourceSha=seal["source"], sealedBaselineSha=seal["baseline"],
        sealedLearningEngineSha=seal["learningEngine"], sealedDeepTutorSha=seal["deepTutorSource"])


def read_progress(path):
    raw = read(path, 200_000)
    require(not raw or raw.endswith(b"\n"))
    return [json.loads(line) for line in raw.splitlines()]


def audio_check(step, audio, status):
    require(set(audio) == {"sound", "complete", "partial", "asr", "cursorSamples", "queuedSamples",
                           "sampleRate", "firstPcmMs"})
    require(all(type(audio[k]) is bool for k in ("sound", "complete", "partial", "asr"))
            and audio["sound"] and integer(audio["cursorSamples"], 600_000_000) and audio["cursorSamples"] > 0
            and integer(audio["queuedSamples"], 600_000_000)
            and integer(audio["sampleRate"], 96000) and audio["sampleRate"] >= 8000
            and type(audio["firstPcmMs"]) in (int, float) and math.isfinite(audio["firstPcmMs"])
            and 0 <= audio["firstPcmMs"] <= 7_200_000)
    if step == "weather_first":
        proven = audio["partial"] and not audio["complete"] and audio["asr"] and audio["queuedSamples"] > 0
        missed = status == "unproven" and audio["complete"] and not audio["partial"] and not audio["asr"] and not audio["queuedSamples"]
        unknown = status == "unproven" and audio["partial"] and not audio["complete"] and not audio["asr"] and audio["queuedSamples"] > 0
        require(proven or missed or unknown)
    else:
        require(audio["complete"] and not audio["partial"] and audio["queuedSamples"] == 0)


def parse_progress(events, running=False):
    rows = [dict(step=s, status="not_started", evidence=None, audio=None,
                 phase=phase(i), factCheckReported="not_started" if s in FACTS else None)
            for i, s in enumerate(STEPS)]
    index, pending, finish = 0, {}, None
    for event in events:
        require(isinstance(event, dict) and finish is None)
        kind = event.get("event")
        if kind == "finish":
            require(event.get("status") in ("complete", "unproven"))
            require(set(event) == {"event", "status"} or
                    set(event) == {"event", "step", "status"} and index < len(STEPS)
                    and event["step"] == STEPS[index] and event["status"] == "unproven")
            if event["status"] == "complete":
                require(index == len(STEPS) and all(r["status"] == "confirmed" for r in rows))
            finish = event["status"]
            continue
        require(index < len(STEPS) and event.get("step") == STEPS[index])
        step = STEPS[index]
        expected = (["evidence"] if step not in NON_MESSAGES else []) + (["audio"] if step in VOICES else [])
        if kind == "step":
            require(set(event) == {"event", "step", "status"} and event["status"] in ("confirmed", "unproven", "failed"))
            status = event["status"]
            require(status == "failed" or list(pending) == expected)
            if "audio" in pending:
                audio_check(step, pending["audio"], status)
            rows[index].update(status=status, **pending)
            index += 1
            pending = {}
            if status == "failed":
                require(index == len(STEPS) or event is events[-1] or events[events.index(event)+1].get("event") == "finish")
            continue
        require(len(pending) < len(expected) and kind == expected[len(pending)])
        if kind == "evidence":
            require(set(event) == {"event", "step", "journal", "provenance", "commitments",
                                   "expectedCommitments", "observedCommitments"})
            require(all(event[k] is True for k in ("journal", "provenance", "commitments"))
                    and event["expectedCommitments"] == COMMITMENTS.get(step)
                    and event["observedCommitments"] == COMMITMENTS.get(step)
                    and type(event["expectedCommitments"]) is type(COMMITMENTS.get(step))
                    and type(event["observedCommitments"]) is type(COMMITMENTS.get(step)))
            pending["evidence"] = {k: event[k] for k in ("journal", "provenance", "commitments",
                                                         "expectedCommitments", "observedCommitments")}
        elif kind == "audio":
            require(set(event) == {"event", "step", "audio"})
            audio_check(step, event["audio"], "unproven")
            pending["audio"] = event["audio"]
    if pending and index < len(STEPS):
        rows[index].update(status="unknown", **pending)
    elif running and finish is None and index < len(STEPS) and (index == 0 or rows[index-1]["status"] != "failed"):
        rows[index]["status"] = "unknown"
    return rows, finish


def phase(i):
    if i < STEPS.index("correction_window"):
        return "before_correction_window"
    if i == STEPS.index("correction_window"):
        return "correction_window"
    if i < STEPS.index("withdrawal_window"):
        return "before_withdrawal_window"
    return "withdrawal_window"


def claimed_slots(folder, slots):
    directory(folder)
    expected = set(slots)
    claimed = set()
    for path in folder.glob("voice-slot-*.used"):
        slot = path.name[len("voice-slot-"):-len(".used")]
        require(slot in expected and read(path, 0) == b"")
        claimed.add(slot)
    for i in range(4):
        block = slots[i*6:(i+1)*6]
        n = sum(s in claimed for s in block)
        require(set(block[:n]) == claimed.intersection(block))
    return claimed


def ledger_arm(db, plan, pilot, arm, boundary, end, claimed):
    slots = plan["voices"][arm]["slots"]
    slot_map = {s: "GXFL"[i//6] for i, s in enumerate(slots)}
    counts, states, per_slot, anomalies, holds = Counter(), Counter(), {}, Counter(), Counter()
    reserved = 0
    rows = db.execute("""SELECT d.run,d.slot,d.ordinal,d.route,d.state,d.reserve,d.actual,d.status,
        s.outcome,s.samples FROM dispatch d LEFT JOIN synthesis s USING(run,slot,ordinal)
        WHERE d.rowid>? AND d.rowid<=? ORDER BY d.rowid""", (boundary, end))
    for run, slot, ordinal, route, state, hold, actual, http, synthesis, samples in rows:
        if run != pilot["run"] or route not in TARIFF:
            anomalies["foreignRunOrRoute"] += 1
            continue
        if state != "unsent":
            counts[route] += 1
        states[state if state in ("unknown", "settled", "reserved", "dispatched", "failed", "unsent") else "other"] += 1
        if state != "unsent" and type(hold) is int and hold >= 0:
            reserved += hold
            holds[route] += hold
        if hold != TARIFF[route]:
            anomalies["tariff"] += 1
        if state in ("reserved", "dispatched", "failed") or state == "unsent" and actual != 0:
            anomalies["pendingOrFailed"] += 1
        if route in "GFX":
            if slot_map.get(slot) != route or slot not in claimed or not integer(ordinal, 2):
                anomalies["unboundVoice"] += 1
                continue
            entry = per_slot.setdefault(slot, [])
            if any(r["ordinal"] == ordinal for r in entry):
                anomalies["duplicateVoice"] += 1
            ok = http == 200 and synthesis == "ok" and integer(samples, 1_000_000_000) and samples > 0
            entry.append(dict(ordinal=ordinal, state=state if state in ("unknown", "settled", "reserved", "dispatched", "failed", "unsent") else "other",
                              httpStatus=http if integer(http, 599) else None,
                              samples=samples if integer(samples, 1_000_000_000) else None,
                              reservedMicroUsd=hold if integer(hold, 10_000_000) else None, synthesisProven=ok))
            if not ok and state != "unsent":
                anomalies["synthesisUnproven"] += 1
    for entries in per_slot.values():
        if [r["ordinal"] for r in entries] != list(range(len(entries))):
            anomalies["voiceOrdinal"] += 1
    for route, n in counts.items():
        if n > UPPER[route]:
            anomalies["routeOverLimit"] += 1
    return dict(counts=dict(counts), states=dict(states), reservedMicroUsd=reserved, reservedByRoute=dict(holds),
                anomalies=dict(anomalies)), per_slot


def billing_snapshot(db, snapshot, global_counts=False):
    last, through, spent = (snapshot[k] for k in ("last", "through", "spent"))
    require(all(integer(n, 10**15) for n in (last, through, spent)) and through <= last)
    require(last == 0 or db.execute("SELECT 1 FROM dispatch WHERE rowid=?", (last,)).fetchone())
    if global_counts:
        counts = dict(db.execute("SELECT route,count(*) FROM dispatch WHERE rowid<=? AND state!='unsent' GROUP BY route",
                                 (last,)))
        require(snapshot["counts"] == {r: counts.get(r, 0) for r in TARIFF})
    matches = []
    for seq, router, xai in db.execute(
            "SELECT seq,router_micro,xai_bound FROM billing_window WHERE through_id=?", (through,)):
        tail = db.execute("""SELECT coalesce(sum(coalesce((m.nano+999)/1000,d.actual,d.reserve)),0)
            FROM dispatch d LEFT JOIN memory_receipt m USING(run,slot,ordinal)
            WHERE d.rowid>? AND d.rowid<=? AND d.state!='unsent'""", (through, last)).fetchone()[0]
        if router + xai + tail == spent:
            matches.append((seq, router, xai))
    require(matches and len({(r, x) for _, r, x in matches}) == 1)
    return max(matches)


def verify_budget(db, cfg, last, upper, expected_nominal=None):
    rows = list(db.execute("""SELECT route,count(*),sum(coalesce(actual,reserve)) FROM dispatch
        WHERE rowid<=? AND state!='unsent' GROUP BY route""", (last,)))
    require(all(r in TARIFF and integer(n, 10**12) and integer(v, 10**15) for r, n, v in rows))
    counts = {r: 0 for r in TARIFF}
    nominal = {r: 0 for r in TARIFF}
    for r, n, v in rows:
        counts[r], nominal[r] = n, v
    if expected_nominal is not None:
        require(nominal == expected_nominal)
    require(cfg["total"] == 10_000_000 and cfg["requests"] == sum(counts.values()) + sum(upper.values()))
    for r in TARIFF:
        p = cfg["profiles"][r] if r in "GXF" else cfg[r]
        require(p["perRequest"] == TARIFF[r] and p["requests"] == counts[r] + upper[r]
                and p["microUsd"] == nominal[r] + upper[r] * TARIFF[r])
        if r == "X":
            require(p["tariff"] == "dec24-xai-15" and integer(p["maxBytes"], 65536)
                    and 15 * p["maxBytes"] <= TARIFF[r])
    return counts


def arm_report(base, folder, arm, plan, pilot, db, previous_last, seal_sha):
    directory(folder)
    slots = plan["voices"][arm]["slots"]
    claimed = claimed_slots(folder, slots)
    boundary = optional(base / ("arm-" + arm + ".boundary.json"))
    started = optional(base / (arm + ".started.json"))
    progress_path = folder / "episode-browser.progress.jsonl"
    events = read_progress(progress_path) if progress_path.exists() else []
    rows, finish = parse_progress(events, running=bool(started))
    result = optional(base / (arm + ".result.json"))
    browser = optional(base / (arm + ".browser.json"))
    accounting = optional(base / (arm + ".accounting.json"))
    failure = (base / (arm + ".failure.json")).exists() or (base / (arm + ".browser-failure.json")).exists()
    if not started:
        require(not boundary and not events and not claimed and not result and not browser and not accounting and not failure)
        slot = next(r["slot"] for r in plan["slots"] if r["arm"] == arm)
        claim_paths = [base / (slot + ".start"), base / ("run.start" if arm == "A" else "D.approved.start")]
        if any(p.exists() or p.is_symlink() for p in claim_paths):
            for p in claim_paths:
                if p.exists() or p.is_symlink():
                    marker(p)
            return dict(arm=arm, state="unproven", steps=rows, reportedFinish=None,
                        accountingPresent=False), previous_last
        return dict(arm=arm, state="not_started", steps=rows, reportedFinish=None), previous_last
    marker(base / ("run.start" if arm == "A" else "D.approved.start"))
    account_slot = next(r["slot"] for r in plan["slots"] if r["arm"] == arm)
    marker(base / (account_slot + ".start"))
    require(started == dict(status="started", arm=arm) and boundary
            and boundary["arm"] == arm and boundary["planSha"] == plan["sha"]
            and boundary["run"] == pilot["run"] and boundary["after"] == previous_last)
    config_verified = False
    if (folder / "pilot.json").exists() or (folder / "seal.json").exists():
        arm_cfg, cfg_sha = obj(folder / "pilot.json")
        arm_seal, _ = obj(folder / "seal.json")
        require(arm_seal["parentSeal"] == seal_sha and arm_seal["pilotSha"] == cfg_sha
                and arm_seal["config"]["plan.json"] == sha(read(base / "plan.json"))
                and sha(read(folder / "plan.json")) == arm_seal["config"]["plan.json"]
                and sha(read(folder / "manifest-setup.json")) == sha(read(base / "manifest-setup.json"))
                and arm_cfg["run"] == pilot["run"])
        verify_budget(db, arm_cfg, previous_last, UPPER)
        config_verified = True
    require(config_verified or not (events or result or browser or accounting or claimed))
    if browser:
        require(set(browser) == {"result", "progress"} and browser["progress"] == events)
        br = browser["result"]
        require(set(br) == {"status", "results"} and br["status"] == finish
                and br["results"] == [dict(step=r["step"], status=r["status"]) for r in rows])
    if result:
        require(set(result) == {"arm", "evidence", "background"} and result["arm"] == arm
                and browser and result["evidence"] == browser["result"] and finish in ("complete", "unproven"))
    if accounting:
        require(set(accounting) == {"counts", "spent", "through", "last"}
                and accounting["last"] >= previous_last and accounting["spent"] <= 10_000_000)
        end = accounting["last"]
        window = billing_snapshot(db, accounting)
        reconciled = accounting["through"] >= end
    else:
        end = db.execute("SELECT coalesce(max(rowid),0) FROM dispatch").fetchone()[0]
        window, reconciled = None, False
    finance, by_slot = ledger_arm(db, plan, pilot, arm, previous_last, end, claimed)
    if accounting:
        # The stored counts are cumulative over both arms.
        cumulative = dict(db.execute("""SELECT route,count(*) FROM dispatch
            WHERE rowid>? AND rowid<=? AND run=? AND state!='unsent' GROUP BY route""",
            (plan["baseline"]["last"], end, pilot["run"])))
        require(accounting["counts"] == {k: cumulative.get(k, 0) for k in TARIFF})
    offsets = Counter()
    voice_verified, mapped_claims = True, set()
    for row in rows:
        profile = VOICES.get(row["step"])
        if not profile:
            continue
        i = "GXFL".index(profile)
        slot = slots[i*6 + offsets[profile]]
        offsets[profile] += 1
        if row["status"] == "not_started":
            row.update(voice=profile, slotEvidence="unproven", dispatches=[])
            continue
        if slot in claimed:
            mapped_claims.add(slot)
        bound = slot in claimed and row["audio"] is not None
        row.update(voice=profile, slotEvidence="ordered_claim" if bound else "unproven",
                   dispatches=by_slot.get(slot, []) if slot in claimed else [])
        if row["status"] == "confirmed" and (not bound or
                (profile != "L" and not any(d["synthesisProven"] for d in row["dispatches"])) or
                (profile == "L" and row["dispatches"])):
            voice_verified = False
    if claimed - mapped_claims:
        voice_verified = False
        finance["anomalies"]["unmatchedVoiceClaims"] = len(claimed - mapped_claims)
    for row in rows:
        row["factCheckReported"] = row["status"] if row["step"] in FACTS else None
        if row["audio"]:
            # Only the first PCM arrival is timed, never acoustic onset.
            row["playedMs"] = round(1000 * row["audio"]["cursorSamples"] / row["audio"]["sampleRate"], 2)
    state = ("failed" if failure or any(r["status"] == "failed" for r in rows) else
             "reported_complete" if finish == "complete" and result and reconciled
             and config_verified and voice_verified and not finance["anomalies"] else "unproven")
    return dict(arm=arm, state=state, steps=rows, reportedFinish=finish, accountingPresent=bool(accounting),
                reconciled=reconciled, window=window[0] if window else None,
                routerAccountMicroUsd=window[1] if window else None, xaiBoundMicroUsd=window[2] if window else None,
                spentMicroUsd=accounting["spent"] if accounting else None, finance=finance,
                claimedByProfile={p: sum(s in claimed for s in slots[i*6:(i+1)*6])
                                  for i, p in enumerate("GXFL")}), end if accounting else previous_last


def report(base, arm_a, arm_d, ledger, source_path, source_sha, seal_sha, tree_sha, tree):
    for p in (base, arm_a, arm_d):
        directory(p)
    plan, pilot, hashes = verify_plan(base, source_path, source_sha, seal_sha, tree_sha, tree)
    require((base / "cost.sqlite").resolve(strict=True) == ledger
            and (arm_a / "cost.sqlite").resolve(strict=True) == ledger
            and (arm_d / "cost.sqlite").resolve(strict=True) == ledger
            and ledger.resolve(strict=True) == ledger)
    st = ledger.stat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077)
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        opening = billing_snapshot(db, plan["baseline"], global_counts=True)
        verify_budget(db, pilot, plan["baseline"]["last"], plan["upper"], plan["nominal"])
        a, end_a = arm_report(base, arm_a, "A", plan, pilot, db, plan["baseline"]["last"], seal_sha)
        d_slot = next(r["slot"] for r in plan["slots"] if r["arm"] == "D")
        d_started = any(p.exists() or p.is_symlink() for p in (
            base / "D.started.json", base / "D.approved.start", base / (d_slot + ".start")))
        if d_started:
            ready, a_result, a_account = (obj(base / p) for p in
                                         ("D.ready.json", "A.result.json", "A.accounting.json"))
            require(ready[0]["planSha"] == plan["sha"] and ready[0]["sealSha"] == seal_sha
                    and ready[0]["resultSha"] == a_result[1] and ready[0]["accountingSha"] == a_account[1]
                    and all(ready[0]["snapshot"][k] == a_account[0][k] for k in ("last", "through", "spent"))
                    and ready[0]["snapshot"]["last"] == end_a and a["state"] == "reported_complete")
            billing_snapshot(db, ready[0]["snapshot"], global_counts=True)
        d, end_d = arm_report(base, arm_d, "D", plan, pilot, db, end_a, seal_sha)
        known = {slot for a in "AD" for slot in plan["voices"][a]["slots"]}
        active = any(r["state"] != "not_started" and not r.get("accountingPresent") for r in (a, d))
        late = None if active else sum(slot in known for slot, in db.execute(
            "SELECT slot FROM dispatch WHERE rowid>?", (end_d,)))
        current = opening
        for arm in (a, d):
            if arm.get("accountingPresent"):
                router, xai = arm["routerAccountMicroUsd"], arm["xaiBoundMicroUsd"]
                require(router >= current[1] and xai >= current[2])
                arm["routerAccountDeltaMicroUsd"] = router - current[1]
                arm["xaiBoundDeltaMicroUsd"] = xai - current[2]
                current = (arm["window"], router, xai)
        db.rollback()
    quarantine = (base / "quarantine.start").exists() or (base / "quarantine.json").exists()
    counts = {r["arm"]: dict(Counter(s["status"] for s in r["steps"])) for r in (a, d)}
    return dict(schema=1, campaign="at03-episode1", hashes=hashes, plannedSteps=23, quarantined=quarantine,
        arms=[a, d], stepCounts=counts, lateVoiceDispatches=late, acceptance="unproven",
        limitations=["Step status reports browser checks; semantic text and signed window proofs are not retained here.",
            "Voice slot binding is inferred from ordered claims and ledger, not independently bound to a browser step.",
            "First PCM is not audible C4 onset. Playback duration is derived from the reported cursor.",
            "Shared nonvoice rows are bounded by the arm ledger interval, not independently bound to the learner.",
            "Account totals are not per-request invoices; a missing accounting file is not zero spend.",
            "Episode source is rehashed; other runtime fingerprints are pinned declarations and are not rebuilt.",
            "No acceptance or permission to replay follows from this report."])


def markdown(result):
    lines = ["# AT-03 episode review", "", f"Quarantine: {result['quarantined']}. Acceptance: unproven.",
             f"Step counts: {result['stepCounts']}.", ""]
    for arm in result["arms"]:
        lines += [f"## {arm['arm']}", "", f"State: {arm['state']}.",
                  "| Step | Phase | Status | Voice | Cursor ms | First PCM ms | Commitments |",
                  "|---|---|---|---|---:|---:|---|"]
        for row in arm["steps"]:
            audio, ev = row.get("audio") or {}, row.get("evidence") or {}
            lines.append("| " + " | ".join(map(str, (row["step"], row["phase"], row["status"],
                row.get("voice", "—"), row.get("playedMs", "—"), audio.get("firstPcmMs", "—"),
                ev.get("observedCommitments", "—")))) + " |")
        if "finance" in arm:
            lines += ["", f"Dispatch counts: {arm['finance']['counts']}.",
                      f"Anomalies: {arm['finance']['anomalies']}.",
                      f"Reconciled: {arm['reconciled']}. Window: {arm['window']}."]
        lines.append("")
    lines += ["## Limits", "", *("- " + s for s in result["limitations"]), ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("campaign", "arm-a", "arm-d", "ledger", "source-approval", "episode-source"):
        parser.add_argument("--" + key, type=Path)
    parser.add_argument("--inspect-stopped", type=Path)
    parser.add_argument("--source-sha")
    parser.add_argument("--seal-sha")
    parser.add_argument("--episode-tree-sha", required=True)
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args()
    report_args = (args.campaign, args.arm_a, args.arm_d, args.ledger, args.source_approval,
                   args.source_sha, args.seal_sha)
    if not args.episode_source:
        parser.error("--episode-source is required")
    if args.inspect_stopped:
        if any(report_args) or args.format != "json":
            parser.error("--inspect-stopped requires JSON and no report arguments")
        try:
            from inspect_stopped import inspect
            result = inspect(args.inspect_stopped, args.episode_source, args.episode_tree_sha)
            print(json.dumps(result, indent=2, allow_nan=False))
            return 0
        except Exception:
            # Database and subprocess exceptions may contain private values.
            print("Invalid or unavailable stopped-clone evidence", file=sys.stderr)
            return 2
    if not all(report_args):
        parser.error("all report inputs are required")
    try:
        result = report(args.campaign, args.arm_a, args.arm_d, args.ledger, args.source_approval,
                        args.source_sha, args.seal_sha, args.episode_tree_sha, args.episode_source)
        print(markdown(result) if args.format == "markdown" else json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError, sqlite3.Error):
        print("Invalid or unavailable evidence", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
