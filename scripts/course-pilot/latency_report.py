"""Offline, fail-closed report for registered latency pairs.

python latency_report.py RUN results.jsonl [--ledger cost.sqlite] [--evidence evidence.json]
Rows contain the exact schedule metadata plus observation fields. No network is used.
Optional evidence maps AT-02/05/06 to {passed: bool, artifactSha256: hex}.
Evidence is an operator assertion, not an independently verified artifact.
"""
import argparse
import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID

from latency_pairs import matched, schedule, summarize
from live_metrics import continuity, finite, intervals, quantiles


def decision(*states):
    return "fail" if "fail" in states else "incomplete" if "incomplete" in states else "pass"


def check(condition):
    return "pass" if condition else "fail"


def evidence_status(evidence, key):
    e = evidence.get(key, {})
    if not isinstance(e, dict) or not re.fullmatch(r"[0-9a-f]{64}", str(e.get("artifactSha256", ""))):
        return "incomplete"
    return check(e["passed"]) if type(e.get("passed")) is bool else "incomplete"


def delta(a, d):
    if not a or not d:
        return None
    ms = {q: d[q] - a[q] for q in ("p50", "p95")}
    return {"ms": ms, "pct": {q: 100*v/a[q] if a[q] else None for q,v in ms.items()}}


def group_gate(group, key, p50, p95, minimum):
    a, d = group["A"]["ms"].get(key), group["D"]["ms"].get(key)
    if not a or not d or min(a["n"], d["n"]) < minimum:
        return "incomplete"
    paired = group["paired"].get(key)
    if not paired or paired["n"] < minimum:
        return "incomplete"
    if any(group[v]["outcomes"].get("ok", 0) != group[v]["ms"].get(key, {}).get("n", 0) for v in "AD"):
        return "incomplete"
    if any(group[v]["outcomes"].get(k, 0) for v in "AD" for k in ("unknown", "not_started")):
        return "incomplete"
    return check((p50 is None or d["p50"] <= p50) and d["p95"] <= p95)


def valid_feedback(row):
    if row["outcome"] != "ok" or row.get("fullCursor") is not True:
        return False
    m = row.get("marks", {})
    keys = (["speechEnd", "review", "submit", "receipt", "verdict", "content"]
            if row["mode"] == "review" else ["speechEnd", "receipt", "verdict", "content"])
    keys += ["end"]
    return (finite(m.get("screen")) and finite(m.get("verdict")) and m["verdict"] <= m["screen"]
            and all(finite(m.get(k)) for k in keys)
            and all(m[a] <= m[b] for a,b in zip(keys, keys[1:]))
            and m["content"] < m["end"])


def valid_chat_start(row):
    m = row.get("marks", {})
    keys = ("openChat", "inputReady", "submit")
    if not (all(finite(m.get(k)) for k in keys) and m["openChat"] <= m["inputReady"] <= m["submit"]):
        return False
    if row.get("start") == "first":
        return True
    return (row.get("start") == "continuation" and row.get("sameSocket") is True
            and finite(m.get("previousReady")) and finite(m.get("previousEnd"))
            and m["previousReady"] <= m["previousEnd"] <= m["submit"]
            and m["inputReady"] <= m["previousEnd"])


def path_metrics(rows):
    """Keep useful full-path intervals and per-slot clock marks for audit."""
    pairs = {"openToInput": ("openChat", "inputReady"), "openToSubmit": ("openChat", "submit"),
             "inputToSubmit": ("inputReady", "submit"), "previousToSubmit": ("previousEnd", "submit"),
             "openToContent": ("openChat", "content"), "speechToContent": ("speechEnd", "content"),
             "submitToSound": ("submit", "sound"), "submitToContent": ("submit", "content"),
             "verdictToScreen": ("verdict", "screen"), "reviewToSubmit": ("review", "submit"),
             "soundToEnd": ("sound", "end")}
    samples, timelines = defaultdict(lambda: defaultdict(dict)), []
    safe = set(k for pair in pairs.values() for k in pair) | {
        "previousReady", "receipt", "review", "reply", "speak", "channelReady",
        "browserPCM", "firstPCM", "socketOpen", "socketStart", "audioEnd", "final",
        "interruptStart", "detected", "stopCall", "stopped", "listen"}
    for r in rows:
        m = r.get("marks", {})
        timelines.append(dict(slot=r["slot"], version=r["version"], outcome=r["outcome"],
                              sameSocket=r.get("sameSocket"),
                              marks={k:v for k,v in m.items() if k in safe and finite(v)}))
        if r["outcome"] != "ok" or r.get("phase"):
            continue
        group = (r["kind"], r["profile"], r["mode"], str(r.get("series", "all")), r.get("start", "all"))
        for key, (a,b) in pairs.items():
            if finite(m.get(a)) and finite(m.get(b)) and m[a] <= m[b]:
                samples[group][key].setdefault(r["version"], {})[r["pair"]] = m[b] - m[a]
    output = {}
    for group, metrics in samples.items():
        values = {}
        for key, arms in metrics.items():
            a, d = arms.get("A", {}), arms.get("D", {})
            common = a.keys() & d.keys()
            values[key] = dict(A=quantiles(a.values()), D=quantiles(d.values()),
                               paired=quantiles([d[p]-a[p] for p in common]),
                               quantileDelta=delta(quantiles(a.values()), quantiles(d.values())))
        output["/".join(group)] = values
    return dict(groups=output, timelines=timelines)


def checked_observation(row):
    """Invalid evidence remains in the outcome denominator but contributes no timing."""
    r = dict(row)
    m = dict(r.get("marks", {}))
    if r["kind"] in ("role", "personal") and (r.get("acoustic") != "verified" or not valid_chat_start(r)):
        m.pop("content", None)
        r["fullCursor"] = None
    if r["kind"] == "feedback" and r["outcome"] == "ok" and not valid_feedback(r):
        for k in ("speechEnd", "review", "receipt", "verdict", "content"):
            m.pop(k, None)
    if r.get("phase") and r["outcome"] == "ok":
        keys = ["sound", "interruptStart", "stopCall", "stopped"]
        valid = (all(finite(m.get(k)) for k in keys + ["detected"])
                 and all(m[a] <= m[b] for a,b in zip(keys, keys[1:]))
                 and m["interruptStart"] <= m["detected"])
        if r.get("action") == "button":
            valid = valid and finite(m.get("listen")) and m["detected"] <= m["stopCall"] <= m["listen"]
        if not valid:
            m.pop("stopped", None)
    r["marks"] = m
    return r


def cross_voice(rows):
    """Pair identical stimuli across voices within one version; never pair by voice-specific UUID."""
    groups = defaultdict(dict)
    keys = ("version", "kind", "mode", "series", "run", "phase", "action", "start", "lesson", "case", "scenario")
    for r in rows:
        if r.get("phase"):
            continue
        k = tuple(r.get(x) for x in keys)
        if r["profile"] in groups[k]:
            raise ValueError("ambiguous cross-voice stimulus")
        groups[k][r["profile"]] = r
    samples = defaultdict(list)
    for k, voices in groups.items():
        a = voices.get("L")
        for voice in "GFX":
            d = voices.get(voice)
            if not a or not d or a["outcome"] != "ok" or d["outcome"] != "ok":
                continue
            ai, di = intervals(a), intervals(d)
            if k[1] in ("role", "personal"):
                if not all(r.get("acoustic") == "verified" and r.get("semanticMatch") is True and r.get("fullCursor") is True
                           and r.get("memory") == "ready" and r.get("semanticState") in ("ready", "empty")
                           for r in (a,d)):
                    continue
            elif not all(valid_feedback(r) for r in (a,d)):
                continue
            for metric in ai.keys() & di.keys():
                samples[(k[0], k[1], k[2], voice, metric)].append(di[metric]-ai[metric])
    return {"/".join(str(x) for x in k): quantiles(v) for k,v in sorted(samples.items(), key=lambda x: str(x[0]))}


def cost_from_ledger(path, ledger_run, rows, after, through):
    """Read-only. Router receipts are attributable; xAI is a bound, reserves are not charges."""
    UUID(ledger_run)
    if type(after) is not int or type(through) is not int or not 0 <= after < through:
        raise ValueError("explicit nonempty ledger rowid window required")
    slots = {r["slot"]: r for r in rows}
    covered = set()
    heard = Counter()
    for r in rows:
        m = r.get("marks", {})
        if r.get("fullCursor") is True and r["outcome"] == "ok" and finite(m.get("sound")) and finite(m.get("end")) and m["end"] > m["sound"]:
            heard[r["profile"]] += (m["end"] - m["sound"]) / 1000
    uri = Path(path).resolve(strict=True).as_uri() + "?mode=ro"
    by = {p: dict(dispatches=0, confirmedNano=0, boundNano=0, reserveNano=0,
                  unresolved=0, heardSeconds=heard[p], lessonSeconds=None) for p in "LGXF"}
    other = Counter()
    other_cost = {}
    reconciliation = None
    allocations = defaultdict(lambda: dict(dispatches=0, confirmedNano=0, boundNano=0, reserveNano=0))
    with sqlite3.connect(uri, uri=True) as db:
        window = db.execute("SELECT rowid,run FROM dispatch WHERE rowid>? AND rowid<=? ORDER BY rowid",
                            (after, through)).fetchall()
        if len(window) != through-after or any(run != ledger_run for _,run in window):
            raise ValueError("wrong ledger run or incomplete rowid window")
        # Billing snapshots are cumulative for the shared pilot run. Only
        # exact boundary snapshots can establish an aggregate window amount.
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "billing_window" in tables:
            snapshots = db.execute("""SELECT through_id,opening,closing,router_micro,xai_bound,key_tag
                FROM billing_window WHERE run=? AND through_id IN (?,?) ORDER BY seq""",
                (ledger_run, after, through)).fetchall()
            before = [x for x in snapshots if x[0] == after]
            end = [x for x in snapshots if x[0] == through]
            if before and end:
                a, d = before[-1], end[-1]
                if (a[1] == d[1] and a[5] == d[5] and d[2] >= a[2]
                    and d[3] >= a[3] and d[4] >= a[4]):
                    reconciliation = dict(routerAccountDeltaMicroUsd=d[3]-a[3],
                                          xaiBoundDeltaMicroUsd=d[4]-a[4],
                                          status="boundary_snapshots")
        q = """SELECT d.slot,d.route,d.state,d.reserve,d.actual,d.bytes,d.status,r.nano,
                      d.tariff,s.characters,m.nano
               FROM dispatch d LEFT JOIN router_receipt r USING(run,slot,ordinal)
               LEFT JOIN synthesis s USING(run,slot,ordinal)
               LEFT JOIN memory_receipt m USING(run,slot,ordinal)
               WHERE d.run=? AND d.rowid>? AND d.rowid<=? AND d.state!='unsent'"""
        for slot, route, state, reserve, actual, size, status, nano, tariff, chars, memory_nano in db.execute(q, (ledger_run, after, through)):
            row = slots.get(slot)
            if route not in ("G", "F", "X"):
                bucket = other_cost.setdefault(route, dict(dispatches=0, confirmedNano=0, reserveNano=0, unresolved=0))
                bucket["dispatches"] += 1
                if not row:
                    other[route] += 1  # Model requests use independent UUIDs, so attribution is unknown.
                receipt = memory_nano if memory_nano is not None else nano
                if receipt is not None:
                    bucket["confirmedNano"] += receipt
                else:
                    bucket["unresolved"] += 1
                    bucket["reserveNano"] += 1000 * (actual if actual is not None else reserve or 0)
                continue
            if not row:
                other[route] += 1
                continue
            profile = row["profile"]
            if route != profile:
                raise ValueError("ledger route does not match registered voice")
            covered.add(slot)
            v = by[profile]
            v["dispatches"] += 1
            alloc = allocations[(row["version"], profile, row["outcome"])]
            alloc["dispatches"] += 1
            if nano is not None and route in "GF":
                v["confirmedNano"] += nano
                alloc["confirmedNano"] += nano
            elif (route == "X" and tariff == "dec24-xai-15" and status == 200
                  and size is not None and chars is not None and 0 < chars <= size):
                bound = 1000 * min(reserve, 15 * size)
                v["boundNano"] += bound
                alloc["boundNano"] += bound
            else:
                reserve_nano = 1000 * (actual if actual is not None else reserve or 0)
                v["reserveNano"] += reserve_nano
                alloc["reserveNano"] += reserve_nano
                v["unresolved"] += 1
    for v in by.values():
        v["confirmedUsd"] = v["confirmedNano"] / 1e9
        v["boundUsd"] = v["boundNano"] / 1e9
        v["unresolvedReserveUsd"] = v["reserveNano"] / 1e9
        v["usdPerHeardSecond"] = (v["confirmedUsd"] / v["heardSeconds"]
             if v["heardSeconds"] and v["dispatches"] and not v["unresolved"] and not v["boundNano"] else None)
        v["usdPerLesson"] = None
    expected = {r["slot"] for r in rows if r["profile"] in "GFX"
                and finite(r.get("marks", {}).get("sound"))}
    missing = len(expected - covered)
    scope = {}
    for arm in "AD":
        for profile in "LGXF":
            selected = [r for r in rows if r["version"] == arm and r["profile"] == profile]
            correct = sum(r["outcome"] == "ok" and r.get("fullCursor") is True
                          and (r["kind"] == "feedback" or r.get("semanticMatch") is True)
                          and not r.get("phase") for r in selected)
            scope[arm + "/" + profile] = dict(planned=len(selected), fullCorrect=correct,
                cancelled=sum(r["outcome"] == "cancelled" for r in selected))
    tts_unit_cost = {}
    for name, counts in scope.items():
        arm, profile = name.split("/")
        sums = {k: sum(v[k] for (a,p,_),v in allocations.items() if (a,p) == (arm,profile))
                for k in ("dispatches","confirmedNano","boundNano","reserveNano")}
        cancelled = allocations.get((arm,profile,"cancelled"), {})
        def per(value, denominator):
            return value / 1e9 / denominator if denominator else None
        have_dispatches = profile == "L" or sums["dispatches"] > 0
        tts_unit_cost[name] = dict(
            confirmedUsdPerPlanned=per(sums["confirmedNano"], counts["planned"]) if have_dispatches else None,
            confirmedUsdPerFullCorrect=per(sums["confirmedNano"], counts["fullCorrect"]) if have_dispatches else None,
            confirmedUsdPerCancelled=per(cancelled.get("confirmedNano", 0), counts["cancelled"]) if have_dispatches else None,
            boundUsd=sums["boundNano"]/1e9, unresolvedReserveUsd=sums["reserveNano"]/1e9,
            dispatches=sums["dispatches"],
            note="Confirmed amounts only. Unit costs are partial if bounds or reserves exist.")
    return dict(byProfile=by, otherRoutes=other_cost, outsidePlanDispatches=dict(other),
                reconciliation=reconciliation,
                ttsUnitCost=tts_unit_cost,
                coverage=dict(expectedAudibleExternal=len(expected), missingDispatchSlots=missing,
                              status="incomplete" if missing or other or any(v["unresolved"] for v in by.values())
                              or any(v["unresolved"] for v in other_cost.values()) else "bounded"),
                denominators=scope, ledgerWindow=dict(after=after, through=through),
                note="Voice unit costs exclude model/memory. Random model slots cannot be attributed to a turn. xAI is an upper bound, not a charge. Reconcile the operator-exclusive window with billing receipts. Whole-lesson duration is not inferred from turns.")


def cold_report(run, observations):
    """Cold block is independent of the warm schedule and never changes its denominators."""
    from latency_block import plan as cold_plan
    plan = cold_plan(run)
    planned = {r["slot"]: r for r in plan}
    seen = {}
    for envelope in observations:
        slot = envelope["slot"]
        if slot not in planned or slot in seen:
            raise ValueError("duplicate or unplanned cold slot")
        meta, obs = planned[slot], envelope.get("observation", {})
        if obs:
            expected = {"profile": meta["profile"], "slot": slot}
            bound = (obs.get("binding") == expected
                     and obs.get("version") == {"A": "base", "D": "candidate"}[meta["arm"]]
                     and obs.get("kind") == "personal" and obs.get("run") == 1)
            marks = obs.get("marks", {})
            refusal = (obs.get("binding") is None and type(obs.get("httpFailure")) is int
                       and 400 <= obs["httpFailure"] <= 599 and obs.get("outcome") in ("error", "denied")
                       and not any(finite(marks.get(k)) for k in ("sound", "reply", "content")))
            if not bound and not refusal:
                obs = dict(outcome="invalid_binding")
            elif refusal:
                obs = dict(outcome="before_audio", httpFailure=obs["httpFailure"])
        seen[slot] = obs
    result = {}
    for voice in "LGXF":
        group = {}
        for arm in "AD":
            meta = next(r for r in plan if r["profile"] == voice and r["arm"] == arm)
            obs = seen.get(meta["slot"], {})
            valid = (obs.get("outcome") == "ok" and obs.get("fullCursor") is True
                     and obs.get("acoustic") == "verified"
                     and obs.get("semanticMatch") is True and obs.get("semanticState") in ("ready", "empty")
                     and obs.get("memory") == "ready")
            marks = obs.get("marks", {})
            keys = ("submit", "reply", "sound", "content", "end")
            valid = (valid and all(finite(marks.get(k)) for k in keys)
                     and all(marks[a] <= marks[b] for a,b in zip(keys, keys[1:]))
                     and marks["content"] < marks["end"])
            timing = intervals(dict(obs, mode="review", kind="personal")) if valid else {}
            outcome = obs.get("outcome", "unknown" if meta["slot"] in seen else "not_started")
            if outcome == "ok" and not valid:
                outcome = "unknown"
            group[arm] = dict(outcome=outcome,
                              correct=valid, ms=timing.get("C4"))
        a, d = group["A"]["ms"], group["D"]["ms"]
        group["pairedDeltaMs"] = d-a if a is not None and d is not None else None
        result[voice] = group
    return result


def report(run, results, evidence=None, ledger=None, ledger_run=None, after=None, through=None):
    results = list(results)
    plan = list(schedule(run))
    checked = [checked_observation(r) for r in results]
    rows = matched(plan, checked)
    groups = summarize(plan, checked)
    evidence = evidence or {}
    checks = {}
    for name, g in groups.items():
        if "ms" in g["D"]:
            g["quantileDeltaRelative"] = {k: delta(g["A"]["ms"].get(k), d) for k,d in g["D"]["ms"].items()}
        if name.startswith(("role/", "personal/")):
            g["quantileDeltaRelative"] = delta(g["A"]["time"], g["D"]["time"])
            if name.count("/") == 1:
                voice = name.split("/")[1]
                state = "incomplete" if not g["sufficient"] else "pass"
                if state == "pass":
                    state = check(g["completenessDelta"] >= 0 and
                      (voice == "L" or bool(g["D"]["time"] and g["D"]["time"]["p50"] <= 2500 and g["D"]["time"]["p95"] <= 4000)))
                checks["C4/" + name] = state
        elif name.startswith("feedback/"):
            for metric, limits in {"C1": (1500,3000), "C2": (1500,3000)}.items():
                state = group_gate(g, metric, *limits, 30)
                if state == "pass" and g["D"]["ms"][metric]["n"] < g["A"]["ms"][metric]["n"]:
                    state = "fail"
                checks[metric + "/" + name] = state
        elif name.startswith("interrupt/"):
            action = name.split("/")[3]
            for metric, limit in (("C5", 300), ("endToStop", 200 if action == "speech" else 50)):
                # endToStop is diagnostic; C5 is the normative stop-after-detection measure.
                if metric == "C5":
                    minimum = (30 if action == "speech" else 6) if name.endswith("/total") else (10 if action == "speech" else 2)
                    checks["C5/" + name] = group_gate(g, metric, None, limit, minimum)
    c6 = {}
    for arm in "AD":
        for kind, mode in (("feedback","auto"), ("feedback","review"), ("role",None), ("personal",None)):
            for voice in "LGXF":
                selected = [r for r in rows if r["version"] == arm and r["kind"] == kind
                            and r["profile"] == voice and (mode is None or r["mode"] == mode)]
                observed = []
                for r in selected:
                    if r.get("fullCursor") is not True:
                        observed.append(dict(r, marks={k:v for k,v in r.get("marks", {}).items() if k != "end"}))
                    else:
                        observed.append(r)
                value = continuity(observed)
                gaps = [gap for r in selected if r["outcome"] == "ok" and isinstance(r.get("gaps"), list)
                        for gap in r["gaps"] if finite(gap) and gap > 250]
                value["maxGapMs"] = max(gaps) if gaps else None
                c6["/".join(str(x) for x in (arm,kind,mode or "all",voice))] = value
    checks["AT-01"] = decision(*(v for k,v in checks.items() if k.startswith("C4/")))
    chat_path = ["incomplete" if not g["sufficient"] else "pass"
                 for name,g in groups.items() if name.startswith(("role/","personal/"))
                 and name.count("/") == 2]
    checks["AT-02"] = decision(*(v for k,v in checks.items() if k.startswith(("C1/","C2/"))),
                              *chat_path, evidence_status(evidence, "AT-02"))
    checks["AT-05"] = decision(*(v for k,v in checks.items() if k.startswith("C5/")),
        *(("pass" if v["passes"] else "incomplete" if v["unknown"] or v["started"] < 30 else "fail")
          for v in c6.values()), evidence_status(evidence, "AT-05"))
    cost = cost_from_ledger(ledger, ledger_run, rows, after, through) if ledger else None
    exclusive = evidence.get("AT-06", {}).get("exclusiveWindow", {})
    window_verified = (isinstance(exclusive, dict) and exclusive.get("passed") is True
        and re.fullmatch(r"[0-9a-f]{64}", str(exclusive.get("artifactSha256", "")))
        and exclusive.get("ledgerRun") == ledger_run and exclusive.get("after") == after
        and exclusive.get("through") == through)
    cost_state = "pass" if (cost and cost["reconciliation"] and window_verified
        and not any(r["outcome"] in ("not_started", "unknown") for r in rows)
        and not cost["coverage"]["missingDispatchSlots"]
        and not any(cost["outsidePlanDispatches"].get(p) for p in "GFX")) else "incomplete"
    checks["AT-06"] = decision(evidence_status(evidence, "AT-06"), cost_state)
    return dict(run=run, planned=len(plan), received=sum(r["outcome"] != "not_started" for r in rows),
                groups=groups, checks=checks, C6=c6, pathEvidence=path_metrics(rows),
                crossVoicePairedMs=cross_voice(rows),
                cost=cost,
                limitations=["C3 is descriptive; historical COURSE-027 requires its original control.",
                             "Evidence and listener approval cannot be inferred from timing marks."])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run")
    p.add_argument("results", type=Path)
    p.add_argument("--ledger", type=Path)
    p.add_argument("--ledger-run")
    p.add_argument("--ledger-after", type=int)
    p.add_argument("--ledger-through", type=int)
    p.add_argument("--evidence", type=Path)
    p.add_argument("--cold-run")
    p.add_argument("--cold-directory", type=Path)
    a = p.parse_args()
    data = [json.loads(line) for line in a.results.read_text().splitlines() if line.strip()]
    ev = json.loads(a.evidence.read_text()) if a.evidence else {}
    if a.ledger and (not a.ledger_run or a.ledger_after is None or a.ledger_through is None):
        p.error("--ledger requires explicit --ledger-run, --ledger-after and --ledger-through")
    result = report(a.run, data, ev, a.ledger, a.ledger_run, a.ledger_after, a.ledger_through)
    if bool(a.cold_run) != bool(a.cold_directory):
        p.error("--cold-run and --cold-directory must be supplied together")
    if a.cold_run:
        from latency_block import plan as cold_plan
        envelopes = [json.loads(path.read_text()) for row in cold_plan(a.cold_run)
                     if (path := a.cold_directory / (row["slot"] + ".json")).exists()]
        result["coldDiagnostic"] = cold_report(a.cold_run, envelopes)
    print(json.dumps(result, indent=2, allow_nan=False))
