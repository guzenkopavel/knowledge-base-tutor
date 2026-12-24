"""Recompute timing distributions from anonymized browser marks, never server wall time."""

import argparse
import json
from collections import Counter, defaultdict
from math import ceil, isfinite
from pathlib import Path
from statistics import median

OUTCOMES = {
    "not_started",
    "ok",
    "timeout",
    "lost",
    "text",
    "denied",
    "cancelled",
    "clarify",
    "error",
}
LIMITS = {"C1": (1500, 3000), "C2": (1500, 3000), "C4": (3000, 6000), "C5": (None, 300)}


def quantiles(values):
    if not values:
        return None
    xs = sorted(values)
    return {"n": len(xs), "p50": median(xs), "p95": xs[ceil(len(xs) * 0.95) - 1]}


def finite(n):
    return type(n) in (float, int) and isfinite(n) and n >= 0


def intervals(row):
    m = row["marks"]
    start = "submit" if row["mode"] == "review" else "speechEnd"
    if row.get("phase"):
        pairs = {
            "C5": ("detected", "stopped"),
            "detection": ("interruptStart", "detected"),
            "endToStop": ("interruptStart", "stopped"),
        }
    elif row["kind"] == "feedback":
        pairs = {
            "C1": ("speechEnd", "review" if row["mode"] == "review" else "receipt"),
            "C2": ("verdict", "content"),
            "C3": ("receipt", "verdict"),
            "toScreen": (start, "screen"),
            "toContent": (start, "content"),
            "toSound": (start, "sound"),
        }
        if row["mode"] == "review":
            pairs.update(editing=("review", "submit"), submission=("submit", "receipt"))
    else:
        pairs = {"C4": ("submit", "content"), "toSound": ("submit", "sound")}
    measurements = {
        key: m[b] - m[a]
        for key, (a, b) in pairs.items()
        if finite(m.get(a)) and finite(m.get(b)) and m[a] <= m[b]
    }

    if row.get("phase"):
        if not {"detection", "endToStop"} <= measurements.keys():
            measurements.pop("C5", None)
        else:
            # If local interruption is confirmed before the server VAD event,
            # there is no remaining audio to stop at detection.
            delta = m["stopped"] - m["detected"]
            measurements.update(signedStopDelta=delta, C5=max(0, delta))
    return measurements


def continuity(rows):
    started = [r for r in rows if finite(r["marks"].get("sound"))]
    observed = [
        r
        for r in started
        if r["outcome"] == "ok"
        and finite(r["marks"].get("end"))
        and r["marks"]["end"] > r["marks"]["sound"]
        and isinstance(r.get("gaps"), list)
        and all(map(finite, r["gaps"]))
    ]
    affected = [[g for g in r["gaps"] if g > 250] for r in observed]
    bad = sum(bool(g) for g in affected)
    return {
        "started": len(started),
        "unknown": len(started) - len(observed),
        "affected": bad,
        "gapCount": sum(map(len, affected)),
        "gapMs": sum(map(sum, affected)),
        "rate": bad / len(started)
        if observed and len(observed) == len(started)
        else None,
        "passes": len(started) == len(observed) >= 30 and 20 * bad < len(started),
    }


def group(rows):
    samples = defaultdict(list)
    for r in rows:
        if r["outcome"] == "ok":
            for k, value in intervals(r).items():
                samples[k].append(value)
    return {
        "planned": len(rows),
        "started": sum(r["outcome"] != "not_started" for r in rows),
        "outcomes": dict(Counter(r["outcome"] for r in rows)),
        "ms": {k: quantiles(v) for k, v in samples.items()},
    }


def report(rows):
    groups, audio = defaultdict(list), defaultdict(list)
    seen = set()
    for r in rows:
        if "run" in r:
            key = tuple(
                r.get(k) for k in ("version", "engine", "mode", "kind", "phase", "run")
            )
            if key in seen:
                raise ValueError("Duplicate measurement")
            seen.add(key)
        if r["outcome"] not in OUTCOMES or r["version"] not in {"base", "candidate"}:
            raise ValueError("Invalid observation")
        if r.get("series", "warm") != "warm":
            raise ValueError("Separate cold, diagnostic, fault and load reports")
        kind = r["kind"]
        if r.get("phase"):
            name = "interruption/" + r["phase"]
        else:
            name = r["engine"] + "/" + r["mode"] if kind == "feedback" else kind
            audio[(r["version"], kind)].append(r)
        groups[(r["version"], name)].append(r)
    result = {}
    for (version, name), batch in sorted(groups.items()):
        summary = group(batch)
        result[version + "/" + name] = summary
        if version != "candidate":
            continue
        base = group(groups.get(("base", name), []))
        for key, dist in summary["ms"].items():
            before = base["ms"].get(key)
            if before:
                dist["deltaMs"] = {q: dist[q] - before[q] for q in ("p50", "p95")}
                dist["deltaPct"] = {
                    q: 100 * d / before[q] if before[q] else None
                    for q, d in dist["deltaMs"].items()
                }
            if key in LIMITS:
                p50, p95 = LIMITS[key]
                dist["passes"] = (
                    dist["n"] >= 30
                    and (p50 is None or dist["p50"] <= p50)
                    and dist["p95"] <= p95
                )
            elif key == "C3" and name.startswith("deeptutor/"):
                dist["passes"] = bool(
                    before
                    and min(dist["n"], before["n"]) >= 30
                    and all(dist[q] <= 0.70 * before[q] for q in ("p50", "p95"))
                )
    return {
        "groups": result,
        "C6": {"/".join(k): continuity(v) for k, v in audio.items()},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            report(
                json.loads(line)
                for path in args.files
                for line in path.read_text().splitlines()
            ),
            indent=2,
        )
    )
