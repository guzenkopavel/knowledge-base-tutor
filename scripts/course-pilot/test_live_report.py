import json
import sqlite3
from uuid import uuid4

import pytest

from latency_pairs import schedule
from latency_report import cold_report, cost_from_ledger, decision, report


def fixture_rows(run):
    rows = []
    for slot in schedule(run):
        r = dict(slot, outcome="ok", fullCursor=True, semanticMatch=True,
                 semanticState="ready", memory="ready", acoustic="verified", gaps=[])
        if slot["kind"] == "feedback":
            marks = dict(speechEnd=100, review=120, submit=130, receipt=150,
                         verdict=180, screen=190, speak=195, sound=200, content=210, end=300)
        elif slot["kind"] == "interrupt":
            marks = dict(sound=100, interruptStart=200, detected=240,
                         stopCall=250, stopped=260, listen=270)
        else:
            marks = dict(openChat=10, inputReady=20, submit=100, reply=130, sound=200, content=210, end=300)
            if slot.get("start") == "continuation":
                marks.update(previousReady=5, previousEnd=80)
                r["sameSocket"] = True
        r["marks"] = marks
        rows.append(r)
    return rows


def test_full_schedule_and_gates():
    run = str(uuid4())
    rows = fixture_rows(run)
    out = report(run, rows)
    assert out["planned"] == out["received"] == 2016
    assert all(out["checks"][k] == "pass" for k in ("AT-01",))
    assert all(v == "pass" for k,v in out["checks"].items() if k.startswith(("C1/", "C2/", "C5/")))
    assert out["checks"]["AT-02"] == out["checks"]["AT-05"] == out["checks"]["AT-06"] == "incomplete"
    assert out["crossVoicePairedMs"]
    assert all(v["passes"] for v in out["C6"].values())
    assert decision("pass", "fail", "incomplete") == "fail"
    json.dumps(out, allow_nan=False)


def test_missing_invalid_duplicate_and_wrong_stimulus():
    run = str(uuid4())
    rows = fixture_rows(run)
    missing = next(r for r in rows if r["kind"] == "role")
    out = report(run, [r for r in rows if r is not missing])
    assert out["checks"]["AT-01"] == "incomplete"
    with pytest.raises(ValueError, match="duplicate"):
        report(run, rows + [rows[0]])
    with pytest.raises(ValueError, match="mismatch"):
        report(run, [dict(rows[0], lesson="wrong")])
    i = next(i for i,r in enumerate(rows) if r.get("phase"))
    rows[i]["marks"].pop("stopCall")
    out = report(run, rows)
    assert out["checks"]["AT-05"] == "incomplete"


def test_strict_gap_boundary_and_correctness():
    run = str(uuid4())
    rows = fixture_rows(run)
    group = [r for r in rows if r["kind"] == "role" and r["profile"] == "G" and r["version"] == "D"]
    for r in group[:2]:
        r["gaps"] = [251, 300]
    out = report(run, rows)
    c6 = out["C6"]["D/role/all/G"]
    assert c6["affected"] == 2 and c6["gapCount"] == 4 and c6["maxGapMs"] == 300
    assert not c6["passes"]
    group[0]["fullCursor"] = False
    assert report(run, rows)["checks"]["AT-01"] != "pass"


def test_negative_stop_delta_is_zero_not_unknown():
    run = str(uuid4())
    rows = fixture_rows(run)
    for r in rows:
        if r.get("phase") and r.get("action") == "speech":
            r["marks"].update(detected=280, stopped=260)
    out = report(run, rows)
    assert all(v == "pass" for k,v in out["checks"].items() if k.startswith("C5/"))
    assert out["groups"]["interrupt/G/early/speech"]["D"]["ms"]["signedStopDelta"]["p50"] == -20


def test_cost_receipts_and_unknown_are_not_charges(tmp_path):
    run = str(uuid4())
    rows = fixture_rows(run)
    gf = next(r for r in rows if r["profile"] == "G")
    xx = next(r for r in rows if r["profile"] == "X")
    ff = next(r for r in rows if r["profile"] == "F")
    dbpath = tmp_path / "test.sqlite"
    with sqlite3.connect(dbpath) as db:
        db.executescript("""
          CREATE TABLE dispatch(run,slot,ordinal,route,tariff,state,reserve,actual,bytes,status);
          CREATE TABLE router_receipt(run,slot,ordinal,nano);
          CREATE TABLE memory_receipt(run,slot,ordinal,nano);
          CREATE TABLE synthesis(run,slot,ordinal,characters);
        """)
        for r,tariff,status in ((gf,"g",200),(xx,"dec24-xai-15",200),(ff,"f",500)):
            db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,'unknown',2000,NULL,100,?)",
                       (run,r["slot"],1,r["profile"],tariff,status))
        db.execute("INSERT INTO router_receipt VALUES(?,?,1,123456)",(run,gf["slot"]))
        db.execute("INSERT INTO synthesis VALUES(?,?,1,50)",(run,xx["slot"]))
    result = cost_from_ledger(dbpath, run, rows, 0, 3)["byProfile"]
    assert result["G"]["confirmedNano"] == 123456
    assert result["X"]["boundNano"] == 1500000 and result["X"]["confirmedNano"] == 0
    assert result["F"]["unresolved"] == 1 and result["F"]["confirmedNano"] == 0


def test_cold_binding_is_separate():
    from latency_block import plan
    run = str(uuid4())
    slot = plan(run)[0]
    obs = dict(binding=dict(profile=slot["profile"],slot=slot["slot"]),
               version={"A":"base","D":"candidate"}[slot["arm"]], kind="personal",
               run=1, outcome="ok", fullCursor=True, semanticMatch=True,
               semanticState="ready", memory="ready", acoustic="verified",
               marks=dict(submit=100,reply=120,sound=150,content=160,end=200))
    out = cold_report(run,[dict(slot=slot["slot"],observation=obs)])
    assert out[slot["profile"]][slot["arm"]]["ms"] == 60
    bad = cold_report(run,[dict(slot=slot["slot"],observation=dict(obs,run=2))])
    assert bad[slot["profile"]][slot["arm"]]["outcome"] == "invalid_binding"
    refusal = dict(outcome="error", httpFailure=503, marks={"submit": 100})
    denied = cold_report(run,[dict(slot=slot["slot"],observation=refusal)])
    assert denied[slot["profile"]][slot["arm"]]["outcome"] == "before_audio"
    unknown = cold_report(run,[dict(slot=slot["slot"],observation=dict(obs,acoustic="unknown"))])
    assert unknown[slot["profile"]][slot["arm"]]["ms"] is None

def test_ledger_rejects_wrong_run_and_incomplete_window(tmp_path):
    run = str(uuid4())
    dbpath = tmp_path / "window.sqlite"
    with sqlite3.connect(dbpath) as db:
        db.execute("CREATE TABLE dispatch(run,slot,ordinal,route,tariff,state,reserve,actual,bytes,status)")
        db.execute("INSERT INTO dispatch VALUES(?,?,1,'G','g','unknown',1000,NULL,100,500)", (run,"slot"))
    with pytest.raises(ValueError, match="wrong ledger run"):
        cost_from_ledger(dbpath, str(uuid4()), [], 0, 1)
    with pytest.raises(ValueError, match="incomplete rowid"):
        cost_from_ledger(dbpath, run, [], 0, 2)
    with pytest.raises(ValueError, match="nonempty"):
        cost_from_ledger(dbpath, run, [], 1, 1)


def test_unknown_cursor_cannot_pass_continuity_or_feedback():
    run = str(uuid4())
    rows = fixture_rows(run)
    row = next(r for r in rows if r["kind"] == "feedback")
    row["fullCursor"] = False
    out = report(run, rows)
    key = "/".join((row["version"], "feedback", row["mode"], row["profile"]))
    assert out["C6"][key]["unknown"] == 1
    assert not out["C6"][key]["passes"]
    assert out["checks"]["AT-02"] == "incomplete"


def test_reconciliation_requires_matching_boundary_snapshots(tmp_path):
    run = str(uuid4())
    dbpath = tmp_path / "snapshots.sqlite"
    with sqlite3.connect(dbpath) as db:
        db.executescript("""
          CREATE TABLE dispatch(run,slot,ordinal,route,tariff,state,reserve,actual,bytes,status);
          CREATE TABLE router_receipt(run,slot,ordinal,nano);
          CREATE TABLE memory_receipt(run,slot,ordinal,nano);
          CREATE TABLE synthesis(run,slot,ordinal,characters);
          CREATE TABLE billing_window(seq,run,through_id,opening,closing,router_micro,xai_bound,key_tag);
        """)
        db.execute("INSERT INTO dispatch VALUES(?,?,1,'tutor','t','unknown',100,NULL,100,200)", (run,str(uuid4())))
        db.execute("INSERT INTO dispatch VALUES(?,?,1,'tutor','t','unknown',100,NULL,100,200)", (run,str(uuid4())))
        db.execute("INSERT INTO billing_window VALUES(1,?,0,1000,2000,1,0,'key')", (run,))
        db.execute("INSERT INTO billing_window VALUES(2,?,2,1000,5000,4,7,'key')", (run,))
    cost = cost_from_ledger(dbpath, run, [], 0, 2)
    assert cost["reconciliation"]["routerAccountDeltaMicroUsd"] == 3
    assert cost["reconciliation"]["xaiBoundDeltaMicroUsd"] == 7
    with sqlite3.connect(dbpath) as db:
        db.execute("UPDATE billing_window SET key_tag='other' WHERE seq=2")
    assert cost_from_ledger(dbpath, run, [], 0, 2)["reconciliation"] is None


@pytest.mark.parametrize("acoustic", [None, "unknown"])
def test_unverified_word_never_passes_warm_c4(acoustic):
    run = str(uuid4())
    rows = fixture_rows(run)
    row = next(r for r in rows if r["kind"] == "role" and r["version"] == "D")
    if acoustic is None:
        row.pop("acoustic")
    else:
        row["acoustic"] = acoustic
    assert "content" in row["marks"]
    out = report(run, rows)
    assert out["checks"]["AT-01"] == "incomplete"
    assert out["groups"]["role/" + row["profile"]]["D"]["timingValid"] == 35


@pytest.mark.parametrize("missing", ["screen", "content", "cursor"])
def test_missing_feedback_evidence_blocks_at02_even_with_35_pairs(missing):
    run = str(uuid4())
    rows = fixture_rows(run)
    row = next(r for r in rows if r["kind"] == "feedback" and r["version"] == "D")
    if missing == "cursor":
        row["fullCursor"] = False
    else:
        row["marks"].pop(missing)
    evidence = {"AT-02": {"passed": True, "artifactSha256": "a" * 64}}
    assert report(run, fixture_rows(run), evidence)["checks"]["AT-02"] == "pass"
    out = report(run, rows, evidence)
    assert out["checks"]["AT-02"] == "incomplete"


@pytest.mark.parametrize("missing", ["openChat", "inputReady", "previousReady", "previousEnd", "sameSocket"])
def test_chat_path_evidence_required_for_at02_and_c4(missing):
    run = str(uuid4())
    rows = fixture_rows(run)
    row = next(r for r in rows if r["kind"] == "role" and r["start"] == "continuation")
    evidence = {"AT-02": {"passed": True, "artifactSha256": "a" * 64}}
    assert report(run, rows, evidence)["checks"]["AT-02"] == "pass"
    if missing == "sameSocket":
        row.pop(missing)
    else:
        row["marks"].pop(missing)
    out = report(run, rows, evidence)
    assert out["checks"]["AT-02"] == "incomplete"
    assert out["checks"]["AT-01"] == "incomplete"


def test_first_needs_no_previous_turn_and_socket_may_precede_field():
    run = str(uuid4())
    rows = fixture_rows(run)
    out = report(run, rows)
    assert out["checks"]["AT-01"] == "pass"
    group = out["pathEvidence"]["groups"]["role/L/review/all/continuation"]
    assert group["openToInput"]["D"]["p50"] == 10
    assert group["previousToSubmit"]["D"]["p50"] == 20
    assert any("previousEnd" in x["marks"] for x in out["pathEvidence"]["timelines"])


def test_missing_gaps_is_unknown_continuity():
    run = str(uuid4())
    rows = fixture_rows(run)
    row = next(r for r in rows if r["kind"] == "role" and r["version"] == "D")
    row.pop("gaps")
    out = report(run, rows)
    key = "D/role/all/" + row["profile"]
    assert out["C6"][key]["unknown"] == 1
    assert not out["C6"][key]["passes"]
