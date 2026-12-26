"""Single-use T013 registration, evidence binding and execution protocol.

No service, file or network access on import. The operator adapter must hold the
shared operator lock and enforce the shared ledger at dispatch, independently of
these conservative preflight bounds. There is deliberately no retry path.
"""
import hashlib
import json
from uuid import UUID, uuid5

import latency_quality as q

ROUTES = ("G", "X", "F", "tutor", "grader", "memory")
ARMS = ("A", "D")
ENGINES = ("reference", "deeptutor")


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def subject_count(a):
    return 0 if a["action"] == "matrix" else (
        2 if a["action"] == "c7" and a["case"] in ("A04_A11", "A06_A07", "A01_T") else 1)


def register(run, baseline, tariffs, source_hashes, retain_samples=False):
    if type(retain_samples) is not bool:
        raise ValueError("Invalid sample consent")
    seed = UUID(run)
    if set(tariffs) != set(ROUTES) or any(type(t) is not int or t < 0 for t in tariffs.values()):
        raise ValueError("Invalid tariffs")
    actions = []
    for index, a in enumerate(q.action_plan()):
        a = dict(a, graderMax=q.grader_cap(a))
        slot = uuid5(seed, "quality/" + str(index))
        subjects = [str(uuid5(slot, "subject/" + str(i))) for i in range(subject_count(a))]
        voices = [str(uuid5(slot, "voice/" + str(i))) for i in range(subject_count(a))]
        # The Memory cap is a registration assumption, enforced cumulatively by
        # the shared dispatch ledger. Real usage is measured independently.
        upper = {r: 0 for r in ROUTES}
        if a.get("profile") in ("G", "X", "F"):
            upper[a["profile"]] = a["voiceMax"]
        upper.update(tutor=a["tutorMax"],
                     grader=0 if a["engine"] == "reference" else a["graderMax"],
                     memory=16 * len(subjects))
        actions.append(dict(index=index, slot=str(slot), subjects=subjects,
                            voices=voices, metadata=a, upper=upper))
    if len(actions) != 244:
        raise ValueError("Changed quality coverage")
    upper = {r: sum(a["upper"][r] for a in actions) for r in ROUTES}
    groups = [[a, e] for a in ARMS for e in ENGINES]
    blocks = []
    current = []
    current_group = None
    cost = 0
    def flush():
        nonlocal current, cost
        if current:
            block = dict(index=len(blocks), group=list(current_group),
                         actions=[a["index"] for a in current],
                         upper={r: sum(a["upper"][r] for a in current) for r in ROUTES},
                         bound=cost)
            block["sha"] = digest(block)
            blocks.append(block)
            current, cost = [], 0
    for a in actions:
        group = (a["metadata"]["version"], a["metadata"]["engine"])
        price = sum(a["upper"][r] * tariffs[r] for r in ROUTES)
        if price > 10_000_000:
            raise ValueError("Single action exceeds total budget")
        # A native DeepTutor action gets its own hard ledger ceiling. If the
        # engine exceeds its allocation, it cannot consume the next action's
        # allowance. Never retry a partially executed action.
        if current and (group != current_group or cost + price > 2_000_000
                        or group[1] == "deeptutor"):
            flush()
        current_group = group
        current.append(a)
        cost += price
    flush()
    plan = dict(run=str(seed), baseline=baseline, tariffs=tariffs, sourceHashes=source_hashes,
                actions=actions, upper=upper, groups=groups, blocks=blocks, total=10_000_000, retainSamples=retain_samples)
    plan["sha"] = digest(plan)
    return plan


def register_tail(run, baseline, tariffs, source_hashes, retain_samples, parent):
    """Register only the unstarted suffix of the pinned quality1 plan."""
    from quality_parent import TAIL_SPEC, TARIFFS, validate_binding, validate_run
    validate_binding(parent)
    validate_run(run)
    if digest(baseline) != parent["baselineSha"]:
        raise ValueError("Changed parent billing baseline")
    if digest(tariffs) != TARIFFS:
        raise ValueError("Changed quality tariffs")
    # Preserve the original logical indices when deriving identities. The new
    # run namespace makes every slot, subject and voice independent.
    full = register(run, baseline, tariffs, source_hashes, retain_samples)
    actions = [dict(a, index=i, originalIndex=a["index"])
               for i, a in enumerate(full["actions"][1:])]
    if [a["originalIndex"] for a in actions] != list(range(1, 244)):
        raise ValueError("Changed quality tail")
    if digest([{k: a[k] for k in ("metadata", "upper")} for a in actions]) != TAIL_SPEC:
        raise ValueError("Changed quality tail specification")
    blocks, current = [], []
    current_group = None
    cost = 0

    def flush():
        nonlocal current, cost
        if current:
            block = dict(index=len(blocks), group=list(current_group),
                         actions=[a["index"] for a in current],
                         upper={r: sum(a["upper"][r] for a in current) for r in ROUTES}, bound=cost)
            block["sha"] = digest(block)
            blocks.append(block)
            current, cost = [], 0

    for a in actions:
        group = (a["metadata"]["version"], a["metadata"]["engine"])
        price = sum(a["upper"][r] * tariffs[r] for r in ROUTES)
        if current and (group != current_group or cost + price > 2_000_000 or group[1] == "deeptutor"):
            flush()
        current_group = group
        current.append(a)
        cost += price
    flush()
    plan = dict(schema=2, parent=parent, run=full["run"], baseline=baseline, tariffs=tariffs,
                sourceHashes=source_hashes, retainSamples=retain_samples, actions=actions,
                upper={r: sum(a["upper"][r] for a in actions) for r in ROUTES},
                groups=full["groups"], blocks=blocks, total=full["total"])
    plan["sha"] = digest(plan)
    return plan


def verify_tail(plan, source_hashes, parent):
    if not isinstance(plan, dict) or plan.get("sourceHashes") != source_hashes:
        raise ValueError("Sources changed")
    expected = register_tail(plan["run"], plan["baseline"], plan["tariffs"], source_hashes,
                             plan["retainSamples"], parent)
    if canonical(expected) != canonical(plan):
        raise ValueError("Registration changed")


def verify(plan, source_hashes, *, parent=None):
    if isinstance(plan, dict) and plan.get("schema") == 2:
        if parent is None:
            raise ValueError("Verified parent required")
        return verify_tail(plan, source_hashes, parent)
    if parent is not None:
        raise ValueError("Unexpected parent")
    if not isinstance(plan, dict) or plan.get("sourceHashes") != source_hashes:
        raise ValueError("Sources changed")
    expected = register(plan["run"], plan["baseline"], plan["tariffs"], source_hashes, plan["retainSamples"])
    if canonical(expected) != canonical(plan):
        raise ValueError("Registration changed")


def admit(plan, snapshot, actions):
    """Require the entire next group to fit before any paid dispatch."""
    if snapshot.get("spent", -1) < 0 or snapshot.get("spent", 10_000_001) >= plan["total"]:
        raise ValueError("Invalid ledger")
    if set(snapshot.get("counts", {})) - set(ROUTES):
        raise ValueError("Unknown billing route")
    if not actions or any(a not in plan["actions"] for a in actions):
        raise ValueError("Unregistered group")
    upper = {r: sum(a["upper"][r] for a in actions) for r in ROUTES}
    bound = sum(upper[r] * plan["tariffs"][r] for r in ROUTES)
    if snapshot["spent"] + bound > plan["total"]:
        raise ValueError("Group exceeds remaining budget")
    return upper, bound


def browser_env(action, trusted, caps):
    a = action["metadata"]
    if a["action"] == "matrix":
        raise ValueError("Matrix is not a browser action")
    if len(action["subjects"]) != subject_count(a) or len(action["voices"]) != subject_count(a):
        raise ValueError("Invalid subjects")
    env = {k: trusted[k] for k in ("HOME", "PATH", "LANG", "TMPDIR", "CHROME_CHANNEL",
          "COURSES_DSN", "COURSES_ORIGIN", "COURSES_TTS_DIRECTORY",
          "COURSES_COMPANION_CONFIG", "COURSE_PILOT_TRACE_SALT", "COURSES_VOICE_SECRET",
          "COURSES_QUALITY_SAMPLES") if k in trusted}
    env.update(LATENCY_ARM=a["version"], LIVE_VERSION="base" if a["version"] == "A" else "candidate",
               COURSES_ENGINE=a["engine"], COURSES_MV_TEST="1", COURSES_TTS_ISOLATED="1",
               COURSES_TTS_PILOT="synthetic", COURSES_QUALITY_APPROVED="1",
               PILOT_VOICE=a.get("profile", "L"), PILOT_QUALITY_MODE=a["mode"],
               PILOT_QUALITY_LESSON=a["lesson"], PILOT_QUALITY_SUBJECTS=json.dumps(action["subjects"]),
               COURSES_QUALITY_MODEL_CAPS=json.dumps({r: action["upper"][r] for r in ("tutor", "grader")}),
               COURSES_QUALITY_VOICE_CAPS=json.dumps({r: action["upper"][r] for r in ("G", "X", "F")}),
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PYTHONDONTWRITEBYTECODE="1")
    if a.get("case"):
        env["PILOT_QUALITY_CASE" if a["action"] == "c7" else "PILOT_QUALITY_ITEM"] = a["case"]
    for i, slot in enumerate(action["voices"], 1):
        env["PILOT_SLOT_" + str(i)] = slot
    return env


def decode(action, raw):
    if not isinstance(raw, dict):
        raise ValueError("Invalid result")
    m = action["metadata"]
    if m["action"] == "matrix":
        if (raw.get("version"), raw.get("engine"), raw.get("exit"), raw.get("passed"),
            raw.get("failed"), raw.get("skipped"), raw.get("expected")) != (
                m["version"], m["engine"], 0, 10, 0, 0, 10):
            raise ValueError("Unproven matrix")
        rows = raw.get("rows")
        if not isinstance(rows, list) or len(rows) != 22 or not all(q.valid_grade(r) for r in rows):
            raise ValueError("Invalid matrix proof")
        expected = {(mode, f"A{i:02}") for mode in q.MODES for i in range(1, 12)}
        if {(r.get("mode"), r.get("check")) for r in rows} != expected:
            raise ValueError("Incomplete matrix proof")
        if any(r.get("version") != m["version"] or r.get("engine") != m["engine"] for r in rows):
            raise ValueError("Matrix identity mismatch")
        return rows
    expected = dict(version=m["version"], engine=m["engine"], mode=m["mode"], lesson=m["lesson"])
    if m.get("profile"):
        expected["profile"] = m["profile"]
    if any(raw.get(k) != v for k, v in expected.items()):
        raise ValueError("Browser identity mismatch")
    rows = raw.get("rows")
    check = {"draft": "draft", "pedagogy": "pedagogy", "c7": "C7:" + m.get("case", ""),
             "long": "long:" + m.get("case", "")}.get(m["action"])
    checks = ([check, "long:" + m["case"][:2] + "-2"] if m["action"] == "long" else [check])
    if not isinstance(rows, list) or [r.get("check") for r in rows] != checks:
        raise ValueError("Incomplete browser evidence")
    for row in rows:
        if any(row.get(k) != v for k, v in expected.items()):
            raise ValueError("Row identity mismatch")
    # Do not convert process failure or an unknown acoustic state into a pass.
    permitted = {"check", "outcome", "layer", "acoustic", "needsListening", "text", "cursor",
                 "meaning", "nextStep", "source", "edited", "single", "samples", "positions",
                 "version", "engine", "mode", "profile", "lesson", "kind"}
    if any(set(row) - permitted or row.get("outcome") not in ("pass", "open", "fail")
           for row in rows):
        raise ValueError("Unexpected evidence")
    return rows


def execute_block(plan, block_sha, ops, *, parent=None):
    """Execute one pre-registered block. No paid operation happens on preflight failure.

    The adapter holds the common operator lock, verifies the sealed source and
    reconciled ledger lineage, and enforces route caps at the dispatch boundary.
    A started block or action may never be retried, including after a crash.
    """
    verify(plan, ops.source_hashes(), parent=parent)
    blocks = [b for b in plan["blocks"] if b["sha"] == block_sha]
    if len(blocks) != 1:
        raise ValueError("Unknown block")
    block = blocks[0]
    group = [plan["actions"][i] for i in block["actions"]]
    with ops.lock():
        ops.verify_seal(plan)
        snapshot = ops.reconciled_snapshot(plan, block)
        upper, bound = admit(plan, snapshot, group)
        if upper != block["upper"] or bound != block["bound"]:
            raise ValueError("Block bounds changed")
        ops.claim_block(block)
        rows = []
        failure = None

        def remember(exc, stage):
            nonlocal failure
            if failure is None:
                failure = exc
            else:
                failure.add_note("Additional failure during " + stage + ": " + type(exc).__name__)

        try:
            arm, engine = block["group"]
            try:
                ops.start(arm, engine, block, snapshot)
                for action in group:
                    ops.claim(action["slot"])
                    raw = ops.run(action)
                    observed = decode(action, raw)
                    ops.record(action["slot"], observed)
                    rows.extend(observed)
            except BaseException as exc:
                remember(exc, "action")
            try:
                if failure is None:
                    ops.drain()
                else:
                    ops.drain(incomplete=True)
            except BaseException as exc:
                remember(exc, "drain")
            stopped = False
            try:
                ops.stop()
                ops.assert_stopped()
                stopped = True
            except BaseException as exc:
                remember(exc, "stop")
            # Reconcile only after the entire owned stack is confirmed stopped,
            # even when an action or its drain failed.
            if stopped:
                try:
                    ops.reconcile()
                except BaseException as exc:
                    remember(exc, "reconcile")
            if failure is not None:
                raise failure
            ops.finish(block, rows, snapshot)
            return rows
        except BaseException as exc:
            try:
                ops.quarantine(block)
            except BaseException as secondary:
                exc.add_note("Additional failure during quarantine: " + type(secondary).__name__)
            raise
