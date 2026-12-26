"""Pure planner and decoder for the registered warm browser matrix.

No subprocesses, service control, ledger writes or network. The operator must
durably mark a slot started before launching argv and never relaunch it. An
entry is {slot, stdout: str | None, semanticState?: str}. None means a launch
was attempted without a trustworthy result. Entries must form a plan prefix.
"""
import json
from uuid import UUID, uuid5

from latency_pairs import schedule
from latency_report import report
from live_metrics import finite

VERSIONS = {"A": "base", "D": "candidate"}
BROWSER_OUTCOMES = {"ok", "timeout", "lost", "text", "denied", "cancelled",
                    "clarify", "error", "not_started"}
SEMANTIC_STATES = {"ready", "empty", "unknown", "denied", "timeout", "unavailable"}


def actions(run):
    """One immutable browser invocation per slot, in registered order."""
    plan = list(schedule(run))
    seen_slots, seen_subjects = set(), set()
    for m in plan:
        slot = m["slot"]
        subject = str(uuid5(UUID(slot), "subject"))
        if slot in seen_slots or subject in seen_subjects:
            raise ValueError("duplicate slot or subject")
        seen_slots.add(slot)
        seen_subjects.add(subject)
        env = {
            "LATENCY_ARM": m["version"], "LIVE_VERSION": VERSIONS[m["version"]],
            "COURSES_ENGINE": m["engine"], "COURSES_MV_TEST": "1",
            "COURSES_TTS_ISOLATED": "1", "COURSES_TTS_PILOT": "synthetic",
            "PILOT_VOICE": m["profile"], "PILOT_NEW_SUBJECT": subject,
            "PILOT_SLOT_" + str(m["run"]): slot, "LIVE_FIRST": str(m["run"]),
        }
        if m["kind"] == "feedback":
            script = "live-measure.ts"
            env.update(LIVE_MODE=m["mode"], LIVE_PAIRS="1", PILOT_SINGLE="1",
                       PILOT_CASE=m["case"])
        else:
            script = "live-dialogue.ts"
            env.update(LIVE_KIND=m["kind"], LIVE_COUNT="1")
            if m.get("phase"):
                env["LIVE_PHASE"] = m["phase"]
                if m["action"] == "button":
                    env["PILOT_BUTTON"] = "1"
            else:
                env["LATENCY_START"] = m["start"]
        yield dict(slot=slot, subject=subject, metadata=m, env=env,
                   argv=["node", "--import", "tsx", "apps/courses-web/tests/" + script])


def _unknown(meta, reason):
    return dict(meta, outcome="unknown", marks={}, gaps=[], decodeReason=reason)


def decode_action(action, stdout, semantic_state=None):
    """Validate browser identity and retain only reporting fields, never raw output."""
    meta = action["metadata"]
    if stdout is None:
        return _unknown(meta, "missing_result")
    if not isinstance(stdout, str):
        raise ValueError("browser stdout must be text")
    try:
        raw = json.loads(stdout)
    except (ValueError, TypeError) as exc:
        raise ValueError("expected one browser JSON result") from exc
    if not isinstance(raw, dict):
        raise ValueError("expected browser object")
    expected = dict(version=VERSIONS[meta["version"]], engine=meta["engine"],
                    mode=meta["mode"], kind=meta["kind"], run=meta["run"],
                    scenario=meta["scenario"])
    if meta.get("phase"):
        expected["phase"] = meta["phase"]
    if any(raw.get(k) != v for k,v in expected.items()):
        raise ValueError("browser stimulus or version mismatch")
    if semantic_state is not None and semantic_state not in SEMANTIC_STATES:
        raise ValueError("invalid independently checked semantic state")
    outcome = raw.get("outcome")
    if outcome not in BROWSER_OUTCOMES:
        raise ValueError("unknown browser outcome")
    binding = raw.get("binding")
    if binding is not None and binding != {"profile": meta["profile"], "slot": meta["slot"]}:
        raise ValueError("browser voice binding mismatch")
    if outcome == "ok" and binding is None:
        return _unknown(meta, "missing_binding")
    if outcome == "not_started":
        # A launched process cannot erase the operator's started marker.
        return _unknown(meta, "browser_not_started")
    if meta["kind"] in ("role", "personal") and raw.get("start") != meta["start"]:
        raise ValueError("browser start condition mismatch")
    marks = raw.get("marks", {})
    gaps = raw.get("gaps")
    if (not isinstance(marks, dict) or not all(isinstance(k, str) and finite(v) for k,v in marks.items())
        or ("gaps" in raw and (not isinstance(gaps, list) or not all(finite(v) for v in gaps)))):
        raise ValueError("invalid browser timing evidence")
    # Keep only known numeric marks. The browser's optional trace is used by
    # the operator's separate correlation check, never copied into this report.
    allowed = {"speechStart", "speechEnd", "review", "submit", "receipt", "verdict",
               "screen", "content", "end", "reply", "sound", "speak", "listen",
               "interruptStart", "detected", "stopCall", "stopped", "interrupted",
               "openChat", "inputReady", "previousReady", "previousEnd", "channelReady",
               "firstScheduled", "outputClose", "browserPCM", "firstPCM", "socketOpen",
               "socketStart", "audioEnd", "launch", "ticket", "delivery", "playback", "final",
               "partial", "start", "midPart", "stopTrigger", "buffer"}
    clean_marks = {k:v for k,v in marks.items() if k in allowed}
    if outcome == "ok":
        state = "ok"
    elif outcome == "cancelled":
        state = "cancelled"
    elif type(raw.get("httpFailure")) is int and 400 <= raw["httpFailure"] <= 599 and not finite(marks.get("sound")):
        state = "before_audio"
    elif outcome in ("denied", "clarify") and not finite(marks.get("sound")):
        state = "before_audio"
    else:
        state = "unknown"
    result = dict(meta, outcome=state, browserOutcome=outcome, marks=clean_marks,
                  semanticState=semantic_state or "unknown",
                  fullCursor=raw.get("fullCursor") is True,
                  semanticMatch=raw.get("semanticMatch") is True,
                  memory=raw.get("memory") if raw.get("memory") in
                    ("ready", "empty", "denied", "timeout", "unknown") else "unknown",
                  acoustic=raw.get("acoustic") if raw.get("acoustic") in
                    ("verified", "unknown") else "unknown")
    if gaps is not None:
        result["gaps"] = gaps
    trace = raw.get("trace")
    if isinstance(trace, dict) and type(trace.get("sameSocket")) is bool:
        result["sameSocket"] = trace["sameSocket"]
    if type(raw.get("httpFailure")) is int and 400 <= raw["httpFailure"] <= 599:
        result["httpFailure"] = raw["httpFailure"]
    return result


def decode_journal(run, entries):
    """Return the action list and decoded immutable prefix. Reject gaps/replays."""
    plan = list(actions(run))
    rows = []
    for i, entry in enumerate(entries):
        if i >= len(plan) or entry.get("slot") != plan[i]["slot"]:
            raise ValueError("journal is not a unique registered prefix")
        rows.append(decode_action(plan[i], entry.get("stdout"), entry.get("semanticState")))
    return plan, rows


def next_action(run, entries):
    """Never reissue a started slot, even after a crash or ambiguous result."""
    plan, rows = decode_journal(run, entries)
    if any(r["outcome"] == "unknown" for r in rows):
        return None
    return plan[len(rows)] if len(rows) < len(plan) else None


def journal_report(run, entries, **report_options):
    _, rows = decode_journal(run, entries)
    return report(run, rows, **report_options)
