"""Pre-register matched builds of the A1 pilot. No credentials or learner ids."""
from collections import Counter, defaultdict
from uuid import UUID, uuid5
import json
from tts_series import LIVE, ORDER, OUTCOMES
from live_metrics import continuity, finite, intervals, quantiles


def schedule(run):
    seed = UUID(run)
    for cell in LIVE["CELLS"]:
        cut = cell in ("early", "middle", "late")
        feedback = cell in ("auto", "review")
        engine = "deeptutor" if feedback else "reference"
        for ordinal in range(12 if cut else 72 if feedback else 36):
            repeat, i = divmod(ordinal, 36)
            for voice in ORDER[i % 4]:
                pair = uuid5(seed, f"{cell}/{voice}/{ordinal}")
                # Counterbalance within lesson and cold/warm strata.
                reverse = (repeat + i // 4 + i % 2 + ORDER[0].index(voice)) % 2
                for arm in ("DA" if reverse else "AD"):
                    meta = next(LIVE["metadata"](engine, (cell, arm, i + 1, 1)))
                    meta.update(pair=str(pair), slot=str(uuid5(pair, arm)), profile=voice,
                                lesson="hotel" if i % 2 else "cafe")
                    if cut:
                        meta["action"] = "speech" if i < 10 else "button"
                    elif feedback:
                        meta["series"] = repeat + 1
                        meta["case"] = ("success", "error", "help")[i % 3]
                        meta["scenario"] = (("A07", "A06", "hotel-assisted") if i % 2
                                            else ("A02", "A03", "A04"))[i % 3]
                    else:
                        meta["start"] = "first" if i % 4 < 2 else "continuation"
                    yield meta


def matched(plan, rows):
    slots = {s["slot"]: s for s in plan}
    received = {}
    for row in rows:
        slot = row["slot"]
        if slot in received or slot not in slots:
            raise ValueError("duplicate or unplanned slot")
        if any(row.get(k) != v for k, v in slots[slot].items()):
            raise ValueError("stimulus or version mismatch")
        if row["outcome"] not in OUTCOMES:
            raise ValueError("unknown status")
        received[slot] = row
    return [received.get(s["slot"], dict(s, outcome="not_started", marks={}, gaps=[])) for s in plan]


def c4(rows, expected=36):
    """A single profile × mode. Preserve misses in both denominators."""
    if len({(r["profile"], r["kind"]) for r in rows}) != 1:
        raise ValueError("mixed group")
    values = {"A": {}, "D": {}}
    report = {}
    for arm, xs in values.items():
        group = [r for r in rows if r["version"] == arm]
        if len(group) != expected or len({r["pair"] for r in group}) != expected:
            raise ValueError("incomplete plan")
        totals, semantic = Counter(), Counter()
        audible = timing = correct = 0
        for r in group:
            status = r["outcome"]
            m = r.get("marks", {})
            audible += finite(m.get("sound"))
            state = r.get("semanticState")
            if state is None:
                state = "ready" if r.get("semanticAvailable") is True else "unknown"
            semantic[state] += 1
            if status == "ok" and r.get("semanticMatch") is True and r.get("fullCursor") is True:
                correct += 1
            if status == "ok":
                m = r["marks"]
                if r.get("semanticMatch") is False:
                    status = "wrong"
                elif not (r.get("semanticMatch") is True and r.get("fullCursor") is True
                          and r.get("memory") == "ready" and state in ("ready", "empty")
                          and all(finite(m.get(k)) for k in ("submit", "reply", "sound", "content", "end"))
                          and m["submit"] <= m["reply"] <= m["sound"] <= m["content"] < m["end"]):
                    status = "unknown"
                else:
                    xs[r["pair"]] = intervals(r)["C4"]
                    timing += 1
            totals[status] += 1
        report[arm] = dict(planned=expected, started=expected-totals["not_started"],
                           outcomes=dict(totals), audible=audible, semantic=dict(semantic),
                           fullCorrect=correct, completeness=correct/expected, timingValid=timing,
                           time=quantiles(xs.values()),
                           within2500=sum(x <= 2500 for x in xs.values()) / expected)
    pairs = values["A"].keys() & values["D"].keys()
    report["pairs"] = len(pairs)
    report["difference"] = quantiles([values["D"][p]-values["A"][p] for p in pairs])
    report["completenessDelta"] = report["D"]["completeness"] - report["A"]["completeness"]
    a, d = report["A"]["time"], report["D"]["time"]
    report["quantileDelta"] = {q: d[q]-a[q] for q in ("p50", "p95")} if a and d else None
    report["sufficient"] = len(pairs) >= (30 if expected == 36 else expected) and all(
        not any(report[a]["outcomes"].get(k) for k in ("unknown", "not_started")) for a in values)
    return report


def paired_group(rows, metrics):
    """Keep planned slots and count unknown endings even when no interval exists."""
    versions = {"A": {}, "D": {}}
    result = {}
    for arm, samples in versions.items():
        group = [r for r in rows if r["version"] == arm]
        counts, stats = Counter(), defaultdict(list)
        heard = 0
        for r in group:
            counts[r["outcome"]] += 1
            heard += finite(r.get("marks", {}).get("sound"))
            if r["outcome"] != "ok":
                continue
            measured = intervals(r)
            for key in metrics:
                if key in measured:
                    stats[key].append(measured[key])
                    samples.setdefault(key, {})[r["pair"]] = measured[key]
        result[arm] = dict(planned=len(group), started=len(group)-counts["not_started"],
                           audible=heard, outcomes=dict(counts),
                           ms={k: quantiles(v) for k,v in stats.items()})
        if any(r.get("action") == "speech" for r in group):
            result[arm]["stop"] = dict(
                detection=quantiles([intervals(r)["detection"] for r in group
                                     if r["outcome"] == "ok" and "detection" in intervals(r)]),
                endToStop=quantiles([intervals(r)["endToStop"] for r in group
                                     if r["outcome"] == "ok" and "endToStop" in intervals(r)]))
        if all(not r.get("phase") for r in group):
            result[arm]["continuity"] = continuity(group)
            gaps = [g for r in group if r["outcome"] == "ok"
                    for g in r.get("gaps", []) if finite(g) and g > 250]
            result[arm]["continuity"]["maxGap"] = max(gaps) if gaps else 0
    result["paired"] = {}
    for key in metrics:
        a, d = versions["A"].get(key, {}), versions["D"].get(key, {})
        common = a.keys() & d.keys()
        result["paired"][key] = quantiles([d[p]-a[p] for p in common])
    return result


def summarize(plan, results):
    """Separate primary series, versions, voices, interruption actions and modes."""
    rows = matched(plan, results)
    groups = defaultdict(list)
    for row in rows:
        kind = row["kind"]
        if kind == "feedback":
            keys = ("kind", "profile", "mode", "series")
            metric = ("C1", "C2", "C3", "toScreen", "toContent", "editing", "submission")
        elif kind == "interrupt":
            keys = ("kind", "profile", "phase", "action")
            metric = ("C5", "detection", "endToStop", "signedStopDelta")
        else:
            keys = ("kind", "profile")
            metric = ("C4", "toSound")
        groups[(tuple((k, row.get(k)) for k in keys), metric)].append(row)
        if kind == "feedback":
            total_keys = (("kind", kind), ("profile", row["profile"]), ("mode", row["mode"]), ("series", "total"))
            groups[(total_keys, metric)].append(row)
    output = {}
    for (key, metrics), group in groups.items():
        label = "/".join(str(v) for _,v in key)
        output[label] = c4(group) if group[0]["kind"] in ("personal", "role") else paired_group(group, metrics)
    for key, group in groups.items():
        if group[0]["kind"] in ("personal", "role"):
            label = "/".join(str(v) for _,v in key[0])
            for start in ("first", "continuation"):
                selected = [r for r in group if r.get("start") == start]
                if len(selected) == 36:
                    output[label + "/" + start] = c4(selected, expected=18)
        elif group[0]["kind"] == "interrupt":
            label = "/".join(str(v) for _,v in key[0])
            # Aggregate all three phases without mixing speech and button.
            profile, action = group[0]["profile"], group[0]["action"]
            selected = [r for r in rows if r["kind"] == "interrupt"
                        and r["profile"] == profile and r["action"] == action]
            output["interrupt/" + profile + "/" + action + "/total"] = paired_group(selected, key[1])
    return output


if __name__ == "__main__":
    import sys
    print(json.dumps(list(schedule(sys.argv[1])), sort_keys=True, separators=(",", ":")))
