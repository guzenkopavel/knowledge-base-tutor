"""Offline operator contract for a one-shot browser pilot. No live CLI."""
import hashlib
import json
from uuid import UUID

from latency_voice_binding import allocation

ROUTES = ("G","X","F","tutor","grader","memory")


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def register(run, tariffs, baseline, ceiling=10_000_000, *, campaign=None, nominal=None, predecessor=None, source=None, source_approval=None):
    UUID(run)
    if set(tariffs) != set(ROUTES) or any(type(v) is not int or v < 0 for v in tariffs.values()):
        raise ValueError("invalid tariff snapshot")
    if ceiling != 10_000_000: raise ValueError("global ceiling changed")
    plan=allocation(run)
    plan["voiceCaps"]={a:{p:dict(requests=3,microUsd=3*tariffs[p]) for p in "GXF"} for a in "AD"}
    # Proposed dispatch allowances, not estimates of all possible model work.
    # Unexpected work must be rejected by the existing PilotLedger.
    plan["armUpper"]=dict(G=3,X=3,F=3,tutor=38,grader=2,memory=128)
    if campaign is not None:
        from latency_voice2 import campaign_name, PREVIOUS
        if campaign_name(campaign)=="voice-memory2":
            if predecessor!=PREVIOUS: raise ValueError("Invalid new campaign provenance")
        elif campaign=="voice-memory3":
            from latency_voice3 import SECOND
            if predecessor!={"voice-memory1":PREVIOUS,"voice-memory2":SECOND}:
                raise ValueError("Invalid third campaign provenance")
        elif campaign=="voice-memory4":
            from latency_voice3 import SECOND
            from latency_voice4 import THIRD
            if predecessor!={"voice-memory1":PREVIOUS,"voice-memory2":SECOND,"voice-memory3":THIRD}:
                raise ValueError("Invalid fourth campaign provenance")
        elif campaign=="voice-memory5":
            from latency_voice5 import pinned_lineage, valid_sha
            if predecessor!=pinned_lineage() or not valid_sha(source_approval) or not isinstance(source,dict):
                raise ValueError("Invalid fifth campaign provenance")
        else:
            raise ValueError("Invalid new campaign provenance")
        if not isinstance(nominal,dict) or set(nominal)!=set(ROUTES) or any(type(n) is not int or n<0 for n in nominal.values()):
            raise ValueError("Invalid nominal cost basis")
        # UUID5 allocation uses the fresh registration UUID as namespace.
        plan.update(campaign=campaign,nominal=nominal,predecessor=predecessor)
        # Initial cafe prepareTask, cafe assessment and hotel prepareTask,
        # allowing two grader dispatches per operation.
        plan["armUpper"]["grader"]=6
        if campaign=="voice-memory5":
            from latency_voice5 import scenario_contract, genesis, selected_source
            from latency_block import LL
            if source!=selected_source(source_approval,LL):
                raise ValueError("Source approval changed")
            plan["armUpper"]["grader"]=6
            plan["scenario"]=scenario_contract()
            plan.update(source=source,sourceApproval=source_approval)
            plan["genesis"]=genesis(source,predecessor,baseline,nominal,plan["scenario"],source_approval)
        if campaign=="voice-memory4":
            from latency_voice4 import scenario_contract
            plan["scenario"]=scenario_contract()
    plan["upper"]={k:2*v for k,v in plan["armUpper"].items()}
    plan["tariffs"]=tariffs
    plan["baseline"]=baseline
    plan["total"]=ceiling
    plan["sha"]=digest(plan)
    return plan


def verify(plan):
    p=dict(plan); sha=p.pop("sha")
    extras={k:p.get(k) for k in ("campaign","nominal","predecessor")}
    if p.get("campaign")=="voice-memory5":
        extras.update(source=p.get("source"),source_approval=p.get("sourceApproval"))
    if sha != digest(p) or register(p["run"],p["tariffs"],p["baseline"],p["total"],**extras) != plan:
        raise ValueError("registration changed")


def execute(plan, ops, arm):
    """Run exactly one approved arm. A fresh operator approval is required for D."""
    verify(plan)
    if arm not in ("A","D"): raise ValueError("Invalid arm")
    with ops.operator_lock():
        ops.verify_approval(plan)
        ops.assert_stopped()
        ops.assert_background_terminal()
        cfg=ops.authorize_caps(plan["upper"],plan["tariffs"],plan["total"])
        ops.claim_run(plan["sha"],cfg)
        row=next(r for r in plan["slots"] if r["arm"]==arm)
        try:
            ops.claim_arm(arm,row["slot"])
            try:
                ops.start(arm,cfg)
                ops.register_account(row)
                raw=ops.browser(arm,row,plan["voices"][arm]["slots"],plan["voiceCaps"][arm])
                evidence=ops.verify_browser(raw)
                ops.wait_course_drain(row["subject"])
                background=ops.wait_background(row["subject"])
                result=dict(arm=arm,evidence=evidence,background=background)
            finally:
                drain_error=None
                try: ops.drain_all()
                except BaseException as exc: drain_error=exc
                ops.stop()
                ops.assert_stopped()
                ops.reconcile()
                ops.assert_reconciled_and_within_caps(cfg)
                if drain_error is not None: raise drain_error
                ops.assert_background_terminal()
            ops.finish_arm(plan["sha"],result)
            return result
        except BaseException:
            ops.quarantine(plan["sha"])
            raise
