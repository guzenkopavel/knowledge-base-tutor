"""Paired pilot. Preserve all planned slots, including missed turns."""

import argparse
import hashlib
import json
import re
import runpy
from collections import Counter
from pathlib import Path
from uuid import UUID, uuid5

from live_metrics import continuity, intervals, quantiles, finite, LIMITS

ROOT = Path(__file__).resolve().parents[2]
LIVE = runpy.run_path(str(Path(__file__).with_name("live-series.py")))
SOURCE = (
    ROOT
    / "KnowledgeBase/SDD/changes/persea-courses-multi-provider-tts/inputs/acceptance.md"
)
ORDER = ["LGFX", "GXLF", "XFGL", "FLXG"]
CELLS = LIVE["CELLS"][:4]
PROFILES = "LGXF"
OUTCOMES = {
    "ok",
    "wrong",
    "before_audio",
    "interrupted",
    "cancelled",
    "unknown",
    "not_started",
}


def corpus():
    rows = re.findall(r"^\| (\d\d) \| ([^|]+?) \|", SOURCE.read_text(), re.M)
    if [int(i) for i, _ in rows] != list(range(1, 13)):
        raise ValueError("Unexpected A1 corpus")
    return dict(rows)


def schedule(run_id, extra=()):
    seed = UUID(run_id)
    if len(set(extra)) != len(extra) or not set(extra) <= set(CELLS):
        raise ValueError("One additional cycle per cell")

    def slot(series, profile, cell, index, **meta):
        pair = f"{series}-{cell}-{index}"
        return dict(
            slot=str(uuid5(seed, pair + profile)),
            pair=pair,
            series=series,
            profile=profile,
            cell=cell,
            index=index,
            **meta,
        )

    for cycle, cells in [("primary", CELLS), ("extra", extra)]:
        for cell in cells:
            engine = "deeptutor" if cell in CELLS[:2] else "reference"
            if cycle == "primary":
                for p in PROFILES:
                    yield slot("warm", p, cell, 0, engine=engine)
            for block in range(12):
                for p in ORDER[block % 4]:
                    for i in range(3):
                        index = 3 * block + i + 1
                        meta = next(
                            LIVE["metadata"](engine, (cell, "candidate", index, 1))
                        )
                        meta.pop("version")
                        if cell in CELLS[:2]:
                            meta["case"] = ["success", "error", "help"][i]
                            meta["scenario"] = (
                                ("A02", "A03", "A04")
                                if index % 2
                                else ("A07", "A06", "hotel-assisted")
                            )[i]
                        yield slot(cycle, p, cell, index, **meta)
    for series, count in [("speech", 10), ("button", 2)]:
        for j, phase in enumerate(LIVE["CELLS"][4:]):
            for i in range(count):
                for p in ORDER[(i + j) % 4]:
                    meta = next(
                        LIVE["metadata"]("reference", (phase, "candidate", i + 1, 1))
                    )
                    meta.pop("version")
                    yield slot(series, p, phase, i + 1, **meta)


def manifest(run_id, extra=()):
    files = [
        SOURCE,
        Path(__file__),
        Path(__file__).with_name("live_metrics.py"),
        Path(__file__).with_name("live-series.py"),
    ]
    files += [
        ROOT / "apps/courses-web/tests" / f
        for f in (
            "live-observe.js",
            "live-content.ts",
            "live-stimulus.js",
            "live-measure.ts",
            "live-dialogue.ts",
            "tts-operator.ts",
            "live-fixtures.ts",
            "live-timing.ts",
        )
    ]
    files += [
        Path(__file__).with_name("tts_trial.py"),
        ROOT / "services/voice-api/src/course-live.ts",
        ROOT / "services/voice-api/src/providers/course-speech.ts",
        ROOT / "services/voice-api/src/providers/course-pcm.ts",
    ]
    files += [
        ROOT / "services/voice-api/src/providers" / name
        for name in ("course-pilot.ts", "pilot-ledger.ts", "openrouter.ts", "tts.ts")
    ]
    files += [
        ROOT / name
        for name in (
            "services/courses/pilot_billing.py",
            "scripts/course-pilot/live-stack.sh",
            "packages/voice-protocol/browser-audio.ts",
            "services/courses/interaction/voice.py",
            "services/courses/engine/deeptutor/wire.py",
            "apps/courses-web/src/lesson-call.ts",
            "apps/courses-web/src/Practice.tsx",
            "services/voice-api/src/course-call.ts",
            "services/courses/interaction/delivery.py",
            "services/courses/interaction/messages.py",
            "services/courses/engine/deeptutor/runtime.py",
            "scripts/course-pilot/tts-memory.py",
            "package-lock.json",
        )
    ]
    return dict(
        run=run_id,
        extra=list(extra),
        corpus=corpus(),
        slots=list(schedule(run_id, extra)),
        checksums={
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files
        },
        probes=[f"T{i:02}" for i in range(1, 10)],
    )


def economics(tts, other, heard, lesson, answers, calls, cancelled):
    def ratio(cost, duration, scale=1):
        return (
            cost * scale / duration
            if finite(cost) and finite(duration) and duration
            else None
        )

    hour = ratio(tts, lesson, 3600)
    rest = ratio(other, lesson, 3600)
    return dict(
        ttsMinute=ratio(tts, heard, 60),
        ttsHour=hour,
        otherHour=rest,
        ttsAnswer=ratio(tts, answers),
        cancelled=cancelled,
        requests=calls,
        monthly={
            h: {
                k: h * v if v is not None else None
                for k, v in [("tts", hour), ("other", rest)]
            }
            for h in (100, 1000, 10000)
        },
    )


def report(plan, results):
    rows = {r["slot"]: dict(r, outcome="not_started", marks={}) for r in plan}
    if len(rows) != len(plan):
        raise ValueError("duplicate plan")
    seen = set()
    for result in results:
        key = result["slot"]
        if key in seen or key not in rows or result["outcome"] not in OUTCOMES:
            raise ValueError("unknown or repeated result")
        seen.add(key)
        item = rows[key]
        for field in (
            "outcome",
            "marks",
            "gaps",
            "scope",
            "verified",
            "answer",
            "semanticMatch",
        ):
            if field in result:
                item[field] = result[field]
        if item["series"] == "warm":
            continue
        if item["outcome"] == "ok" and item["cell"] in ("personal", "role"):
            expected = {
                "role": ("barista", "receptionist"),
                "personal": ("viola", "guitar"),
            }[item["cell"]]
            word = expected[item["scenario"] == "hotel"]
            matched = (
                bool(
                    re.fullmatch(r"\s*" + word + r"[.!]?\s*", item.pop("answer"), re.I)
                )
                if "answer" in item
                else item.get("semanticMatch") is True
            )
            if not matched or item.get("scope") != item["cell"]:
                item["outcome"] = "wrong"
        if item["outcome"] == "ok" and (
            item.get("verified") is not True
            or (not item.get("phase") and not finite(item["marks"].get("end")))
            or (item.get("phase") and "C5" not in intervals(item))
            or (
                item.get("kind") == "feedback"
                and not {"C1", "C2", "C3"} <= intervals(item).keys()
            )
            or (
                item.get("kind") in ("role", "personal") and "C4" not in intervals(item)
            )
        ):
            item["outcome"] = "unknown"
    values = {
        r["slot"]: intervals(r)
        if r["outcome"] == "ok" and r["series"] != "warm"
        else {}
        for r in rows.values()
    }
    ref = {r["pair"]: values[r["slot"]] for r in rows.values() if r["profile"] == "L"}
    groups = {}
    for row in rows.values():
        name = (row["profile"], row["series"], row["cell"])
        groups.setdefault(name, []).append(row)
        if row["series"] in {"speech", "button"}:
            groups.setdefault((name[0], name[1], "all"), []).append(row)
        if row["series"] in {"primary", "extra"}:
            groups.setdefault((name[0], "combined", name[2]), []).append(row)
    table = {}
    for name, group in groups.items():
        counts = Counter(r["outcome"] for r in group)
        stats = {
            "planned": len(group),
            "started": len(group) - counts["not_started"],
            "outcomes": dict(counts),
            "correctShare": counts["ok"] / len(group),
        }
        if name[1] in ("primary", "extra", "combined"):
            stats["C6"] = continuity(group)
            if counts["unknown"]:
                stats["C6"]["passes"] = False
            stats["C6"]["maxGap"] = max(
                (g for r in group for g in r.get("gaps") or [] if finite(g)),
                default=None,
            )
        for metric in {m for r in group for m in values[r["slot"]]}:
            pairs = [
                (values[r["slot"]][metric], ref.get(r["pair"], {}).get(metric))
                for r in group
                if metric in values[r["slot"]]
            ]
            q = quantiles([a for a, _ in pairs])
            q["paired"] = quantiles([a - b for a, b in pairs if b is not None])
            if metric in LIMITS and name[1] != "button":
                median, tail = LIMITS[metric]
                q["passes"] = (
                    None
                    if q["n"] < 30
                    else (median is None or q["p50"] <= median) and q["p95"] <= tail
                )
            stats[metric] = q
        table["/".join(name)] = stats
    return table


def collect(folder):
    plan = json.loads((folder / "series.json").read_text())
    if plan != manifest(plan["run"], plan["extra"]):
        raise ValueError("Input drift")
    results = []
    for start in (folder / "trials").glob("*.start"):
        path = start.with_suffix(".json")
        result = (
            json.loads(path.read_text())
            if path.exists()
            else dict(slot=start.stem, outcome="unknown")
        )
        if result["slot"] != start.stem:
            raise ValueError("Mismatched slot")
        results.append(result)
    return report(plan["slots"], results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", nargs="?")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--extra", action="append", default=[])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.report:
        print(json.dumps(collect(args.report), indent=2))
        raise SystemExit
    if not args.run:
        parser.error("Specify run UUID or --report")
    data = manifest(args.run, args.extra)
    if args.output:
        with args.output.open("x") as out:
            json.dump(data, out, ensure_ascii=False, indent=2)
    print(dict(Counter(x["series"] for x in data["slots"])))
