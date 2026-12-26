"""Read-only, independent AT-07 check against the two frozen Chrome runs."""

import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path
from uuid import UUID

INPUTS = (
    Path(__file__).resolve().parents[2]
    / "KnowledgeBase/SDD/changes"
    / "persea-courses-multi-provider-tts/inputs"
)


def require(condition, field):
    if not condition:
        raise ValueError(f"Pilot evidence mismatch: {field}")


def stats(values):
    data = sorted(values)
    n = len(data)
    require(n and all(map(math.isfinite, data)), "observations")
    return {
        "n": n,
        "p50": (data[(n - 1) // 2] + data[n // 2]) / 2,
        "p95": data[n - 1 - n // 20],
    }


def durations(cell, m):
    if cell in ("review", "auto"):
        return {
            "C1": m["review" if cell == "review" else "receipt"] - m["speechEnd"],
            "C2": m["content"] - m["verdict"],
            "C3": m["verdict"] - m["receipt"],
        }
    if cell in ("role", "personal"):
        return {"C4": m["content"] - m["submit"]}
    return {
        "C5": max(0, m["stopped"] - m["detected"]),
        "endToStop": m["stopped"] - m["interruptStart"],
        "detection": m["detected"] - m["interruptStart"],
    }


def check(folder, report, repeat=False):
    plan = json.loads((folder / "series.json").read_text())["slots"]
    published = json.loads((INPUTS / report).read_text())
    groups = defaultdict(dict)
    seen = set()
    stimuli = {}
    for item in plan:
        profile, series, cell = (item[k] for k in ("profile", "series", "cell"))
        if repeat != (series == "extra"):
            continue
        slot = str(UUID(item["slot"]))
        require(slot not in seen, "repeated slot")
        seen.add(slot)
        result = json.loads((folder / "trials" / (slot + ".json")).read_text())
        require(result["slot"] == slot, "slot")
        if result["outcome"] == "ok":
            require(result["verified"] is True, "verification")
            if series != "warm" and cell in ("personal", "role"):
                require(
                    result["scope"] == cell and result["semanticMatch"] is True, "scope"
                )
        if series == "warm":
            require(result["outcome"] == "ok", "warmup")
        stimulus = (series, cell, item["index"], item.get("scenario"), item["engine"])
        require(stimuli.setdefault(item["pair"], stimulus) == stimulus, "stimulus")
        for key in [cell, "all"] if series in ("speech", "button") else [cell]:
            group = groups[profile, series, key]
            pair = (series, item["pair"])
            require(pair not in group, "duplicate pair")
            group[pair] = result
    require(len(seen) == (144 if repeat else 736), "plan size")
    require(set(published) == {"/".join(k) for k in groups}, "published groups")
    for (profile, series, cell), group in groups.items():
        name = f"{profile}/{series}/{cell}"
        ref = groups["L", series, cell]
        require(group.keys() == ref.keys(), name + " pairs")
        counts = Counter(r["outcome"] for r in group.values())
        actual = {
            "planned": len(group),
            "started": len(group),
            "outcomes": dict(counts),
            "correctShare": counts["ok"] / len(group),
        }
        rows = {k: r for k, r in group.items() if r["outcome"] == "ok"}
        values, differences = defaultdict(list), defaultdict(list)
        for k, row in rows.items() if series != "warm" else ():
            m = row["marks"]
            for metric, value in durations(cell, m).items():
                require(value >= 0, name + " time order")
                values[metric].append(value)
                if ref[k]["outcome"] == "ok":
                    differences[metric].append(
                        value - durations(cell, ref[k]["marks"])[metric]
                    )
        for metric, data in values.items():
            result = stats(data) | {"paired": stats(differences[metric])}
            if metric in ("C1", "C2", "C4"):
                limit = 3000 if metric == "C4" else 1500
                result["passes"] = (
                    len(data) >= 30
                    and result["p50"] <= limit
                    and result["p95"] <= limit * 2
                )
            if metric == "C5" and len(data) >= 30:
                result["passes"] = result["p95"] <= 300
            actual[metric] = result
        if series in ("primary", "extra"):
            gaps = []
            affected = 0
            for row in rows.values():
                require(
                    row["marks"]["end"] > row["marks"]["sound"], "incomplete playback"
                )
                require(all(math.isfinite(g) and g >= 0 for g in row["gaps"]), "gap")
                gaps.extend(row["gaps"])
                affected += any(g > 250 for g in row["gaps"])
            long = [g for g in gaps if g > 250]
            actual["C6"] = {
                "started": len(rows),
                "unknown": 0,
                "affected": affected,
                "gapCount": len(long),
                "gapMs": sum(long),
                "maxGap": max(gaps, default=0),
                "rate": affected / len(rows),
                "passes": len(rows) == len(group) >= 30 and affected * 20 < len(rows),
            }
        for key, expected in actual.items():
            recorded = published[name][key]
            if key in values:
                recorded = {k: recorded[k] for k in expected}
            require(expected == recorded, name + " " + key)
    return groups


def audit(root):
    primary = check(root, "automatic-results.json")
    repeat = check(root / "pool-check", "automatic-personal-repeat.json", True)
    summary = {}
    for profile in "LGFX":
        merged = (
            primary[profile, "primary", "personal"]
            | repeat[profile, "extra", "personal"]
        )
        require(len(merged) == 72, "personal pairs")
        intervals, paired = [], []
        for pair, result in merged.items():
            if result["outcome"] != "ok":
                continue
            run = primary if pair[0] == "primary" else repeat
            baseline = run["L", pair[0], "personal"][pair]
            elapsed = durations("personal", result["marks"])["C4"]
            intervals.append(elapsed)
            if baseline["outcome"] == "ok":
                paired.append(elapsed - durations("personal", baseline["marks"])["C4"])
        summary[profile] = {
            "planned": len(merged),
            "C4": stats(intervals),
            "paired": stats(paired),
            "within2500": sum(t <= 2500 for t in intervals),
        }
    for series, run in (("primary", primary), ("extra", repeat)):
        fish = run["F", series, "personal"]
        gemini = run["G", series, "personal"]
        deltas = [
            durations("personal", f["marks"])["C4"]
            - durations("personal", gemini[k]["marks"])["C4"]
            for k, f in fish.items()
            if f["outcome"] == gemini[k]["outcome"] == "ok"
        ]
        summary[series + "_fish_minus_gemini"] = {
            "differences": stats(deltas),
            "fish_faster": sum(t < 0 for t in deltas),
        }
    return summary


if __name__ == "__main__":
    print(json.dumps(audit(Path(os.environ["COURSES_TTS_DIRECTORY"])), indent=2))
