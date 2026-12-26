"""Read-only report for the registered ordered matrix. Never runs a pilot."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "course-pilot"))

from coordinator import digest
from latency_matrix import actions, decode_action, SEMANTIC_STATES
from latency_report import checked_observation, cost_from_ledger, decision, report
from live_metrics import finite
from live_metrics import intervals
from ordered_coordinator import validate_ordered

ALIAS = re.compile(r"[0-9a-f]{32}\Z")
SEMANTIC = {"semantic_ready": "ready", "semantic_empty": "empty",
            "semantic_unavailable": "unavailable", "semantic_disabled": "disabled"}


def require(condition):
    if not condition:
        raise ValueError("invalid or inconsistent matrix evidence")


def read(path):
    require(path.is_file() and not path.is_symlink())
    return json.loads(path.read_text())


def registered_plan(base, registration_sha):
    """Validate the selected registration and, for revision 2, its read-only parent."""
    base = Path(base)
    reg = read(base / "matrix-manifest.json")
    require(digest(reg) == registration_sha and reg.get("schema") in (1, 2))
    plan = read(base / "plan.json")
    by_slot = validate_ordered(plan)
    canonical = read(base / "matrix-slots.json")
    aa = list(actions(plan["run"]))
    require(canonical == aa and reg["planSha"] == plan["sha"]
            and reg["slotsSha"] == digest(aa) == plan["actionSha"]
            and reg["schema"] == plan["schema"])
    if reg["schema"] == 2:
        # Never infer a parent from a different run or accept a mixed registration.
        from matrix_provision import disjoint
        require(base.name == "matrix2" and plan.get("campaign") == "matrix2"
                and reg.get("parent") == plan.get("parent")
                and reg.get("tariffs") == plan["tariffs"])
        parent = plan["parent"]
        old = base.parent / "matrix1"
        require(old.is_dir() and not old.is_symlink())
        old_reg = read(old / "matrix-manifest.json")
        old_plan = read(old / "plan.json")
        require(old_reg.get("schema") == old_plan.get("schema") == 1
                and digest(old_reg) == parent["registrationSha"])
        validate_ordered(old_plan)
        old_rows = read(old / "matrix-slots.json")
        require(old_rows == list(actions(old_plan["run"]))
                and parent == dict(run=old_plan["run"], planSha=old_plan["sha"],
                    slotsSha=digest(old_rows), registrationSha=digest(old_reg))
                and old_reg["planSha"] == old_plan["sha"]
                and old_reg["slotsSha"] == digest(old_rows) == old_plan["actionSha"]
                and old_reg.get("limits") == reg.get("limits")
                and old_reg.get("baseSha") == reg.get("baseSha")
                and old_reg.get("tariffs") == reg.get("tariffs"))
        disjoint(aa, old_rows, plan["run"], old_plan["run"])
    return plan, reg, by_slot, aa


def checked_envelope(envelope, slot, revision):
    keys = {"slot", "stdout", "semanticState", "bindingVerified"}
    if revision == 2:
        keys |= {"hindsight", "load"}
    require(isinstance(envelope, dict) and set(envelope) == keys
            and envelope["slot"] == slot and type(envelope["bindingVerified"]) is bool
            and envelope["semanticState"] in SEMANTIC_STATES)
    if revision == 2:
        h = envelope["hindsight"]
        require(isinstance(h, dict) and set(h) == {"state", "counts", "classes"}
                and h["state"] in ("unknown", "observed")
                and isinstance(h["counts"], dict) and isinstance(h["classes"], dict))
        classes = {}
        for code, n in h["counts"].items():
            require(isinstance(code, str) and re.fullmatch(r"[1-5][0-9]{2}|timeout|connection|error", code)
                    and type(n) is int and n > 0)
            key = code[0] + "xx" if code.isdigit() else code
            classes[key] = classes.get(key, 0) + n
        require(classes == h["classes"] and (h["state"] == "observed") == bool(classes))
        load = envelope["load"]
        if load is not None:
            require(isinstance(load, dict) and set(load) == {"before", "after", "elapsedMs"}
                    and finite(load["elapsedMs"]) and load["elapsedMs"] >= 0)
            for sample in (load["before"], load["after"]):
                require(isinstance(sample, dict) and set(sample) == {"load1", "load5", "load15", "cpuCount"}
                        and all(sample[k] is None or (finite(sample[k]) and sample[k] >= 0)
                                for k in ("load1", "load5", "load15"))
                        and (sample["cpuCount"] is None or
                             (type(sample["cpuCount"]) is int and sample["cpuCount"] > 0)))
    return envelope


def semantic_index(base):
    path = base / "spans.jsonl"
    if not path.exists():
        return {}
    require(path.is_file() and not path.is_symlink())
    states = {}
    with path.open() as f:
        for line in f:
            e = json.loads(line)
            require(isinstance(e, dict))
            if e.get("service") != "courses" or e.get("stage") not in SEMANTIC:
                continue
            alias = e.get("trace")
            require(isinstance(alias, str) and ALIAS.fullmatch(alias))
            states.setdefault(alias, set()).add(SEMANTIC[e["stage"]])
    return {k: next(iter(v)) if len(v) == 1 else "unknown" for k, v in states.items()}


def expected_classification(row):
    kind = row["kind"]
    metrics = intervals(row) if row.get("browserOutcome") in ("ok", "cancelled") else {}
    if kind == "feedback":
        return "feedback_measured" if all(k in metrics for k in ("C1", "C2", "C3")) else "feedback_unproven"
    if kind == "interrupt":
        return "interrupt_measured" if "C5" in metrics else "interrupt_unproven"
    return ("dialogue_measured" if row.get("semanticMatch") is True
            and row.get("fullCursor") is True and row.get("memory") == "ready"
            and row.get("semanticState") in ("ready", "empty") and "C4" in metrics
            else "dialogue_unproven")


def collect(base, registration_sha):
    base = Path(base)
    plan, reg, by_slot, aa = registered_plan(base, registration_sha)
    states = semantic_index(base)
    dest = base / "results"
    if dest.exists():
        require(dest.is_dir() and not dest.is_symlink())
    execution = [s for b in plan["blocks"] for stage in b["stages"] for s in stage["slots"]]
    require(len(execution) == len(set(execution)) == len(aa))
    # Reject orphan files, including extra slot evidence and unregistered blocks.
    allowed = {s + suffix for s in execution for suffix in
               (".start", ".json", ".accounting.json", ".classification.json")}
    if dest.exists():
        require(all(p.name in allowed and p.is_file() and not p.is_symlink() for p in dest.iterdir()))
    block_files = {f"block-{b['index']}.{suffix}" for b in plan["blocks"] for suffix in ("start", "done")}
    require(all(p.name in block_files for p in base.glob("block-*")))
    started_blocks = closed_blocks = 0
    prior_closed = True
    rows = []
    saw_unstarted = False
    for b in plan["blocks"]:
        index = b["index"]
        slots = [s for stage in b["stages"] for s in stage["slots"]]
        start, done = base / f"block-{index}.start", base / f"block-{index}.done"
        has_start, has_done = start.exists(), done.exists()
        require(not has_done or has_start)
        if has_start:
            require(prior_closed)
            require(read(start) == dict(sha=plan["sha"], slots=slots, upper=b["upper"]))
            started_blocks += 1
        if has_done:
            require(read(done) == dict(sha=plan["sha"], status="reconciled"))
            closed_blocks += 1
        prior_closed = has_done
        for slot in slots:
            action = by_slot[slot]
            meta = action["metadata"]
            sp = dest / (slot + ".start")
            rp = dest / (slot + ".json")
            cp = dest / (slot + ".classification.json")
            ap = dest / (slot + ".accounting.json")
            started = sp.exists()
            require(not started or has_start)
            require(not (rp.exists() or cp.exists() or ap.exists()) or started)
            require(not has_done or (started and rp.exists() and cp.exists()))
            if started:
                require(not saw_unstarted and sp.read_text() == "started\n" and not sp.is_symlink())
            # A stopped or failed slot must not be followed by another start.
            if not started:
                saw_unstarted = True
                continue
            if not rp.exists():
                require(not cp.exists())
                rows.append(dict(meta, outcome="unknown", marks={}, gaps=[],
                                 semanticState="unknown", observedStatus="started_without_result"))
                saw_unstarted = True
                continue
            envelope = checked_envelope(read(rp), slot, plan["schema"])
            stdout = envelope["stdout"]
            raw = json.loads(stdout) if isinstance(stdout, str) else None
            require(stdout is None or isinstance(raw, dict))
            bound = isinstance(raw, dict) and raw.get("binding") == {"profile": meta["profile"], "slot": slot}
            require(stdout is None or envelope["bindingVerified"] == bound)
            trace = (raw or {}).get("trace") or {}
            require(isinstance(trace, dict))
            for key in ("message", "call", "turn", "delivery"):
                if key in trace:
                    require(isinstance(trace[key], str) and ALIAS.fullmatch(trace[key]))
            semantic = states.get(trace.get("message"), "unknown")
            if raw is not None:
                require(envelope["semanticState"] == semantic)
            decoded = decode_action(action, stdout, semantic)
            if cp.exists():
                classification = read(cp)
                require(set(classification) == {"safety", "evidence", "browserOutcome"}
                        and classification["safety"] == "clear"
                        and classification["browserOutcome"] == decoded.get("browserOutcome")
                        and decoded.get("browserOutcome") in ("ok", "cancelled", "timeout", "lost", "text")
                        and not decoded.get("decodeReason")
                        and classification["evidence"] == expected_classification(decoded))
                if decoded.get("browserOutcome") in ("ok", "cancelled"):
                    require(bound)
                status = "classified"
            else:
                status = "result_without_classification"
                decoded["outcome"] = "unknown"
                saw_unstarted = True
            rows.append(dict(decoded, observedStatus=status))
    return plan, reg, rows, dict(started=started_blocks, reconciled=closed_blocks,
                                 planned=len(plan["blocks"]))


def closed_cost(base, reg, rows, blocks):
    """Only a fully closed prefix may expose shared-ledger boundary deltas."""
    path = Path(base) / "cost.sqlite"
    if blocks["started"] != blocks["reconciled"] or not blocks["reconciled"] or not path.exists():
        return None
    path = path.resolve(strict=True)
    wal = Path(str(path) + "-wal")
    # Do not open a live WAL database or create SQLite sidecar files.
    if wal.exists() and wal.stat().st_size:
        return None
    before = path.stat()
    initial = reg["initial"]
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        latest = db.execute("SELECT through_id FROM billing_window WHERE run=? ORDER BY seq DESC LIMIT 1",
                            (initial["run"],)).fetchone()
        last = db.execute("SELECT max(rowid) FROM dispatch").fetchone()[0]
        pending = db.execute("SELECT count(*) FROM dispatch WHERE state IN ('reserved','dispatched')").fetchone()[0]
    if not latest or pending or last is None or latest[0] < last or latest[0] <= initial["through"]:
        return None
    try:
        cost = cost_from_ledger(path, initial["run"], rows, initial["through"], latest[0])
    except (ValueError, sqlite3.Error):
        return None
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or (wal.exists() and wal.stat().st_size):
        return None
    if not cost["reconciliation"]:
        return None
    # Never emit arbitrary database route labels.
    if not set(cost["otherRoutes"]) <= {"tutor", "grader", "memory"}:
        return None
    return dict(scope="shared_closed_billing_window_not_exclusive",
                reconciliation=cost["reconciliation"], coverage=cost["coverage"],
                byProfile=cost["byProfile"], otherRoutes=cost["otherRoutes"],
                note="Router receipts are confirmed; xAI is bounded; unresolved reserves are not charges.")


def lesson_order(actions_by_slot, ordered, observed, *, revision=1):
    """Describe the registered execution order without reordering any stimulus."""
    groups = {}
    for slot in ordered:
        m = actions_by_slot[slot]["metadata"]
        if m["kind"] not in ("role", "personal"):
            continue
        parts = (m["version"], m["kind"], m["profile"])
        key = "/".join(parts if revision == 2 else (*parts, m["start"]))
        groups.setdefault(key, []).append((m["lesson"], slot in observed))
    def stats(lessons):
        counts = {k: lessons.count(k) for k in ("cafe", "hotel")}
        streak = longest = switches = 0
        previous = None
        for lesson in lessons:
            switches += previous is not None and previous != lesson
            streak = streak + 1 if previous == lesson else 1
            longest = max(longest, streak)
            previous = lesson
        return dict(n=len(lessons), lessons=counts, switches=switches,
                    maxStreak=longest, strictAlternation=(switches == len(lessons)-1)
                    if len(lessons) > 1 else None)
    return {k: dict(registered=stats([l for l,_ in v]),
                    started=stats([l for l,started in v if started]))
            for k,v in groups.items()}


def unknown_pauses(rows):
    """Report gaps even when acoustic evidence cannot enter the timing sample."""
    groups = {}
    for r in rows:
        if r.get("acoustic") != "unknown" or r["kind"] not in ("role", "personal"):
            continue
        key = "/".join((r["version"], r["kind"], r["profile"]))
        g = groups.setdefault(key, dict(rows=0, withGaps=0, maxGapMs=None,
                                         gapsAbove250=0))
        g["rows"] += 1
        gaps = [x for x in r.get("gaps", []) if finite(x)]
        g["withGaps"] += bool(gaps)
        if gaps:
            g["maxGapMs"] = max(max(gaps), g["maxGapMs"] or 0)
            g["gapsAbove250"] += sum(x > 250 for x in gaps)
    return groups


def public_report(base, registration_sha):
    plan, reg, observations, blocks = collect(base, registration_sha)
    result = report(plan["run"], [checked_observation(r) for r in observations])
    aa = list(actions(plan["run"]))
    by_slot = {r["slot"]: r for r in observations}
    ordered = [s for b in plan["blocks"] for stage in b["stages"] for s in stage["slots"]]
    ranks = {s: i + 1 for i, s in enumerate(ordered)}
    pairs = {}
    raw = []
    for number, action in enumerate(aa, 1):
        m = action["metadata"]
        pair_number = pairs.setdefault(m["pair"], len(pairs) + 1)
        r = by_slot.get(m["slot"], {})
        # All labels come from the validated registration, never browser strings.
        raw.append(dict(number=number, executionNumber=ranks[m["slot"]], pairNumber=pair_number,
                        arm=m["version"], profile=m["profile"], kind=m["kind"], mode=m["mode"],
                        series=m.get("series"), phase=m.get("phase"), action=m.get("action"),
                        start=m.get("start"), lesson=m["lesson"], outcome=r.get("outcome", "not_started"),
                        status=r.get("observedStatus", "not_started"),
                        browserOutcome=r.get("browserOutcome"), memory=r.get("memory"),
                        semantic=r.get("semanticState", "unknown"), marks=r.get("marks", {}),
                        gaps=r.get("gaps"), fullCursor=r.get("fullCursor"),
                        semanticMatch=r.get("semanticMatch"), acoustic=r.get("acoustic"),
                        sameSocket=r.get("sameSocket")))
    groups = result["groups"]
    actions_by_slot = {a["slot"]: a for a in aa}
    ordering = lesson_order(actions_by_slot, ordered, by_slot, revision=plan["schema"])
    if any(v["registered"]["strictAlternation"] is False for v in ordering.values()):
        result["checks"]["AT-01"] = decision(result["checks"]["AT-01"], "incomplete")
    cost = closed_cost(base, reg, observations, blocks) if plan["schema"] == 1 else None
    if plan["schema"] == 2 and blocks["reconciled"]:
        from progress_snapshot import revision_billing
        windows = revision_billing(base, reg, plan, blocks["reconciled"])
        cost = dict(scope="shared_closed_billing_window_not_exclusive", blocks=windows,
                    note="Shared account boundaries; reserves are not charges.")
    output = dict(planned=result["planned"], received=result["received"], blocks=blocks,
                feedback={k:v for k,v in groups.items() if k.startswith("feedback/")},
                dialogue={k:v for k,v in groups.items() if k.startswith(("role/", "personal/"))},
                interrupt={k:v for k,v in groups.items() if k.startswith("interrupt/")},
                C6=result["C6"], checks=result["checks"], raw=raw,
                C4LessonOrder=ordering,
                acousticUnknownPauses=unknown_pauses(observations),
                crossVoicePairedMs=result["crossVoicePairedMs"],
                cost=cost,
                limitations=["C3 is descriptive.", "No listener or independent acceptance evidence is inferred.",
                             "Missing starts and results remain in the planned denominator.",
                             "Cost is a shared closed window, not a per-turn charge."])
    if plan["schema"] == 2:
        output["campaign"] = "matrix2"
    return output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--matrix", type=Path, required=True)
    p.add_argument("--registration-sha", required=True)
    args = p.parse_args()
    try:
        require(re.fullmatch(r"[0-9a-f]{64}", args.registration_sha))
        result = public_report(args.matrix, args.registration_sha)
        print(json.dumps(result, allow_nan=False, sort_keys=True))
    except (ValueError, TypeError, KeyError, OSError, sqlite3.Error):
        print("Invalid or inconsistent matrix evidence", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
