"""Recompute a closed ordered prefix. No service calls or pilot writes."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
from ordered_report import (ALIAS, SEMANTIC, checked_envelope, checked_observation, decode_action, digest,
                            expected_classification, finite, read, require, registered_plan)

from latency_report import valid_feedback
from live_metrics import intervals, quantiles

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "KnowledgeBase/SDD/changes/persea-courses-low-latency-dialogue/inputs"
REG = "f712dda00f83e5f65d1b9c18af39d988f89ab67102076213b1e1f2a12121d6cb"


def delta(m, a, b):
    return round(m[b] - m[a], 3) if finite(m.get(a)) and finite(m.get(b)) and m[b] >= m[a] else None


def spans_for(path, traces, voices):
    out, voice, states = defaultdict(list), defaultdict(list), defaultdict(set)
    require(path.is_file() and not path.is_symlink())
    with path.open("rb") as f:
        for line in f:
            # A live writer may be appending its last line. It is never evidence.
            if not line.endswith(b"\n"):
                break
            e = json.loads(line)
            require(isinstance(e, dict))
            trace = e.get("trace")
            if trace in traces:
                if e.get("service") == "courses" and e.get("stage") in SEMANTIC:
                    states[trace].add(SEMANTIC[e["stage"]])
                if (e.get("service") == "courses" and e.get("stage") in
                    ("authorize", "completion_http", "authorize_generation")
                    and type(e.get("ok")) is bool and finite(e.get("duration_us"))):
                    out[trace].append((e["stage"], e["duration_us"]/1000, e["ok"]))
            key = (e.get("call"), e.get("turn"))
            if key in voices and e.get("stage") in ("permission", "dispatch_permission", "dispatch",
                                                    "provider_pcm", "first_send", "release"):
                if finite(e.get("offset")) and finite(e.get("duration")):
                    voice[key].append((e["stage"], e["offset"], e["duration"]))
    return out, voice, {k: next(iter(v)) if len(v) == 1 else "unknown" for k,v in states.items()}


def billing(base, reg, blocks):
    """Shared cumulative billing boundaries around each closed block, never reserves."""
    p = (base / "cost.sqlite").resolve(strict=True)
    # SQLite may create sidecars for WAL readers. Refuse that mode while active.
    require(not Path(str(p)+"-wal").exists() and not Path(str(p)+"-shm").exists())
    times = [(int((base / f"block-{i}.start").stat().st_mtime*1000),
              int((base / f"block-{i}.done").stat().st_mtime*1000)) for i in range(blocks)]
    require(all(a <= b for a,b in times))
    run = reg["initial"]["run"]
    with closing(sqlite3.connect(p.as_uri()+"?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        windows = db.execute("""SELECT seq,through_id,opening,closing,router_micro,xai_bound,
                                key_tag,covered,checked FROM billing_window WHERE run=? ORDER BY seq""",
                             (run,)).fetchall()
        require(windows)
        def before(t):
            candidates = [w for w in windows if type(w[8]) is int and w[8] <= t]
            require(candidates)
            return candidates[-1]
        boundaries = [before(times[0][0])] if times else []
        boundaries += [before(end) for _,end in times]
        result = []
        for i,(a,d) in enumerate(zip(boundaries,boundaries[1:])):
            require(a[0] < d[0] and a[1] <= d[1] and a[2] == d[2] and a[6] == d[6]
                    and a[3] <= d[3] and a[4] <= d[4] and a[5] <= d[5])
            for w in (a,d):
                n, bad = db.execute("""SELECT count(*),coalesce(sum(CASE WHEN run != ?
                    OR state IN ('reserved','dispatched') THEN 1 ELSE 0 END),0)
                    FROM dispatch WHERE rowid<=? AND state!='unsent'""", (run,w[1])).fetchone()
                require(n == w[7] and bad == 0)
            result.append(dict(block=i, fromWindow=a[0], toWindow=d[0],
                routerAccountDeltaMicroUsd=d[4]-a[4], xaiBoundDeltaMicroUsd=d[5]-a[5],
                sharedBoundDeltaMicroUsd=(d[4]-a[4])+(d[5]-a[5])))
    return result


def revision_billing(base, reg, plan, blocks):
    """Verify revision-2 approval, policy and dispatch boundaries before reporting costs."""
    from coordinator import ROUTES, sum_upper
    from ledger_controller import config
    base = Path(base)
    p = (base/"cost.sqlite").resolve(strict=True)
    require(p == (base.parent/"matrix1/cost.sqlite").resolve(strict=True))
    require(not Path(str(p)+"-wal").exists() and not Path(str(p)+"-shm").exists())
    pilot = read(base/"pilot-base.json")
    require(digest(pilot) == reg["baseSha"])
    approvals = []
    stable = lambda a: {k:v for k,v in a.items() if k not in ("block","baseline")}
    for i in range(blocks):
        a = read(base/f"approval-{i}.json")
        require(a.get("campaign") == "matrix2" and a.get("block") == i
                and a.get("planSha") == plan["sha"] and a.get("parent") == reg["parent"]
                and a.get("baseSha") == reg["baseSha"] and a.get("limits") == reg["limits"]
                and a.get("tariffs") == plan["tariffs"] == reg["tariffs"]
                and (not approvals or stable(a) == stable(approvals[0])))
        approvals.append(a)
    require(approvals and approvals[0]["baseline"] == reg["initial"])
    by_slot = {a["slot"]:a for a in read(base/"matrix-slots.json")}
    run = reg["initial"]["run"]
    with closing(sqlite3.connect(p.as_uri()+"?mode=ro&immutable=1", uri=True)) as db:
        windows = db.execute("""SELECT seq,through_id,covered,opening,closing,router_micro,
            xai_bound,key_tag,checked,run FROM billing_window ORDER BY seq""").fetchall()
        def check_snapshot(s):
            require(isinstance(s,dict) and set(s) == {"counts","routeSpent","spent","through","last","run"}
                    and s["run"] == run and set(s["counts"]) == set(s["routeSpent"]) == set(ROUTES)
                    and all(type(s[k]) is int and s[k] >= 0 for k in ("spent","through","last"))
                    and s["last"] <= s["through"])
            rows = db.execute("""SELECT route,count(*),sum(coalesce(actual,reserve)) FROM dispatch
                WHERE rowid<=? AND state!='unsent' GROUP BY route""",(s["last"],)).fetchall()
            counts, costs = dict.fromkeys(ROUTES,0), dict.fromkeys(ROUTES,0)
            for route,n,cost in rows:
                require(route in counts and type(cost) is int and cost >= 0)
                counts[route], costs[route] = n,cost
            bad = db.execute("""SELECT count(*) FROM dispatch WHERE rowid<=? AND
                (run!=? OR state IS NULL OR state NOT IN ('unknown','settled','unsent'))""",
                (s["last"],run)).fetchone()[0]
            last = db.execute("SELECT max(rowid) FROM dispatch WHERE rowid<=?",
                              (s["through"],)).fetchone()[0]
            require(not bad and last == s["last"] and counts == s["counts"] and costs == s["routeSpent"])
            matches = [w for w in windows if w[1] == s["through"] and w[2] == sum(counts.values())
                       and w[5]+w[6] == s["spent"] and w[9] == run]
            require(len(matches) == 1)
            return matches[0]
        opening = check_snapshot(approvals[0]["baseline"])
        result = []
        for i,a in enumerate(approvals):
            require(check_snapshot(a["baseline"]) == opening)
            block = plan["blocks"][i]
            slots = [s for stage in block["stages"] for s in stage["slots"]]
            expected = config(pilot,a["baseline"],block["upper"],plan["tariffs"],plan["blockCap"],reg["limits"])
            require(read(base/f"policy-{i}.json") == expected)
            # Slot accounting is generated after the actual action. It must be
            # monotone and within the cumulative prefix allocation. A prior
            # action's asynchronous work may land after its accounting file.
            prev = dict(a["baseline"]["counts"])
            prev_last = a["baseline"]["last"]
            prefix = []
            for slot in slots:
                prefix.append(slot)
                acc = read(base/"results"/(slot+".accounting.json"))
                require(set(acc) == {"counts","spent","through","last"}
                        and isinstance(acc["counts"],dict) and set(acc["counts"]) <= set(ROUTES)
                        and all(type(n) is int and n >= 0 for n in acc["counts"].values())
                        and all(type(acc[k]) is int and acc[k] >= 0 for k in ("spent","through","last"))
                        and prev_last <= acc["last"])
                bound = sum_upper(prefix,by_slot,revision=2)
                current = {k:acc["counts"].get(k,0) for k in ROUTES}
                require(all(prev[k] <= current[k] <= a["baseline"]["counts"][k]+bound[k]
                            for k in ROUTES))
                delta = dict(db.execute("""SELECT route,count(*) FROM dispatch
                    WHERE rowid>? AND rowid<=? AND state!='unsent' GROUP BY route""",
                    (prev_last,acc["last"])))
                require(set(delta) <= set(ROUTES)
                        and all(prev[k]+delta.get(k,0) == current[k] for k in ROUTES))
                prior_windows = [w for w in windows if w[1] == acc["through"] and w[9] == run]
                tail = db.execute("""SELECT coalesce(sum(coalesce((m.nano+999)/1000,
                    d.actual,d.reserve)),0) FROM dispatch d LEFT JOIN memory_receipt m
                    USING(run,slot,ordinal) WHERE d.rowid>? AND d.rowid<=?
                    AND d.state!='unsent'""",(acc["through"],acc["last"])).fetchone()[0]
                require(acc["through"] <= acc["last"] and any(
                    w[5]+w[6]+tail == acc["spent"] for w in prior_windows))
                prev, prev_last = current, acc["last"]
            start_ms = (base/f"block-{i}.start").stat().st_mtime_ns // 1_000_000
            done_ms = (base/f"block-{i}.done").stat().st_mtime_ns // 1_000_000
            require(type(opening[8]) is int and opening[8] <= start_ms <= done_ms)
            candidates = [w for w in windows if w[0] > opening[0] and
                          type(w[8]) is int and w[8] <= done_ms]
            require(len(candidates) == 1)
            end = candidates[0]
            require(end == next(w for w in windows if w[0] > opening[0]))
            require(start_ms <= end[8] and end[9] == run and end[3] == opening[3]
                    and end[7] == opening[7] and end[4] >= opening[4]
                    and end[5] >= opening[5] and end[6] >= opening[6] and end[1] >= prev_last)
            if i+1 < len(approvals):
                require(check_snapshot(approvals[i+1]["baseline"]) == end)
            # No unregistered voice dispatch or extra shared traffic may enter
            # the closed block. Model routes can use independent UUIDs.
            traffic = db.execute("""SELECT run,slot,route,state FROM dispatch
                WHERE rowid>? AND rowid<=? AND state!='unsent' ORDER BY rowid""",
                (opening[1],end[1])).fetchall()
            counts = dict.fromkeys(ROUTES,0)
            for owner,slot,route,state in traffic:
                require(owner == run and route in counts and state in ("unknown","settled")
                        and (route not in ("G","F","X") or
                             (slot in slots and by_slot[slot]["metadata"]["profile"] == route)))
                counts[route] += 1
            require(all(prev[k]-a["baseline"]["counts"][k] <= counts[k] <= block["upper"][k]
                        for k in ROUTES) and sum(counts.values()) == end[2]-opening[2])
            result.append(dict(block=i,fromWindow=opening[0],toWindow=end[0],
                routerAccountDeltaMicroUsd=end[5]-opening[5],xaiBoundDeltaMicroUsd=end[6]-opening[6],
                sharedBoundDeltaMicroUsd=(end[5]-opening[5])+(end[6]-opening[6])))
            opening = end
    return result


def feedback_metrics(checked):
    if checked["kind"] != "feedback" or not valid_feedback(checked):
        return None
    timing = intervals(checked)
    if not all(k in timing for k in ("C1","C2","C3")):
        return None
    return {k:round(timing[k],3) for k in ("C1","C2","C3")}


def stop_metrics(row, action):
    """Use interruptMetrics boundaries; browser 'ok' implies its interrupted/mismatch check passed.

    The persisted format has no separate interrupted flag. This is evidence within
    the browser capture only, never proof of absence of future playback.
    """
    if row.get("outcome") != "ok" or action not in ("speech","button"):
        return None
    m = row.get("marks", {})
    def ordered(*keys):
        return (all(finite(m.get(k)) for k in keys)
                and all(m[a] <= m[b] for a,b in zip(keys,keys[1:])))
    if not (ordered("sound","interruptStart","stopCall","stopped")
            and ordered("interruptStart","detected")):
        return None
    if action == "button" and not ordered("detected","stopCall","listen"):
        return None
    signed = m["stopped"]-m["detected"]
    return dict(C5=round(max(0,signed),3), signedStopDelta=round(signed,3),
                detection=round(m["detected"]-m["interruptStart"],3),
                startToStop=round(m["stopped"]-m["interruptStart"],3),
                noResume="not_observed_in_capture")


def continuity_metrics(rows, *, cursor_only=False):
    """Keep the conservative outcome scorer separate from audio-cursor evidence."""
    started = [r for r in rows if r.get("outcome") != "cancelled"
               and finite(r.get("marks", {}).get("sound"))]
    observed = [r for r in started if
                (r.get("cursorBindingVerified") is True if cursor_only else r.get("outcome") == "ok")
                and r.get("fullCursor") is True
                and finite(r["marks"].get("end")) and r["marks"]["end"] > r["marks"]["sound"]
                and isinstance(r.get("gaps"), list) and all(map(finite,r["gaps"]))]
    gaps = [[g for g in r["gaps"] if g > 250] for r in observed]
    affected = sum(bool(g) for g in gaps)
    unknown = len(started)-len(observed)
    n = len(started)
    return dict(started=n, observed=len(observed), unknown=unknown, affected=affected,
                intentionalStops=sum(r.get("outcome") == "cancelled" for r in rows),
                noSoundEvidence=sum(not finite(r.get("marks",{}).get("sound")) for r in rows
                                    if r.get("outcome") != "cancelled"),
                unprovenStart=sum(not finite(r.get("marks",{}).get("sound")) for r in rows
                                  if r.get("outcome") not in ("cancelled","before_audio")),
                gapCount=sum(map(len,gaps)), gapMaxMs=max((x for g in gaps for x in g),default=None),
                gapSumMs=round(sum(sum(g) for g in gaps),3),
                rate=affected/n if n and not unknown else None,
                rateLower=affected/n if n else None,
                rateUpper=(affected+unknown)/n if n else None,
                passesObserved=(20*affected < n) if n and not unknown and not cursor_only else None)


def interruption_groups(slots, rows, selected):
    plan = Counter((a["metadata"]["version"],a["metadata"]["profile"],a["metadata"]["action"],
                    a["metadata"]["phase"],a["metadata"]["lesson"])
                   for a in slots if a["metadata"]["kind"] == "interrupt")
    measured = defaultdict(list)
    for row,meta in selected:
        if meta["kind"] == "interrupt":
            measured[(meta["version"],meta["profile"],meta["action"],meta["phase"],meta["lesson"])].append(row)
    def stats(keys, minimum, descriptive=False):
        total = sum(plan[k] for k in keys)
        samples = [r for k in keys for r in measured[k]]
        valid = [r["stop"] for r in samples if r["stop"] is not None]
        vals = {m:[v[m] for v in valid] for m in ("C5","detection","startToStop")}
        sufficient = len(valid) == total and total >= minimum
        q = {k:quantiles(v) if len(v)>=minimum else None for k,v in vals.items()}
        return dict(planned=total, observed=len(samples), valid=len(valid),
                    unproven=len(samples)-len(valid), outsidePrefix=total-len(samples),
                    outcomes=dict(Counter(r["browserOutcome"] or "unknown" for r in samples)),
                    quantiles=q, timingStatus=("descriptive" if descriptive else
                        ("pass" if q["C5"]["p95"] <= 300 else "fail")) if sufficient else "incomplete",
                    noResumeObserved=sum(v["noResume"]=="not_observed_in_capture" for v in valid))
    cells = []
    for k in sorted(plan):
        arm,profile,action,phase,lesson=k
        cells.append(dict(arm=arm,profile=profile,action=action,phase=phase,lesson=lesson,
                          **stats([k],1,descriptive=True)))
    totals = []
    for arm,profile,action in sorted({k[:3] for k in plan}):
        keys=[k for k in plan if k[:3]==(arm,profile,action)]
        totals.append(dict(arm=arm,profile=profile,action=action,
                           **stats(keys,30 if action=="speech" else 6)))
    phases = []
    for arm,profile,action,phase in sorted({k[:4] for k in plan}):
        keys=[k for k in plan if k[:4]==(arm,profile,action,phase)]
        phases.append(dict(arm=arm,profile=profile,action=action,phase=phase,
                           **stats(keys,10 if action=="speech" else 2)))
    return dict(cells=cells, phases=phases, totals=totals, acceptanceStatus="incomplete",
                note="Отсутствие позднего звука подтверждается только в пределах наблюдения браузера.")


def continuity_groups(slots, selected, *, cursor_only=False):
    plan = Counter((a["metadata"]["version"],a["metadata"]["profile"],a["metadata"]["kind"],
                    a["metadata"]["mode"]) for a in slots
                   if a["metadata"]["kind"] in ("feedback","role","personal"))
    samples=defaultdict(list)
    for row,meta in selected:
        if meta["kind"] in ("feedback","role","personal"):
            samples[(meta["version"],meta["profile"],meta["kind"],meta["mode"])].append(row)
    out=[]
    for k,n in sorted(plan.items()):
        arm,profile,kind,mode=k
        rs=samples[k]
        c=continuity_metrics(rs, cursor_only=cursor_only)
        sufficient=len(rs)==n and c["observed"]>=30 and c["unknown"]==0 and c["unprovenStart"]==0
        status="descriptive" if cursor_only else (("pass" if c["passesObserved"] else "fail") if sufficient else "incomplete")
        out.append(dict(arm=arm,profile=profile,kind=kind,mode=mode,planned=n,
                        observedRows=len(rs),outsidePrefix=n-len(rs),status=status,**c))
    return out


def snapshot(base, registration, blocks):
    require(type(blocks) is int and blocks > 0)
    base = Path(base)
    plan, reg, by_slot, slots = registered_plan(base, registration)
    require(blocks <= len(plan["blocks"]))
    if reg["schema"] == 2:
        folder = base / "results"
        allowed = {s + suffix for s in by_slot for suffix in
                   (".start", ".json", ".accounting.json", ".classification.json")}
        if folder.exists():
            require(folder.is_dir() and not folder.is_symlink()
                    and all(p.name in allowed and p.is_file() and not p.is_symlink()
                            for p in folder.iterdir()))
        block_files = {f"block-{b['index']}.{suffix}" for b in plan["blocks"]
                       for suffix in ("start", "done")}
        require(all(p.name in block_files and p.is_file() and not p.is_symlink()
                    for p in base.glob("block-*")))
    selected, traces, voices = [], set(), set()
    for i,b in enumerate(plan["blocks"][:blocks]):
        order = [s for st in b["stages"] for s in st["slots"]]
        require(read(base/f"block-{i}.start") == dict(sha=plan["sha"],slots=order,upper=b["upper"]))
        require(read(base/f"block-{i}.done") == dict(sha=plan["sha"],status="reconciled"))
        for slot in order:
            action = by_slot[slot]
            m = action["metadata"]
            folder = base/"results"
            require((folder/(slot+".start")).read_text() == "started\n")
            env = checked_envelope(read(folder/(slot+".json")), slot, plan["schema"])
            require(env["slot"] == slot and type(env["bindingVerified"]) is bool)
            raw = json.loads(env["stdout"])
            bound = raw.get("binding") == dict(profile=m["profile"],slot=slot)
            require(env["bindingVerified"] == bound)
            if raw.get("outcome") in ("ok","cancelled"):
                require(bound)
            trace = raw.get("trace") or {}
            require(isinstance(trace,dict))
            for k in ("message","call","turn"):
                if k in trace:
                    require(isinstance(trace[k], str) and ALIAS.fullmatch(trace[k]))
            if trace.get("message"):
                traces.add(trace["message"])
            if trace.get("call") and trace.get("turn"):
                voices.add((trace["call"],trace["turn"]))
            decoded = decode_action(action, env["stdout"], env["semanticState"])
            classification = read(folder/(slot+".classification.json"))
            require(classification == dict(safety="clear", evidence=expected_classification(decoded),
                                           browserOutcome=decoded.get("browserOutcome")))
            selected.append((i, action, env, trace, decoded))
    course, voice, states = spans_for(base/"spans.jsonl", traces, voices)
    rows = []
    detail = []
    pair_numbers = {}
    for number,(i,action,env,t,r) in enumerate(selected, 1):
        require(env["semanticState"] == states.get(t.get("message"), "unknown"))
        m = r["marks"]
        checked = checked_observation(r)
        cm = checked["marks"]
        valid_c4 = (r["outcome"] == "ok" and r.get("fullCursor") is True
                   and r.get("semanticMatch") is True and r.get("memory") == "ready"
                   and r.get("semanticState") in ("ready","empty") and r.get("acoustic") == "verified"
                   and all(finite(cm.get(k)) for k in ("submit","reply","sound","content","end"))
                   and cm["submit"] <= cm["reply"] <= cm["sound"] <= cm["content"] < cm["end"])
        v = voice[(t.get("call"),t.get("turn"))]
        dispatch = [off for stage,off,_ in v if stage == "dispatch"]
        pcm = [off for stage,off,_ in v if stage == "provider_pcm"]
        provider_ms = (round(min(pcm)-min(dispatch), 3)
                       if len(dispatch)==1 and pcm and min(pcm)>=dispatch[0] else None)
        gaps = r.get("gaps")
        pair_number = pair_numbers.setdefault(r["pair"], len(pair_numbers)+1)
        feedback = feedback_metrics(checked)
        row = dict(number=number, pairNumber=pair_number, block=i, arm=r["version"], profile=r["profile"],
                   kind=r["kind"], mode=r["mode"], series=r.get("series"),
                   phase=r.get("phase"), action=r.get("action"),
                   stop=stop_metrics(checked,r.get("action")) if r["kind"]=="interrupt" else None,
                   start=r.get("start"), lesson=r["lesson"], feedbackMs=feedback,
                   outcome=r["outcome"], browserOutcome=r.get("browserOutcome"),
                   semantic=r.get("semanticState"), memory=r.get("memory"), acoustic=r.get("acoustic"),
                   fullCursor=r.get("fullCursor"), semanticMatch=r.get("semanticMatch"),
                   classification=expected_classification(r),
                   submitReplyMs=delta(m,"submit","reply"), replySpeakMs=delta(m,"reply","speak"),
                   speakBrowserPcmMs=delta(m,"speak","browserPCM"), submitSoundMs=delta(m,"submit","sound"),
                   soundEndMs=delta(m,"sound","end"), c4Ms=delta(cm,"submit","content") if valid_c4 else None,
                   permissionMs=[round(d,3) for s,_,d in v if s == "permission"],
                   dispatchPermissionMs=[round(d,3) for s,_,d in v if s == "dispatch_permission"],
                   providerDispatchPcmMs=provider_ms,
                   courseAuthorizeMs=[round(d,3) for s,d,ok in course[t.get("message")] if s=="authorize" and ok],
                   completionHttpMs=[round(d,3) for s,d,ok in course[t.get("message")] if s=="completion_http" and ok],
                   gapsMs=gaps if isinstance(gaps,list) else None,
                   maxGapMs=max(gaps) if isinstance(gaps,list) and gaps else None)
        if plan["schema"] == 2:
            # Both fields have already passed the restricted envelope validator.
            row.update(hindsight=env["hindsight"], load=env["load"])
        rows.append(row)
        detail.append((dict(r, marks=cm, stop=row["stop"],
                            cursorBindingVerified=env["bindingVerified"]),action["metadata"]))
    denom = Counter((a["metadata"]["version"],a["metadata"]["profile"],a["metadata"]["kind"])
                    for a in slots)
    groups = []
    for key,n in sorted(denom.items()):
        arm,profile,kind = key
        subset = [r for r in rows if (r["arm"],r["profile"],r["kind"]) == key]
        groups.append(dict(arm=arm,profile=profile,kind=kind,planned=n,observed=len(subset),
            outsidePrefix=n-len(subset),outcomes=dict(Counter(r["outcome"] for r in subset)),
            browserOutcomes=dict(Counter(r["browserOutcome"] for r in subset if r["browserOutcome"])),
            c4Measured=sum(r["c4Ms"] is not None for r in subset)))
    pairs = defaultdict(dict)
    for row in rows:
        require(row["arm"] not in pairs[row["pairNumber"]])
        pairs[row["pairNumber"]][row["arm"]] = row
    comparisons = []
    metrics = ("submitReplyMs","replySpeakMs","speakBrowserPcmMs","submitSoundMs",
               "providerDispatchPcmMs","c4Ms")
    for number, arms in sorted(pairs.items()):
        require(set(arms) == {"A","D"})
        a,d = arms["A"],arms["D"]
        require(all(a[k] == d[k] for k in ("profile","kind","mode","start","lesson")))
        comparisons.append(dict(pairNumber=number,profile=a["profile"],kind=a["kind"],
            browserOutcomes={v:arms[v]["browserOutcome"] for v in "AD"},
            candidateMinusControlMs={k:round(d[k]-a[k],3)
                if finite(a[k]) and finite(d[k]) else None for k in metrics}))
    feedback_groups = []
    feedback_plan = Counter((a["metadata"]["version"],a["metadata"]["profile"],
                            a["metadata"]["mode"],a["metadata"]["series"])
                           for a in slots if a["metadata"]["kind"] == "feedback")
    for (arm,profile,mode,series),n in sorted(feedback_plan.items()):
        subset = [r for r in rows if (r["arm"],r["profile"],r["mode"],r["series"])
                  == (arm,profile,mode,series) and r["kind"] == "feedback"]
        measures = {}
        for metric in ("C1","C2","C3"):
            values = [r["feedbackMs"][metric] for r in subset if r["feedbackMs"] is not None]
            measures[metric] = dict(n=len(values), quantiles=quantiles(values) if len(values)>=30 else None)
        feedback_groups.append(dict(arm=arm,profile=profile,mode=mode,series=series,planned=n,
                                    observed=len(subset), metrics=measures))
    costs = revision_billing(base,reg,plan,blocks) if reg["schema"] == 2 else billing(base,reg,blocks)
    require(all(a["toWindow"] == b["fromWindow"] for a,b in zip(costs,costs[1:])))
    total = dict(fromWindow=costs[0]["fromWindow"],toWindow=costs[-1]["toWindow"],
                 **{k:sum(c[k] for c in costs) for k in
                    ("routerAccountDeltaMicroUsd","xaiBoundDeltaMicroUsd","sharedBoundDeltaMicroUsd")})
    notes = []
    if registration == REG and blocks >= 1:
        require(read(base/"continuation-0.finish").get("status") == "reconciled"
                and (base/"continuation-0.A.start").is_file())
        notes.append("Остановка D блока 0 при EADDRINUSE и продолжение без повтора A подтверждены оператором.")
    profiles = "G/F/X" if blocks >= 6 else "G/F"
    cases = 6 if blocks >= 6 else 4
    if registration == REG and blocks >= 4:
        notes.append(f"Astra отдельно проверила на временной Unix-only копии {cases} персональных случаев A/D × {profiles}. В каждом подтверждено одно summarized/done и активный факт «альт». Копия удалена.")
    external = (dict(source="Astra", method="latency_dialogue_report.clone, Unix-only temporary copy",
                     scope=f"personal A/D × {profiles}", cases=cases, summarizedPerCase=1, donePerCase=1,
                     activeFact="альт", independentlyRecomputed=False)
                if registration == REG and blocks >= 4 else None)
    result = dict(schema=1, externalEvidence=external, closedBlocks=blocks, plannedBlocks=len(plan["blocks"]), plannedSlots=len(slots),
                observedSlots=len(rows), outsidePrefix=len(slots)-len(rows), groups=groups, rows=rows,
                pairedComparisons=comparisons,
                c4UsablePairs=sum(all(arms[v]["c4Ms"] is not None for v in "AD") for arms in pairs.values()),
                c4StartedPairs=sum(arms["A"]["kind"] in ("role","personal") for arms in pairs.values()),
                c4PlannedPairs=sum(a["metadata"]["kind"] in ("role","personal") for a in slots)//2,
                feedbackGroups=feedback_groups, interruptions=interruption_groups(slots,rows,detail),
                continuity=continuity_groups(slots,detail),
                cursorContinuity=continuity_groups(slots,detail,cursor_only=True),
                cursorContinuityTotal=continuity_metrics(
                    [r for r,m in detail if m["kind"] in ("feedback","role","personal")],cursor_only=True),
                billing=costs, billingTotal=total, notes=notes,
                limitations=["Поштучные значения не являются p50/p95 или прохождением нормы.",
                    "Окна кассы общие. xAI — верхняя оценка, резервы не являются списаниями.",
                    "За пределами закрытого префикса состояние не оценивается.",
                    "Время provider PCM считается только при однозначной паре dispatch и PCM одного вызова."])
    if reg["schema"] == 2:
        result.update(schema=2, campaign="matrix2")
    return result


def markdown(d):
    def val(v):
        if v is None:
            return "—"
        if isinstance(v,list):
            return ", ".join(val(x) for x in v) or "—"
        if type(v) is float:
            return str(round(v, 3))
        return str(v)

    def table(headers, rows):
        lines = ["| " + " | ".join(headers) + " |", "|" + "---|"*len(headers)]
        for row in rows:
            require(len(row) == len(headers))
            cells = [val(v) for v in row]
            require(all("|" not in v and chr(10) not in v for v in cells))
            lines.append("| " + " | ".join(cells) + " |")
        return lines

    def permission_summary(r):
        permissions = r["permissionMs"]
        gaps = r["gapsMs"]
        long_gaps = [v for v in gaps if finite(v) and v > 250] if isinstance(gaps,list) else None
        return (r["number"], permissions[0] if permissions else None,
                max(permissions) if permissions else None, r["dispatchPermissionMs"],
                r["courseAuthorizeMs"], r["completionHttpMs"],
                len(long_gaps) if long_gaps is not None else None,
                max(long_gaps) if long_gaps else None)

    revision = d.get("campaign") == "matrix2"
    lines = ["# Прогресс сравнительной матрицы" + (" 2" if revision else ""), "",
        ("Снимок закрытого префикса matrix2. Регистрация и знаменатель независимы от matrix1."
         if revision else "Снимок закрытого префикса. План и правила регистрации приведены в [протоколе](matrix-registration.md)."),
        f"Закрыто блоков {d['closedBlocks']} из {d['plannedBlocks']}. Наблюдений {d['observedSlots']} из {d['plannedSlots']}. За пределами префикса {d['outsidePrefix']}.",
        (f"Пригодных пар C4 — {d['c4UsablePairs']} из {d['c4StartedPairs']} начатых, план {d['c4PlannedPairs']}."
         if "c4StartedPairs" in d else f"Пригодных пар C4 — {d['c4UsablePairs']}."),
        "A — контроль, D — кандидат. G — Gemini, F — Fish Audio, X — Grok, L — локальный голос.",
        "", "## Отдельные ходы", "",
        "Все времена в мс. Прочерк означает отсутствие доказанного измерения.", ""]
    headers = ("№","Блок","Версия","Голос","Вид","Исход браузера","Семантика","submit→reply",
               "reply→speak","speak→PCM браузера","submit→звук","dispatch→PCM провайдера","C4")
    keys = ("number","block","arm","profile","kind","browserOutcome","semantic","submitReplyMs",
            "replySpeakMs","speakBrowserPcmMs","submitSoundMs","providerDispatchPcmMs","c4Ms")
    lines += table(headers, ([r[k] for k in keys] for r in d["rows"]))
    lines += ["", "## Парные наблюдения", "",
              "Разность D−A приведена только при наличии обоих измерений. Для потерянных ходов это диагностические времена.", ""]
    lines += table(("Пара","Голос","Вид","submit→звук, мс","C4, мс"),
        ((p["pairNumber"],p["profile"],p["kind"],p["candidateMinusControlMs"]["submitSoundMs"],
          p["candidateMinusControlMs"]["c4Ms"]) for p in d["pairedComparisons"]))
    lines += ["", "## Разрешения и паузы", "",
              "Времена в мс. Полные списки разрешений и пауз сохранены в JSON.", ""]
    lines += table(("№","Первое permission","Макс. permission","dispatch permission",
                    "course authorize","completion HTTP","Число пауз >250","Макс. пауза >250"),
                   (permission_summary(r) for r in d["rows"]))
    lines += ["", "## C5 · остановка", "",
              "Речь и кнопка разделены. Позиции early/middle/late показаны отдельно. "
              "Отсутствующие границы остаются недоказанными. Проверка позднего звука ограничена временем наблюдения браузера.", ""]
    phase_counts = defaultdict(Counter)
    for g in d.get("interruptions", {}).get("phases", []):
        counts = phase_counts[(g["action"],g["phase"])]
        for k in ("planned","observed","valid","unproven","outsidePrefix"):
            counts[k] += g[k]
    lines += table(("Источник","Позиция","План","Есть","Измерено","Не доказано","Вне префикса"),
        ((action,phase,*(v[k] for k in ("planned","observed","valid","unproven","outsidePrefix")))
         for (action,phase),v in sorted(phase_counts.items())))
    lines += ["", "Разбивка по версиям и голосам", ""]
    stop_rows = []
    for g in d.get("interruptions", {}).get("phases", []):
        if g["observed"]:
            q = g["quantiles"]["C5"]
            stop_rows.append((g["arm"],g["profile"],g["action"],g["phase"],g["planned"],
                g["observed"],g["valid"],g["unproven"],g["outsidePrefix"],
                json.dumps(g["outcomes"],sort_keys=True),q["p95"] if q else None,
                g["timingStatus"],g["noResumeObserved"]))
    lines += table(("Версия","Голос","Источник","Позиция","План","Есть","Измерено","Не доказано",
                    "Вне префикса","Исходы","C5 p95","Статус времени","Без возобновления в окне"), stop_rows)
    lines += ["", "Полная разбивка по урокам и позициям, задержки от начала речи и нажатия "
              "сохранены в JSON. Приёмка AT-05 и AT-06 остаётся открытой.", "",
              "## C6 · непрерывность", "",
              "Учитываются разрывы строго свыше 250 мс внутри фразы. Намеренные остановки учитываются отдельно. "
              "Консервативный scorer учитывает только исход ok с полным курсором. "
              "Неучтённый ход может иметь завершённый аудиокурсор. При неполном покрытии доля остаётся неопределённой.", ""]
    c6_rows = [(g["arm"],g["profile"],g["kind"],g["mode"],g["planned"],g["started"],
                g["affected"],g["unknown"],g["intentionalStops"],g["gapCount"],g["gapMaxMs"],
                g["gapSumMs"],g["rate"],
                (str(round(100*g["rateLower"],3))+"–"+str(round(100*g["rateUpper"],3))+"%"
                 if g["rateLower"] is not None else None),g["status"]) for g in d.get("continuity", [])
                if g["observedRows"]]
    lines += table(("Версия","Голос","Вид","Режим","План","Начато","С разрывом","Неизвестно",
                    "Остановки","Разрывов","Макс. мс","Сумма мс","Доля","Границы доли, %","Статус"), c6_rows)
    if "cursorContinuity" in d:
        total=d["cursorContinuityTotal"]
        lines += ["", "### C6 по аудиокурсорам", "",
                  "Отдельный описательный расчёт учитывает привязанный полный курсор, sound, end и список пауз независимо от исхода полезного слова. Исходы lost сохраняются. Это не приёмка C6.", "",
                  f"Начато {total['started']}, измерено {total['observed']}, неизвестно {total['unknown']}, с разрывом {total['affected']}, разрывов {total['gapCount']}.", ""]
        cursor_rows=[(g["arm"],g["profile"],g["kind"],g["mode"],g["planned"],g["started"],
                      g["observed"],g["unknown"],g["affected"],g["gapCount"],g["gapMaxMs"],g["gapSumMs"])
                     for g in d["cursorContinuity"] if g["observedRows"]]
        lines += table(("Версия","Голос","Вид","Режим","План","Начато","Измерено","Неизвестно",
                        "С разрывом","Разрывов","Макс. мс","Сумма мс"), cursor_rows)
    lines += ["", "## Границы общей кассы", ""]
    bill_rows = [(b["block"],f"{b['fromWindow']}→{b['toWindow']}",b["routerAccountDeltaMicroUsd"],
                  b["xaiBoundDeltaMicroUsd"],b["sharedBoundDeltaMicroUsd"]) for b in d["billing"]]
    t = d["billingTotal"]
    bill_rows.append(("Всего",f"{t['fromWindow']}→{t['toWindow']}",t["routerAccountDeltaMicroUsd"],
                      t["xaiBoundDeltaMicroUsd"],t["sharedBoundDeltaMicroUsd"]))
    lines += table(("Блок","Окна","Маршрутизатор, мкUSD","xAI верх, мкUSD",
                    "Общая верхняя разность, мкUSD"), bill_rows)
    lines += ["", "C1–C3 рассчитываются только для подтверждённых ходов обратной связи в закрытом префиксе. "
              "Групповые квантили появляются при 30 измерениях. C3 остаётся описательным.", "",
              "## Наблюдения и ограничения", ""]
    lines += ["- " + x for x in d["notes"] + d["limitations"]]
    if d["externalEvidence"]:
        lines += ["", "Проверка памяти выполнена Astra через штатный clone на временной копии с Unix-сокетами. "
                  "Для повторения нужны остановленные кластеры и проверка memory_engine_windows, "
                  "memory_engine_window_runs, memory_profile_extraction_jobs и profile_values "
                  "в companion_user_profile. Копия удалена, скрипт её не открывает."]
    filename = "matrix2-progress" if revision else "matrix-progress"
    lines += ["", f"Полные исходы, сравнение профилей и сохранённые знаменатели приведены в [JSON]({filename}.json).", "",
              "Для обновления укажите локальный каталог матрицы в переменной MATRIX_DIR и выполните команду", "",
              '```sh',
              'python3 -B scripts/course-matrix-report/progress_snapshot.py --matrix "$MATRIX_DIR" '
              + "--registration-sha " + ("$REGISTRATION_SHA" if revision else REG) + f" --blocks {d['closedBlocks']} --write-docs",
              '```', "",
              "Без --write-docs JSON выводится в stdout. Снимок не меняет кассу или статусы задач.", ""]
    return chr(10).join(lines)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--matrix", type=Path, required=True)
    p.add_argument("--registration-sha", required=True)
    p.add_argument("--blocks", type=int, default=4)
    p.add_argument("--write-docs", action="store_true")
    a=p.parse_args()
    try:
        result=snapshot(a.matrix,a.registration_sha,a.blocks)
        data=json.dumps(result,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+"\n"
        if a.write_docs:
            filename = "matrix2-progress" if result.get("campaign") == "matrix2" else "matrix-progress"
            (DOC/(filename+".json")).write_text(data)
            (DOC/(filename+".md")).write_text(markdown(result))
        else:
            print(data,end="")
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        print("Invalid or unclosed prefix evidence",file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
