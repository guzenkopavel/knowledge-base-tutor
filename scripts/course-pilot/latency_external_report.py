"""Export an anonymous, reproducible report of the completed external diagnostic."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sqlite3

from latency_block import LL, OLD

MARKS = {"submit","reply","screen","speak","sound","content","end","inputReady","openChat","ticket",
         "socketStart","socketOpen","channelReady","firstPCM","browserPCM","firstScheduled","outputClose"}
SPAN_KEYS = {"service","stage","ok","offset_us","duration_us","offset","duration","size","samples"}
STAGES = set("""authorize authorize_generation previous_receipts journal journal_observe context validate_before
style_wait model completion_http validate_completion validate_after prompt policy_bytes save semantic_ready
semantic_empty semantic_unavailable semantic_disabled companion_operator companion_memory companion_agent
bytes_scene bytes_style bytes_activeExercise bytes_facts bytes_history assemble recheck capture recall
serial_search join_search cold_bank_wait history facts_and_commitments admission connectPipecat permission dispatch_permission
dispatch headers slot release provider_pcm normalize first_send audio_end cancel synthesis vad_to_cancel
vad_to_endpoint speaker_wait""".split())


def finite(v):
    return type(v) in (int,float) and math.isfinite(v)


def stats(values):
    values = sorted(v for v in values if finite(v))
    if not values:
        return {"n":0,"p50":None,"p95":None}
    n = len(values)
    median = (values[(n-1)//2]+values[n//2])/2
    return {"n":n,"p50":round(median,1),"p95":round(values[math.ceil(.95*n)-1],1)}


def slot_report(row, source, db, lower, upper):
    marks = source.get("marks",{})
    start = marks.get("submit")
    offsets = {k:round(v-start,1) for k,v in marks.items() if k in MARKS and finite(v) and finite(start)}
    spans = []
    for e in source.get("spans",[]):
        if e.get("stage") not in STAGES or e.get("service","voice") not in ("courses","memory","voice"):
            continue
        spans.append({k:v for k,v in e.items() if k in SPAN_KEYS and
            ((k in ("service","stage")) or (k=="ok" and type(v) is bool) or finite(v))})
    routes = {}
    for route,n,reserve in db.execute("""SELECT route,count(*),coalesce(sum(reserve),0)
        FROM dispatch WHERE rowid>? AND rowid<=? AND state!='unsent' GROUP BY route""",(lower,upper)):
        if route in ("G","F","X","memory","tutor","grader"):
            routes[route] = {"requests":n,"reservedMicroUsd":reserve}
    statuses = lambda x: {k:v for k,v in (x or {}).items()
                          if k in ("200","404","500","502","503","504") and type(v) is int}
    useful = (source.get("acoustic") == "verified" and finite(marks.get("content"))
              and finite(start) and marks["content"] >= start)
    ordered = (all(finite(marks.get(k)) for k in ("submit","reply","sound","content","end"))
               and marks["submit"] <= marks["reply"] <= marks["sound"] <= marks["content"] < marks["end"])
    eligible = (source.get("valid") is True and source.get("outcome") == "ok"
                and not source.get("dispatchViolation") and not source.get("errorType")
                and source.get("bindingVerified") is True and source.get("memory") == "ready"
                and useful and ordered and source.get("semanticState") in ("ready","empty")
                and source.get("fullCursor") is True and source.get("semanticMatch") is True)
    reply_to_speak = (round(offsets["speak"]-offsets["reply"],1)
                      if "speak" in offsets and "reply" in offsets else None)
    return {"arm":row["arm"],"profile":row["profile"],"kind":row["kind"],
            "outcome":source.get("outcome"),"semantic":source.get("semanticState","unknown"),
            "acoustic":source.get("acoustic","unknown"),"passed":source.get("valid") is True,
            "reason":"external_grant_denied_before_dispatch" if source.get("outcome")=="denied"
                     else "complete" if source.get("valid") else "unproven",
            "fullCursor":source.get("fullCursor") is True,"semanticMatch":source.get("semanticMatch") is True,
            "bindingVerified":source.get("bindingVerified") is True,
            "sessionMs":{k:source[k] for k in ("initMs","setupMs") if finite(source.get(k))},
            "marksRelativeToSubmitMs":offsets,
            "usefulWordVerified":useful,"timingOrdered":ordered,
            "usefulWordMs":offsets.get("content") if useful else None,
            "c4Eligible":eligible,"c4WordMs":offsets.get("content") if eligible else None,
            "replyToSpeakMs":reply_to_speak,
            "gapsMs":[v for v in source.get("gaps",[]) if finite(v)],
            "hindsightSetup":statuses(source.get("hindsightSetup")),
            "hindsightMain":statuses(source.get("hindsightMain")),
            "embeddingSetupMs":[v for v in source.get("embeddingSetupMs",[]) if finite(v)],
            "embeddingMainMs":[v for v in source.get("embeddingMainMs",[]) if finite(v)],
            "spans":spans,"dispatchWindow":routes}


def build(original, resumed, ledger_path):
    plan = json.loads((original/"plan.json").read_text())
    continuation = json.loads((resumed/"resume-plan.json").read_text())
    if continuation["slots"] != plan["slots"][1:]:
        raise ValueError("Continuation mismatch")
    rows = []
    lower = plan["baseline"]["last"]
    with sqlite3.connect(ledger_path.resolve().as_uri()+"?mode=ro",uri=True) as db:
        for index,row in enumerate(plan["slots"]):
            root = original if index==0 else resumed
            source = json.loads((root/(row["slot"]+".json")).read_text())
            upper = source["accounting"]["last"]
            if upper < lower:
                raise ValueError("Unordered accounting windows")
            rows.append(slot_report(row,source,db,lower,upper))
            lower = upper
        window = db.execute("""SELECT router_micro,xai_bound FROM billing_window
            WHERE through_id=? ORDER BY seq DESC LIMIT 1""",(lower,)).fetchone()
        initial = db.execute("""SELECT router_micro,xai_bound FROM billing_window
            WHERE through_id=? ORDER BY seq DESC LIMIT 1""",(plan["baseline"]["through"],)).fetchone()
        if window is None or initial is None:
            raise ValueError("Billing windows not reconciled")
    groups = {}
    for kind in ("personal","role"):
        for profile in ("G","F","X"):
            for arm in ("A","D"):
                subset=[r for r in rows if (r["kind"],r["profile"],r["arm"])==(kind,profile,arm)]
                groups[f"{kind}/{profile}/{arm}"] = {
                    "n":len(subset),"passed":sum(r["passed"] for r in subset),
                    "firstSoundMs":stats([r["marksRelativeToSubmitMs"].get("sound") for r in subset]),
                    "usefulWordMs":stats([r["usefulWordMs"] for r in subset]),
                    "c4WordMs":stats([r["c4WordMs"] for r in subset]),
                    "replyToSpeakMs":stats([r["replyToSpeakMs"] for r in subset])}
    counts = Counter(r["semantic"] for r in rows)
    acoustic = Counter(r["acoustic"] for r in rows)
    outcomes = Counter(r["outcome"] for r in rows)
    total = sum(window)
    return {
        "experiment":"Persea Courses external voice diagnostic",
        "scope":"12 pre-registered cold slots; first A/G denied before external synthesis",
        "units":{"marks":"milliseconds from submit","courseSpans":"microseconds","voiceSpans":"milliseconds",
                 "money":"micro USD"},
        "denominators":{"registered":12,"started":len(rows),"voiceDispatched":sum(
            any(k in r["dispatchWindow"] for k in ("G","F","X")) for r in rows),
            "usefulWordVerified":sum(r["usefulWordVerified"] for r in rows),
            "c4Eligible":sum(r["c4Eligible"] for r in rows),
            "passed":sum(r["passed"] for r in rows)},
        "semantic":dict(counts),"acoustic":dict(acoustic),"outcomes":dict(outcomes),
        "descriptiveSessionMetrics":{"startupMs":stats([r["sessionMs"].get("initMs") for r in rows]),
                   "setupMs":stats([r["sessionMs"].get("setupMs") for r in rows])},
        "primaryMetrics":"See groups. Each scope/provider/arm cell has one registered observation.",
        "billing":{"routerMicroUsd":window[0],"xaiBoundMicroUsd":window[1],
                   "globalReconciledUpperMicroUsd":total,"remainingLowerMicroUsd":10_000_000-total,
                   "initialGlobalUpperMicroUsd":sum(initial),"windowDeltaMicroUsd":total-sum(initial),
                   "note":"Global ledger reconciliation; per-slot dispatch windows are conservative reservations, not individual invoices."},
        "groups":groups,"slots":rows,
        "limitations":["One observation per cell; no reliable latency distribution or provider ranking.",
            "First sound is not proof of a useful word. Acoustic unknown is excluded from useful-word metrics.",
            "Hindsight counters are time-window observations and may include background activity.",
            "Role 404 is unavailable, never an empty successful search.",
            "No human listening or acceptance claim."]}


def build_bundle(root, ledger_path):
    plan = json.loads((root/"plan.json").read_text())
    rows = []
    lower = plan["baseline"]["last"]
    with sqlite3.connect(ledger_path.resolve().as_uri()+"?mode=ro", uri=True) as db:
        for row in plan["slots"]:
            source = json.loads((root/(row["slot"]+".json")).read_text())
            upper = source["accounting"]["last"]
            if upper < lower:
                raise ValueError("Unordered billing windows")
            entry = slot_report(row,source,db,lower,upper)
            entry["memory"] = source.get("memory") if source.get("memory") in ("ready","unavailable") else "unknown"
            entry["dispatchViolation"] = bool(source.get("dispatchViolation"))
            rows.append(entry)
            lower = upper
        def billing(through):
            row = db.execute("""SELECT router_micro,xai_bound FROM billing_window
                WHERE through_id=? ORDER BY seq DESC LIMIT 1""",(through,)).fetchone()
            if row is None:
                raise ValueError("Missing reconciled billing window")
            return row
        initial = billing(plan["baseline"]["through"])
        final = billing(lower)
    groups = {}
    for kind in ("personal","role"):
        for profile in "GFX":
            for arm in "AD":
                subset = [r for r in rows if (r["kind"],r["profile"],r["arm"])==(kind,profile,arm)]
                groups[f"{kind}/{profile}/{arm}"] = {
                    "n":len(subset),"passed":sum(r["passed"] for r in subset),
                    "firstSoundMs":stats([r["marksRelativeToSubmitMs"].get("sound") for r in subset]),
                    "usefulWordMs":stats([r["usefulWordMs"] for r in subset]),
                    "c4WordMs":stats([r["c4WordMs"] for r in subset]),
                    "replyToSpeakMs":stats([r["replyToSpeakMs"] for r in subset])}
    return {"experiment":"Persea Courses diagnostic configuration bundle", "configuration":plan["experiment"],
        "scope":"12 registered cold slots; one observation per scope/provider/arm",
        "units":{"marks":"milliseconds from submit","courseSpans":"microseconds","voiceSpans":"milliseconds","money":"micro USD"},
        "denominators":{"registered":len(plan["slots"]),"started":len(rows),
            "voiceDispatched":sum(any(k in r["dispatchWindow"] for k in "GFX") for r in rows),
            "usefulWordVerified":sum(r["usefulWordVerified"] for r in rows),
            "c4Eligible":sum(r["c4Eligible"] for r in rows),"passed":sum(r["passed"] for r in rows)},
        "semantic":dict(Counter(r["semantic"] for r in rows)),
        "acoustic":dict(Counter(r["acoustic"] for r in rows)),
        "outcomes":dict(Counter(r["outcome"] for r in rows)), "groups":groups,"slots":rows,
        "billing":{"openingUpperMicroUsd":sum(initial),"closingUpperMicroUsd":sum(final),
            "windowDifferenceMicroUsd":sum(final)-sum(initial),"routerMicroUsd":final[0],"xaiBoundMicroUsd":final[1],
            "slotWindows":"dispatch counts and reserves, not final per-slot charges"},
        "limitations":["Descriptive only. Flags change together; individual effects cannot be isolated.",
            "Turbo ASR measures synthetic useful-word evidence. It does not prove semantic correctness.",
            "Early assessment dispatch was configured; execution was not directly measured.",
            "Hindsight counters are time windows and may include background activity.",
            "No human listening or acceptance claim."]}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--bundle",action="store_true")
    args=p.parse_args()
    report=build_bundle(LL/"block5",OLD/"cost.sqlite") if args.bundle else build(LL/"block4",LL/"block4-resume",OLD/"cost.sqlite")
    args.out.write_text(json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True)+"\n")


if __name__=="__main__":
    main()
