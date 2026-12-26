import json
from uuid import uuid4

import pytest

from latency_matrix import actions, decode_action, decode_journal, journal_report, next_action


def browser(action, outcome="ok"):
    m = action["metadata"]
    raw = dict(version={"A":"base","D":"candidate"}[m["version"]], engine=m["engine"],
               mode=m["mode"], kind=m["kind"], scenario=m["scenario"], run=m["run"],
               binding=dict(profile=m["profile"], slot=m["slot"]), outcome=outcome,
               fullCursor=True, semanticMatch=True, acoustic="verified", memory="ready",
               gaps=[], marks={})
    if m.get("phase"):
        raw["phase"] = m["phase"]
        raw["marks"] = dict(sound=100, interruptStart=200, detected=240,
                            stopCall=250, stopped=260, listen=270)
    elif m["kind"] == "feedback":
        raw["marks"] = dict(speechEnd=100, review=120, submit=130, receipt=150,
                            verdict=180, screen=190, sound=200, content=210, end=300)
    else:
        raw["start"] = m["start"]
        raw["marks"] = dict(openChat=10, inputReady=20, submit=100, reply=130, sound=200, content=210, end=300)
        if m["start"] == "continuation":
            raw["marks"].update(previousReady=5, previousEnd=80)
            raw["trace"] = {"sameSocket": True}
    return raw


def test_all_invocations_and_stimuli_are_unique_and_executable():
    plan = list(actions(str(uuid4())))
    assert len(plan) == len({a["slot"] for a in plan}) == len({a["subject"] for a in plan}) == 2016
    for a in plan:
        m, env = a["metadata"], a["env"]
        assert env["PILOT_SLOT_" + env["LIVE_FIRST"]] == a["slot"]
        assert env["PILOT_NEW_SUBJECT"] == a["subject"]
        assert env["LATENCY_ARM"] == m["version"]
        assert env["LIVE_VERSION"] == {"A":"base","D":"candidate"}[m["version"]]
        if m["kind"] == "feedback":
            assert a["argv"][-1].endswith("live-measure.ts")
            assert env["PILOT_CASE"] == m["case"] and env["PILOT_SINGLE"] == "1"
        else:
            assert a["argv"][-1].endswith("live-dialogue.ts")
            if m.get("phase"):
                assert env["LIVE_PHASE"] == m["phase"]
                assert (env.get("PILOT_BUTTON") == "1") == (m["action"] == "button")
            else:
                assert env["LATENCY_START"] == m["start"]
        decoded = decode_action(a, json.dumps(browser(a)), "ready")
        assert decoded["outcome"] == "ok" and decoded["semanticState"] == "ready"


def test_started_unknown_never_replayed_and_invalid_prefix_rejected():
    run = str(uuid4())
    plan = list(actions(run))
    first = plan[0]
    assert next_action(run, [])["slot"] == first["slot"]
    entries = [dict(slot=first["slot"], stdout=json.dumps(browser(first)), semanticState="ready")]
    assert next_action(run, entries)["slot"] == plan[1]["slot"]
    entries.append(dict(slot=plan[1]["slot"], stdout=None))
    assert next_action(run, entries) is None
    _, rows = decode_journal(run, entries)
    assert rows[1]["outcome"] == "unknown"
    with pytest.raises(ValueError, match="prefix"):
        decode_journal(run, [entries[0], entries[0]])
    with pytest.raises(ValueError, match="prefix"):
        decode_journal(run, [entries[1]])


def test_browser_identity_and_no_invented_evidence():
    a = next(actions(str(uuid4())))
    raw = browser(a)
    raw["scenario"] = "wrong"
    with pytest.raises(ValueError, match="stimulus"):
        decode_action(a, json.dumps(raw))
    raw = browser(a)
    raw["binding"]["slot"] = str(uuid4())
    with pytest.raises(ValueError, match="binding"):
        decode_action(a, json.dumps(raw))
    raw = browser(a)
    raw.pop("binding")
    assert decode_action(a, json.dumps(raw))["outcome"] == "unknown"
    raw = browser(a, "error")
    raw.pop("binding")
    raw["marks"] = {"submit":100}
    raw["httpFailure"] = 503
    result = decode_action(a, json.dumps(raw))
    assert result["outcome"] == "before_audio" and result["httpFailure"] == 503
    raw = browser(a)
    raw["marks"]["content"] = -1
    with pytest.raises(ValueError, match="timing"):
        decode_action(a, json.dumps(raw))


def test_report_uses_decoded_observations_and_keeps_missing_denominators():
    run = str(uuid4())
    plan = list(actions(run))
    a = plan[0]
    entries = [dict(slot=a["slot"], stdout=json.dumps(browser(a)), semanticState="ready")]
    report = journal_report(run, entries)
    assert report["planned"] == 2016 and report["received"] == 1
    assert report["checks"]["AT-01"] == "incomplete"
    assert report["checks"]["AT-02"] == "incomplete"


def test_decoder_preserves_absent_gaps_and_continuation_evidence():
    run = str(uuid4())
    a = next(a for a in actions(run) if a["metadata"].get("start") == "continuation")
    raw = browser(a)
    raw.pop("gaps")
    decoded = decode_action(a, json.dumps(raw), "ready")
    assert "gaps" not in decoded
    assert decoded["sameSocket"] is True
    assert decoded["marks"]["previousReady"] == 5
    assert decoded["marks"]["previousEnd"] == 80
    assert decoded["marks"]["inputReady"] == 20
