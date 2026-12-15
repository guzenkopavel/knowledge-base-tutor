"""Summarize paired Chromium calls. Usage: python3 summarize-grok-ab.py ROWS.jsonl REPORT.json"""
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path


def distribution(values):
    values = sorted(x for x in values if x is not None)
    if not values:
        return {"n": 0}
    return {"n": len(values), "p50": statistics.median(values), "p95": values[math.ceil(.95 * len(values)) - 1]}


def measured_start(row):
    return (row.get("inputSent") and row.get("acceptedTurns") == 1
            and row.get("dropped") == 0 and row.get("speechToMainMs") is not None
            and row.get("firstSubmitVsSpeechEndMs", -1000) >= -50)


def summarize(rows):
    pairs = defaultdict(dict)
    arms = {}
    for mode in ("off", "llm"):
        arm = [r for r in rows if r["mode"] == mode]
        for r in arm:
            pair = pairs[(r["id"], r["sha256"], r["repeat"])]
            if mode in pair:
                raise ValueError(f"duplicate arm for {r['id']}, {r['repeat']}")
            pair[mode] = r
        draft_requests = sum(r.get("draftRequests", 0) for r in arm)
        promotions = sum(r.get("promotions", 0) for r in arm)
        arms[mode] = {
            "calls": len(arm), "inputs": sum(bool(r.get("inputSent")) for r in arm),
            "errors": dict(Counter(r["error"] for r in arm if r.get("error"))),
            "missingAudio": sum(r.get("inputSent", False) and r.get("speechToMainMs") is None for r in arm),
            "noEndpoint": sum(r.get("inputSent", False) and r.get("acceptedTurns") == 0 for r in arm),
            "multipleEndpoints": sum(r.get("acceptedTurns", 0) > 1 for r in arm),
            "requests": sum(r.get("requests", 0) for r in arm),
            "draftRequests": draft_requests,
            "unusedDraftRequests": draft_requests - promotions,
            "retries": sum(r.get("retries", 0) for r in arm),
            "promotions": promotions,
            "skips": dict(Counter(v for r in arm for v in r.get("skips", []))),
            "callsWithBusyDraftSlot": sum("process_busy" in r.get("skips", []) for r in arm),
            "discards": dict(Counter(v for r in arm for v in r.get("discards", []))),
            "ttsHttpErrorsObserved": dict(Counter(v for r in arm for v in r.get("ttsHttpErrors", []))),
            "callsWithTtsStatusCapture": sum("ttsHttpErrors" in r for r in arm),
            "callsWithDroppedJournalEvents": sum(r.get("dropped", 0) > 0 for r in arm),
            "positiveLead": sum((r.get("eligibleLeadMs") or 0) > 0 for r in arm),
            "eligibleWindowMs": distribution([r.get("eligibleLeadMs") for r in arm]),
        }
    complete = [p for p in pairs.values() if len(p) == 2]
    paired_inputs = [p for p in complete if all(r.get("inputSent") for r in p.values())]
    with_start = [p for p in complete if all(measured_start(r) for r in p.values())]
    good = [p for p in with_start if not any(r.get("error") for r in p.values())]
    same = [p for p in good if p["off"]["transcriptHash"] == p["llm"]["transcriptHash"]]
    eligible = [p for p in same if all((r.get("eligibleLeadMs") or 0) > 0 for r in p.values())]
    with_jev = [p for p in good if all(r.get("jevGapMs") is not None for r in p.values())]
    def savings(group):
        return distribution([p["off"]["speechToMainMs"] - p["llm"]["speechToMainMs"] for p in group])
    by_case = defaultdict(list)
    for pair in complete:
        baseline = pair["off"]
        if measured_start(baseline) and not baseline.get("error"):
            by_case[(baseline["sha256"], baseline["transcriptHash"])].append(baseline["speechToMainMs"])
    jitter = [abs(a - b) for repeats in by_case.values() for a, b in combinations(repeats, 2)]
    for mode in arms:
        for metric in ("speechToMainMs", "submitToMainMs", "jevGapMs"):
            arms[mode][metric] = distribution([p[mode].get(metric) for p in good])
    return {
        "completePairs": len(complete), "incompletePairs": len(pairs) - len(complete),
        "firstStartSavingsIncludingErrorsMs": savings(with_start),
        "matchedFirstStartIncludingErrorsMs": savings([p for p in with_start
                                                      if p["off"]["transcriptHash"] == p["llm"]["transcriptHash"]]),
        "playablePairs": len(good), "matchedTranscriptPairs": len(same), "modes": arms,
        "pairedSavingsMs": savings(good), "matchedTranscriptSavingsMs": savings(same),
        "matchedWithPositiveLeadSavingsMs": savings(eligible),
        "sharedJevGapMs": {mode: distribution([p[mode]["jevGapMs"] for p in with_jev]) for mode in arms},
        "usedDraftSavingsMs": savings([p for p in same if p["llm"]["promotions"]]),
        "matchedByOrderMs": {o: savings([p for p in same if p["off"]["order"] == o]) for o in ("off/llm", "llm/off")},
        "baselineRepeatVariationMs": distribution(jitter),
        "pairedInputs": len(paired_inputs),
        "requestsForPairedInputs": {m: sum(p[m]["requests"] for p in paired_inputs) for m in arms},
        "extraRequestsOnPairedInputs": sum(p["llm"]["requests"] - p["off"]["requests"] for p in paired_inputs),
    }


if __name__ == "__main__":
    source, target = map(Path, sys.argv[1:])
    rows = [json.loads(line) for line in source.read_text().splitlines() if line.strip()]
    summary = {str(n): summarize([r for r in rows if r["width"] == n]) for n in sorted({r["width"] for r in rows})}
    report = {"method": "Chromium WebAudio; final active 10 ms frame (RMS > 0.003) to primary playback; p95 nearest rank",
              "billedUsage": None, "parallelSessions": summary, "rows": rows}
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(summary, ensure_ascii=False))
