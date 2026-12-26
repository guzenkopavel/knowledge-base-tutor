"""Offline checks for the one-shot comparison and passive observations."""
import json
import runpy
from pathlib import Path
from uuid import uuid4

import pytest
import sys
from types import SimpleNamespace

import latency_compare as c


def test_plan_balanced_and_unique():
    rows = c.slots(str(uuid4()))
    assert len(rows) == 12
    assert len({r["slot"] for r in rows}) == len({r["subject"] for r in rows}) == 12
    for kind in ("personal", "role"):
        for profile in "GFX":
            assert {r["arm"] for r in rows if r["kind"] == kind and r["profile"] == profile} == {"A", "D"}
    assert ["".join(r["arm"] for r in rows[i:i+2]) for i in range(0,12,2)] == ["AD","DA"] * 3
    assert all(r["phase"] == ("setup_then_first" if r["kind"] == "personal" else "first") for r in rows)


def test_budget_preserves_billing_identity_and_free_f(monkeypatch, tmp_path):
    monkeypatch.setattr(c.d, "validate_billing_run", lambda run, path: None)
    old = {"run": str(uuid4()), "total": 10_000_000, "requests": 10000,
           "profiles": {k: {"perRequest": v} for k, v in {"G":120000,"F":0,"X":15360}.items()},
           **{k: {"perRequest": 22000} for k in ("memory","tutor","grader")}}
    cfg = c.config(c.BASELINE, old, tmp_path/"ledger")
    assert cfg["run"] == old["run"]
    assert cfg["profiles"]["F"]["microUsd"] == 0
    assert sum(c.EXTRA[k] * ({"G":120000,"F":0,"X":15360,"memory":22000,"tutor":22000}.get(k,0))
               for k in c.EXTRA) == 5_821_440
    with pytest.raises(ValueError):
        c.config(dict(c.BASELINE, spent=0), old, tmp_path/"ledger")


def test_dispatch_checks():
    row = dict(slot="slot", profile="G", kind="personal")
    voice = (10, "run", "slot", 0, "G", "unknown", 120000)
    good = {"status":200, "outcome":"ok", "samples":100}
    assert c.verify_delta([voice], row, "run", good, True) == {"G":1}
    for bad in ([], [voice,voice], [(10,"run","slot",1,"G","unknown",120000)],
                [(10,"other","slot",0,"G","unknown",120000)],
                [(10,"run","slot",0,"X","unknown",15360)]):
        with pytest.raises(ValueError):
            c.verify_delta(bad, row, "run", good, True)
    for bad in ({}, dict(good,status=404), dict(good,outcome="cancelled"), dict(good,samples=0)):
        with pytest.raises(ValueError):
            c.verify_delta([voice], row, "run", bad, True)


def test_unknown_acoustics_and_role_404_are_not_proven():
    row = dict(slot="slot",profile="G",kind="role")
    data = dict(outcome="lost",fullCursor=True,semanticMatch=True,memory="ready",
                scenario="cafe-role",binding={"profile":"G","slot":"slot"},acoustic="unknown",
                marks={"submit":1,"sound":2,"end":3})
    assert c.can_continue(data,"unavailable",row,{"404":1})
    assert not c.proven(data,"unavailable",row)
    assert not c.can_continue(data,"unavailable",row,{"500":1})
    assert not c.can_continue(dict(data,fullCursor=False),"unavailable",row,{"404":1})
    assert not c.can_continue(data,"unavailable",dict(row,kind="personal"),{"404":1})
    data.update(outcome="ok",acoustic="verified",marks={"content":123})
    assert c.proven(data,"empty",row)


def test_observation_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(c,"BASE",tmp_path)
    (tmp_path/"hindsight-status").write_text("10 404\n20 200\n")
    (tmp_path/"embedding-timings").write_text("10 123\n20 456\n")
    assert c.statuses(0) == {"404":1,"200":1}
    assert c.embedding_ms(7) == [456]
    (tmp_path/"hindsight-status").write_text("sensitive path\n")
    with pytest.raises(ValueError):
        c.statuses(0)


def test_hook_preserves_response_arguments_and_exceptions(monkeypatch, tmp_path):
    output = tmp_path/"status"
    output.touch(mode=0o600)
    monkeypatch.setenv("COURSES_HINDSIGHT_OBSERVE_FILE", str(output))
    sentinel = object()
    calls = []
    class Session:
        def send(self, *args, **kwargs):
            raise AssertionError("unpatched")
    fake_requests = SimpleNamespace(sessions=SimpleNamespace(Session=Session))
    monkeypatch.setitem(sys.modules, "requests", fake_requests)
    class Response:
        status_code = 404
    response = Response()
    def send(self, request, **kwargs):
        calls.append((request,kwargs))
        if request == "error":
            raise OSError("offline")
        return response
    monkeypatch.setattr(Session,"send",send)
    hook = Path(__file__).parent/"hindsight_observer/sitecustomize.py"
    try:
        runpy.run_path(str(hook))
        req = SimpleNamespace(method="POST", url="http://127.0.0.1:19941/v1/default/banks/private/memories/recall", body="secret")
        assert Session.send(sentinel,req,timeout=2) is response
        assert calls == [(req,{"timeout":2})]
        assert output.read_text().split()[1] == "404"
        assert "private" not in output.read_text() and "secret" not in output.read_text()
        with pytest.raises(OSError):
            Session.send(sentinel,"error")
    finally:
        monkeypatch.setattr(Session,"send",send)


def test_real_external_grant_is_single_owner(monkeypatch):
    from services.courses.interaction.delivery import external_grant
    owner = ("a", "demo", str(uuid4()))
    monkeypatch.setenv("COURSES_TTS_PILOT", "synthetic")
    monkeypatch.setenv("COURSES_TTS_SUBJECTS", json.dumps([owner]))
    for purpose in ("personal", "role"):
        assert external_grant(owner,purpose)["externalTts"]["allowed"] is True
        for other in (("b",*owner[1:]),(owner[0],"other",owner[2]),(*owner[:2],"other")):
            assert external_grant(other,purpose)["externalTts"]["allowed"] is False
    assert external_grant(owner,"unknown") == {}
    monkeypatch.delenv("COURSES_TTS_SUBJECTS")
    assert external_grant(owner,"personal")["externalTts"]["allowed"] is False


def test_resume_rejects_changed_original_plan(monkeypatch, tmp_path):
    original = tmp_path/"original"
    original.mkdir()
    run = str(uuid4())
    (original/"plan.json").write_text(json.dumps({"run":run,"slots":c.slots(run)[:-1]}))
    monkeypatch.setattr(c,"ORIGINAL",original)
    monkeypatch.setattr(c,"file_hash",lambda _: "not-the-approved-seal")
    with pytest.raises(ValueError,match="Original plan"):
        c.original_failure()


def test_resume_requires_exact_remaining_slots(monkeypatch, tmp_path):
    original = tmp_path/"original"
    base = tmp_path/"resume"
    original.mkdir()
    base.mkdir()
    run = str(uuid4())
    plan = dict(run=run,slots=c.slots(run))
    snap = {"last":10}
    binding = {"seal":"original"}
    monkeypatch.setattr(c,"BASE",base)
    monkeypatch.setattr(c,"ORIGINAL",original)
    monkeypatch.setattr(c,"original_failure",lambda: (plan,plan["slots"][0],{}))
    monkeypatch.setattr(c,"resume_binding",lambda: binding)
    monkeypatch.setattr(c,"ledger",lambda: snap)
    (base/"resume-plan.json").write_text(json.dumps(dict(run=run,baseline=snap,
          slots=plan["slots"],predecessor=binding)))
    with pytest.raises(ValueError,match="Continuation drift"):
        c.check_resume_plan()
