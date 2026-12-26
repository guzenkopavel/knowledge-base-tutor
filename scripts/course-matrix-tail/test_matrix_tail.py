"""Offline Matrix3 protocol tests. No service, network or billing database."""
import copy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"course-pilot"))
import matrix_tail as t
from coordinator import digest, GlobalStop
from ordered_coordinator import register_ordered
from matrix_provision import TailProvision, load_tail_completed, source_hashes
from ledger_controller import write_private_once
from latency_matrix import VERSIONS

RUN="00000000-0000-4000-8000-000000000001"
BILL="00000000-0000-4000-8000-000000000002"
ID="00000000-0000-4000-8000-000000000003"
OLD="00000000-0000-4000-8000-000000000004"


@pytest.fixture(scope="module")
def sample():
    with pytest.MonkeyPatch.context() as mp:
        parent_id=dict(run=OLD,planSha="1"*64,slotsSha="2"*64,registrationSha="3"*64)
        plan=register_ordered(RUN,t.TARIFFS,6500000,24,parent=parent_id)
        from latency_matrix import actions
        by={r["slot"]:r for r in actions(RUN)}
        order=[s for b in plan["blocks"] for st in b["stages"] for s in st["slots"]]
        mp.setattr(t,"PARENT_PLAN",plan["sha"])
        baseline=dict(counts=dict.fromkeys(t.ROUTES,10000),spent=2456572,through=8420,last=8420)
        opening=dict(baseline,run=BILL,routeSpent=dict.fromkeys(t.ROUTES,1000000))
        mp.setattr(t,"W82_SHA",digest(baseline))
        mp.setattr(t,"W82_FULL_SHA",digest(opening))
        parent=dict(planSha=plan["sha"],billingRun=BILL,consumed=order[:3])
        sources={k:"4"*64 for k in t.REVIEW_REQUIRED}
        review=dict(schema=1,reviewer="Astra",verdict="approved",parentTree=t.D2_TREE,
                    d3Tree="5"*64,parityTree=t.A_TREE,sources=sources)
        candidate=t.review_binding(review,digest(review),actual_tree="5"*64,
                                   actual_parity=t.A_TREE,actual_sources=sources)
        policy=lambda r: dict(perRequest=t.TARIFFS[r],maxBytes=1024,
                              tariff="dec24-xai-15" if r=="X" else "test")
        pilot=dict(run=BILL,total=t.TOTAL,googleRoute="google-vertex/global",fishVoice="voice",
                   profiles={r:policy(r) for r in ("G","X","F")},
                   **{r:policy(r) for r in ("tutor","grader","memory")})
        evidence=dict(tariffs=t.TARIFFS,freeApproved=True,googleRoute=pilot["googleRoute"],
                      fishVoice=pilot["fishVoice"],routes={})
        for r in t.ROUTES:
            pol=pilot["profiles"][r] if r in ("G","X","F") else pilot[r]
            evidence["routes"][r]={k:pol[k] for k in ("perRequest","maxBytes","tariff")}
        limits={r:dict(requests=1000000,microUsd=1000000000000) for r in t.ROUTES}
        registration=dict(limits=limits)
        data=(parent,plan,by,order,baseline,registration,pilot,evidence)
        provision=TailProvision(data,candidate,pilot,limits)
        tail=provision.plan_for(ID,opening)
        runtime=dict(deepTutor="d"*64,deepRuntime="e"*64,operatorSha="6"*64,asr="turbo",asrAttestationSha="7"*64,
                     routerPath="/offline/router",routerSha="8"*64,sourceHashes=sources,
                     sourceTree="5"*64,parityTree=t.A_TREE,manifestFiles={},runtimeReadySha="9"*64,
                     runtimeFiles={},tariffEvidenceSha="a"*64,parityWeb="b"*64,candidateWeb="c"*64)
        yield provision,tail,opening,runtime,review


def test_coverage_and_opening(sample):
    p,tail,opening,runtime,review=sample
    p.verify(tail)
    assert len(tail["blocks"])==451
    slots=[s for b in tail["blocks"] for s in b["slots"]]
    assert slots==p.order[3:] and len(set(slots))==2013
    assert tail["blocks"][0]["partialPair"] and tail["blocks"][0]["holdMicro"]==396000
    assert tail["blocks"][1]["holdMicro"]==2712000
    assert tail["billingRun"]==BILL and tail["billingRun"]!=p.plan["run"]
    assert not set(slots)&set(p.order[:3])


@pytest.mark.parametrize("mutation",["slot","order","cost","candidate","opening","billing","denominator"])
def test_rehashed_tampering(sample,mutation):
    p,tail,opening,runtime,review=sample
    changed=copy.deepcopy(tail)
    if mutation=="slot": changed["blocks"][0]["slots"][0]=p.order[0]
    elif mutation=="order": changed["blocks"][1]["slots"].reverse()
    elif mutation=="cost": changed["blocks"][1]["holdMicro"]-=1
    elif mutation=="candidate": changed["candidate"]["d3Tree"]=t.D2_TREE
    elif mutation=="opening": changed["opening"]["routeSpent"]["X"]-=1
    elif mutation=="billing": changed["billingRun"]=RUN
    else: changed["denominator"]=2013
    changed["sha"]=digest({k:v for k,v in changed.items() if k!="sha"})
    with pytest.raises(ValueError): p.verify(changed)


def test_seal_and_claim(sample):
    p,tail,opening,runtime,review=sample
    seal=p.seal(tail,0,opening,[],runtime=runtime)
    claim=t.block_claim(tail,seal)
    assert t.verify_claim(tail,seal,digest(seal),claim,p.by,0,0,"A")==tail["blocks"][0]["slots"]
    with pytest.raises(ValueError): t.verify_claim(tail,seal,"0"*64,claim,p.by,0,0,"A")
    with pytest.raises(ValueError): t.verify_claim(tail,seal,digest(seal),claim,p.by,0,0,"D")
    bad=copy.deepcopy(runtime); bad["sourceTree"]=t.D2_TREE
    with pytest.raises(ValueError): p.seal(tail,0,opening,[],runtime=bad)
    bad=copy.deepcopy(opening); bad["routeSpent"]["X"]-=1
    with pytest.raises((ValueError,GlobalStop)): p.seal(tail,0,bad,[],runtime=runtime)


def test_real_source_set_contains_review_contract():
    from latency_block import ROOT
    assert t.REVIEW_REQUIRED<=set(source_hashes(ROOT,"matrix3"))


def test_failed_parent_requires_exact_zero_slot_boundary(sample,tmp_path,monkeypatch):
    from matrix_provision import load_failed_tail_parent
    p,tail,opening,runtime,review=sample
    ll=tmp_path.resolve(); base=ll/"matrix3"; base.mkdir(mode=0o700)
    (base/"results").mkdir(mode=0o700)
    registration=p.manifest(tail)
    seal=p.seal(tail,0,opening,[],runtime=runtime)
    claim=t.block_claim(tail,seal)
    ready=dict(test="ready")
    for name,value in (("plan.json",tail),("matrix-manifest.json",registration),
            ("approval-0.json",seal),("block-0.start",claim),("runtime-manifest.json",runtime),
            ("runtime-ready.json",ready),("source-review.json",review)):
        write_private_once(base/name,value)
    pin=dict(idSha=digest(tail["id"]),planSha=tail["sha"],planFileSha=digest(tail),registrationSha=digest(registration),
        approvalSha=digest(seal),claimSha=digest(claim),runtimeSha=digest(runtime),
        runtimeReadySha=digest(ready),reviewSha=digest(review),openingSha=digest(opening),
        consumedSlots=[])
    monkeypatch.setattr(t,"R1_FAILED_PARENT",pin)
    assert load_failed_tail_parent(ll)==pin
    for path in (base/"results"/"unexpected.start",base/"block-0.done",
                 base/"block-0.stop.json",base/"block-1.start",base/"approval-1.json"):
        write_private_once(path,{})
        with pytest.raises((ValueError,GlobalStop)): load_failed_tail_parent(ll)
        path.unlink()
    assert load_failed_tail_parent(ll)==pin
    assert not (ll/"matrix3-r1").exists()


def test_r1_is_separately_bound_to_failed_parent(sample):
    p,legacy,opening,runtime,_=sample
    tail=p.plan_for(ID,opening,generation="r1",failed_parent=t.R1_FAILED_PARENT)
    assert tail["blocks"]==legacy["blocks"] and tail["sha"]!=legacy["sha"]
    assert p.manifest(tail)["failedParentSha"]==digest(t.R1_FAILED_PARENT)
    seal=p.seal(tail,0,opening,[],runtime=runtime)
    claim=t.block_claim(tail,seal)
    assert claim["generation"]==seal["generation"]=="r1"
    t.verify_claim(tail,seal,digest(seal),claim,p.by,0,0,"A")
    bad=copy.deepcopy(claim); del bad["generation"]
    with pytest.raises(ValueError): t.verify_claim(tail,seal,digest(seal),bad,p.by,0,0,"A")
    with pytest.raises(ValueError): p.plan_for(ID,opening,generation="r1",failed_parent={})
    with pytest.raises(ValueError): t.generation_base(Path("/private"),"matrix3")


def test_failure_evidence_never_contains_exception_text(sample,tmp_path):
    import matrix_tail_operator as op
    p,legacy,opening,runtime,_=sample
    tail=p.plan_for(ID,opening,generation="r1",failed_parent=t.R1_FAILED_PARENT)
    seal=p.seal(tail,0,opening,[],runtime=runtime)
    base=tmp_path.resolve(); base.chmod(0o700)
    write_private_once(base/"block-0.start",t.block_claim(tail,seal))
    class Life:
        block=0
        approval=digest(seal)
        manifest=seal
        failure_stage="ipam_preflight"
    controller=type("Controller",(),dict(lifecycle=Life(),plan=tail,folder=base))()
    bridge=op.TailBridge(controller)
    bridge.record_failure("start",ValueError("unclaimed"))
    assert not (base/"block-0.failure.json").exists()
    bridge.claimed=True
    bridge.record_failure("start",ValueError("private diagnostic"))
    bridge.record_failure("stop",RuntimeError("another private diagnostic"))
    primary=json.loads((base/"block-0.failure.json").read_text())
    assert primary["stage"]=="start" and primary["detailStage"]=="ipam_preflight"
    assert primary["errorType"]=="ValueError" and "private" not in json.dumps(primary)
    assert (base/"block-0.stop-failure.json").is_file()


def test_review_must_be_independent_and_distinct(sample):
    p,tail,opening,runtime,review=sample
    kw=dict(actual_tree=review["d3Tree"],actual_parity=t.A_TREE,actual_sources=review["sources"])
    with pytest.raises(ValueError): t.review_binding(review,"0"*64,**kw)
    changed=dict(review,d3Tree=t.D2_TREE)
    with pytest.raises(ValueError): t.review_binding(changed,digest(changed),
        actual_tree=t.D2_TREE,actual_parity=t.A_TREE,actual_sources=review["sources"])


def test_receipt_chain_and_missing_evidence(sample,tmp_path):
    p,tail,opening,runtime,review=sample
    base=tmp_path.resolve(); base.chmod(0o700)
    results=base/"results"; results.mkdir(mode=0o700)
    seal=p.seal(tail,0,opening,[],runtime=runtime)
    write_private_once(base/"approval-0.json",seal)
    write_private_once(base/"block-0.start",t.block_claim(tail,seal))
    slot=tail["blocks"][0]["slots"][0]; row=p.by[slot]; m=row["metadata"]
    raw=dict(version=VERSIONS[m["version"]],engine=m["engine"],mode=m["mode"],kind=m["kind"],
             run=m["run"],scenario=m["scenario"],start=m["start"],outcome="ok",
             binding=dict(profile=m["profile"],slot=slot),marks={})
    result=dict(slot=slot,stdout=json.dumps(raw),semanticState="unavailable",bindingVerified=True)
    write_private_once(results/(slot+".start"),dict(planSha=tail["sha"],approvalSha=digest(seal),
                                                    slot=slot,subject=row["subject"]))
    write_private_once(results/(slot+".json"),result)
    delta=dict.fromkeys(t.ROUTES,0); delta.update(memory=1,tutor=1)
    after=copy.deepcopy(opening)
    after["through"]+=2; after["last"]+=2; after["spent"]+=44000
    for k,n in delta.items():
        after["counts"][k]+=n; after["routeSpent"][k]+=n*t.TARIFFS[k]
    accounting={k:after[k] for k in ("spent","through","last")}
    accounting["counts"]=after["counts"]
    post=copy.deepcopy(accounting)
    accounting["through"]=opening["through"]
    accounting["spent"]+=1000  # provisional reservation later settles downward
    write_private_once(results/(slot+".accounting.json"),accounting)
    write_private_once(results/(slot+".classification.json"),dict(safety="clear",
        evidence="dialogue_unproven",browserOutcome="ok"))
    import hashlib
    file_sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
    receipt=dict(schema=3,planSha=tail["sha"],approvalSha=digest(seal),slot=slot,
        subject=row["subject"],arm=m["version"],dispatchDelta=delta,
        afterAction=post,resultSha=file_sha(results/(slot+".json")),
        accountingSha=file_sha(results/(slot+".accounting.json")),
        classificationSha=file_sha(results/(slot+".classification.json")))
    write_private_once(results/(slot+".receipt.json"),receipt)
    stop=dict(schema=3,planSha=tail["sha"],approvalSha=digest(seal),index=0,
              processes="stopped",ports="released",containers="stopped",postgres="stopped",
              pending=0,snapshotSha=digest(after))
    write_private_once(base/"block-0.stop.json",stop)
    write_private_once(base/"block-0.done",dict(schema=3,planSha=tail["sha"],approvalSha=digest(seal),
        index=0,slots=[slot],status="reconciled",snapshot=after,receiptsSha=digest([digest(receipt)]),
        stopSha=digest(stop)))
    completed=load_tail_completed(base,tail,p,runtime,1)
    assert p.seal(tail,1,after,completed,runtime=runtime)["block"]==1
    with pytest.raises((ValueError,GlobalStop,FileNotFoundError)): load_tail_completed(base,tail,p,runtime,2)
    (results/(slot+".accounting.json")).write_text("{}")
    with pytest.raises((ValueError,GlobalStop)): load_tail_completed(base,tail,p,runtime,1)


def test_stage_guard_offline(sample,tmp_path,monkeypatch):
    import latency_matrix_guard as guard
    p,tail,opening,runtime,review=sample
    base=tmp_path.resolve(); base.chmod(0o700)
    (base/"results").mkdir(mode=0o700)
    seal=p.seal(tail,0,opening,[],runtime=runtime)
    claim=t.block_claim(tail,seal)
    write_private_once(base/"approval-0.json",seal)
    write_private_once(base/"block-0.start",claim)
    write_private_once(base/"runtime-manifest.json",runtime)
    monkeypatch.setattr(guard,"read_tail_scope",lambda directory:(tail,p.by))
    rows=guard.tail_stage_scope(base,0,0,"A",approval=digest(seal))
    assert [r["slot"] for r in rows]==tail["blocks"][0]["slots"]
    row=rows[0]
    start=dict(planSha=tail["sha"],approvalSha=digest(seal),slot=row["slot"],subject=row["subject"])
    assert t.verify_slot(tail,seal,digest(seal),claim,p.by,0,0,"A",row["slot"],row["subject"],start)==row
    with pytest.raises(ValueError):
        t.verify_slot(tail,seal,digest(seal),claim,p.by,0,0,"A",row["slot"],OLD,start)
    with pytest.raises(ValueError): guard.tail_stage_scope(base,0,0,"D",approval=digest(seal))
    with pytest.raises(ValueError): guard.tail_stage_scope(base,-1,0,"A",approval=digest(seal))


def test_one_block_executor_never_retries(sample):
    from ordered_coordinator import execute_tail_block
    p,tail,opening,runtime,review=sample
    class Ops:
        def __init__(self,fail=False): self.calls=[]; self.fail=fail
        def verify_session(self,plan,index):
            p.verify(plan); self.calls.append("verify"); return p.by
        def authorize_tail(self,index):
            p.seal(tail,index,opening,[],runtime=runtime); self.calls.append("authorize")
        def begin_tail(self,index): self.calls.append("claim")
        def start(self,arm,index,stage,slots): self.calls.append("start"); return {}
        def execute(self,action,env):
            self.calls.append("execute")
            if self.fail: raise ValueError("synthetic failure")
            m=action["metadata"]
            raw=dict(version=VERSIONS[m["version"]],engine=m["engine"],mode=m["mode"],
                kind=m["kind"],run=m["run"],scenario=m["scenario"],start=m.get("start"),
                outcome="ok",binding=dict(profile=m["profile"],slot=m["slot"]),marks={})
            return dict(slot=action["slot"],stdout=json.dumps(raw),semanticState="unavailable",
                        bindingVerified=True,dispatchDelta=dict.fromkeys(t.ROUTES,0))
        def classify(self,action,decoded): return "continue"
        def record_tail(self,action,entry): self.calls.append("receipt")
        def stop(self): self.calls.append("stop")
        def drain_and_reconcile(self): self.calls.append("reconcile")
        def finish_tail(self,index): self.calls.append("finish")
    ok=Ops(); execute_tail_block(tail,0,ok)
    assert ok.calls==["verify","authorize","claim","start","execute","receipt","stop","reconcile","finish"]
    failed=Ops(True)
    with pytest.raises(ValueError): execute_tail_block(tail,0,failed)
    assert failed.calls==["verify","authorize","claim","start","execute","stop","reconcile"]


def test_bridge_controller_end_to_end(sample,tmp_path,monkeypatch):
    import matrix_tail_operator as op
    import ledger_controller as lc
    import matrix_runner as runner
    from ordered_coordinator import execute_tail_block
    p,tail,opening,runtime,review=sample
    tail=p.plan_for(ID,opening,generation="r1",failed_parent=t.R1_FAILED_PARENT)
    monkeypatch.setenv("COURSES_MATRIX3_GENERATION","r1")
    monkeypatch.setattr(op,"load_failed_tail_parent",lambda *args:t.R1_FAILED_PARENT)
    import matrix_lifecycle as lifecycle
    monkeypatch.setattr(lifecycle,"verify_docker_subnet",lambda:None)
    base=tmp_path.resolve(); base.chmod(0o700)
    (base/"results").mkdir(mode=0o700)
    ledger_path=base/"shared"; ledger_path.write_text("offline")
    (base/"cost.sqlite").symlink_to(ledger_path)
    current=copy.deepcopy(opening)
    monkeypatch.setattr(op,"BASE",base)
    monkeypatch.setattr(op,"snapshot",lambda *args:copy.deepcopy(current))
    monkeypatch.setattr(lc,"snapshot",lambda *args:copy.deepcopy(current))
    monkeypatch.setattr(op,"ledger",lambda *args:dict(counts=dict(current["counts"]),spent=current["spent"],
                                                    through=current["through"],last=current["last"]))
    seal=p.seal(tail,0,opening,[],runtime=runtime)
    class Life:
        block=0
        approval=digest(seal)
        manifest=seal
        def __init__(self): self.runtime=runtime; self.events=[]
        def verify_session(self,sha,tariffs,limits,path,base_sha):
            assert sha==tail["sha"] and p.seal(tail,0,current,[],runtime=runtime)==seal
        def assert_stopped(self): pass
        def assert_background_terminal(self): pass
        def start(self,arm,index,stage,slots): self.events.append("start"); return {}
        def assert_active_owner(self,arm): pass
        def after_action(self,action): pass
        def provision(self,action): raise AssertionError("no real setup")
        def classify(self,action,decoded):
            write_private_once(base/"results"/(action["slot"]+".classification.json"),
                dict(safety="clear",evidence="dialogue_unproven",browserOutcome=decoded["browserOutcome"]))
            return "continue"
        def stop(self): self.events.append("stop")
        def drain_and_reconcile(self):
            self.events.append("drain")
            write_private_once(base/"block-0.stop.json",dict(schema=3,planSha=tail["sha"],
                approvalSha=self.approval,index=0,processes="stopped",ports="released",
                containers="stopped",postgres="stopped",pending=0,snapshotSha=digest(current)))
    write_private_once(base/"approval-0.json",seal)
    life=Life()
    def fake_budget(folder,meta):
        return dict(counts=dict(current["counts"]),spent=current["spent"],
                    through=current["through"],last=current["last"])
    def fake_execute(folder,action,env,*,preflight,setup,plan_sha,approval_sha):
        preflight(folder,action["metadata"])
        slot=action["slot"]; m=action["metadata"]; dest=base/"results"
        write_private_once(dest/(slot+".start"),dict(planSha=plan_sha,approvalSha=approval_sha,
                                                   slot=slot,subject=action["subject"]))
        raw=dict(version=VERSIONS[m["version"]],engine=m["engine"],mode=m["mode"],kind=m["kind"],
                 run=m["run"],scenario=m["scenario"],start=m["start"],outcome="ok",
                 binding=dict(profile=m["profile"],slot=slot),marks={})
        stdout=json.dumps(raw)
        write_private_once(dest/(slot+".json"),dict(slot=slot,stdout=stdout,
                                                   semanticState="unavailable",bindingVerified=True))
        current["counts"]["memory"]+=1; current["counts"]["tutor"]+=1
        current["routeSpent"]["memory"]+=22000; current["routeSpent"]["tutor"]+=22000
        current["spent"]+=44000; current["through"]+=2; current["last"]+=2
        write_private_once(dest/(slot+".accounting.json"),dict(counts=current["counts"],
            spent=current["spent"],through=current["through"],last=current["last"]))
        return stdout
    monkeypatch.setattr(runner,"budget_check",fake_budget)
    monkeypatch.setattr(runner,"execute_tail_action",fake_execute)
    controller=op.TailController(base,ledger_path,tail,p.pilot,p.limits,life,p)
    execute_tail_block(tail,0,op.TailBridge(controller))
    assert life.events==["start","stop","drain"]
    assert len(load_tail_completed(base,tail,p,runtime,1))==1
    with pytest.raises((ValueError,GlobalStop,FileExistsError)):
        execute_tail_block(tail,0,op.TailBridge(controller))


def test_real_runtime_verifier_with_local_fixtures(sample,tmp_path,monkeypatch):
    import hashlib
    import matrix_lifecycle as life
    import matrix_provision as provision
    import ledger_controller as lc
    from latency_block import tree_hash
    _,tail,opening,_,_=sample
    root=tmp_path.resolve()/"root"; root.mkdir()
    ll=tmp_path.resolve()/"ll"; ll.mkdir(mode=0o700)
    old=tmp_path.resolve()/"old"; old.mkdir(mode=0o700)
    base=ll/"matrix3-r1"; base.mkdir(mode=0o700)
    parity=ll/"baseline-parity"; parity.mkdir()
    def put(path,data=b"fixture"):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data); path.chmod(0o600)
    def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
    paths=life.operator_paths("matrix3") | set(provision.EXTRA) | t.REVIEW_REQUIRED
    paths|={"apps/courses-web/tests/matrix-fixture.ts","apps/courses-web/tests/matrix-setup.ts",
             "apps/courses-web/tests/live-dialogue.ts","apps/courses-web/tests/live-fixtures.ts",
             "apps/courses-web/tests/live-measure.ts",life.WORKLET_SOURCE}
    for rel in paths: put(root/rel)
    put(root/"packages/courses-contracts/manifest.a1.json",b'{"edition":"1"}')
    put(base/"manifest-ui.json",b'{"edition":"1"}')
    put(base/"manifest-setup.json",b'{"edition":"2"}')
    for folder in (base/"web-on/assets",base/"web-off/assets",parity/"apps/courses-web/dist/assets"):
        put(folder/"capture-worklet-test.js")
    for folder in (base/"web-on",base/"web-off",parity/"apps/courses-web/dist"):
        put(folder/"index.html")
    names=("manifest-ui.json","manifest-setup.json","trace-salt","memory/proxy","memory/password",
           "native-pg/credentials.json","native-A/local.env","native-D/local.env")
    for name in names:
        if not (base/name).exists(): put(base/name)
    registration=dict(test=True,planSha=tail["sha"])
    write_private_once(base/"matrix-manifest.json",registration)
    ready=dict(registrationSha=digest(registration),files={n:sha(base/n) for n in names})
    write_private_once(base/"runtime-ready.json",ready)
    put(old/"start-usage"); put(base/"start-usage")
    put(old/"cost.sqlite"); (base/"cost.sqlite").symlink_to(old/"cost.sqlite")
    put(ll/"lexical-study/model-attestation.json")
    router=tmp_path.resolve()/"router"; put(router)
    monkeypatch.setattr(life,"ROOT",root)
    monkeypatch.setattr(life,"LL",ll)
    monkeypatch.setattr(life,"OLD",old)
    monkeypatch.setattr(provision,"deep_fingerprint",lambda:dict(deepTutor="d"*64,deepRuntime="e"*64))
    monkeypatch.setattr(lc,"snapshot",lambda *args:opening)
    folders=provision.FOLDERS
    runtime=dict(deepTutor="d"*64,deepRuntime="e"*64,operatorSha=life.operator_hash(root,"matrix3"),
        asr="turbo",asrAttestationSha=sha(ll/"lexical-study/model-attestation.json"),
        routerPath=str(router),routerSha=sha(router),sourceHashes={r:sha(root/r) for r in paths},
        sourceTree=tree_hash(root,folders),parityTree=tree_hash(parity,folders),
        manifestFiles={n:sha(base/n) for n in ("manifest-ui.json","manifest-setup.json")},
        runtimeReadySha=sha(base/"runtime-ready.json"),runtimeFiles=ready["files"],
        tariffEvidenceSha="a"*64,
        parityWeb=tree_hash(parity,("apps/courses-web/dist/index.html","apps/courses-web/dist/assets")),
        candidateWeb=tree_hash(base,("web-on/index.html","web-on/assets","web-off/index.html","web-off/assets")))
    put(base/"tariff-evidence.json",json.dumps(dict(tariffs=t.TARIFFS)).encode())
    runtime["tariffEvidenceSha"]=sha(base/"tariff-evidence.json")
    seal=dict(planSha=tail["sha"],block=0,baseline=opening)
    inst=life.Matrix3Lifecycle(tail,digest(seal),0,router,seal)
    inst.base=base; inst.runtime=runtime
    inst._verify_runtime(tail["sha"],t.TARIFFS,{},old/"cost.sqlite","0"*64)
    assert inst.verified
    runtime["deepTutor"]="0"*64
    with pytest.raises(GlobalStop):
        inst._verify_runtime(tail["sha"],t.TARIFFS,{},old/"cost.sqlite","0"*64)


def test_installer_with_stubbed_external_dependencies(sample,tmp_path,monkeypatch):
    import matrix_tail_provision as installer
    p,tail,opening,runtime,review=sample
    ll=tmp_path.resolve()/"ll"; ll.mkdir(mode=0o700)
    old=tmp_path.resolve()/"old"; old.mkdir(mode=0o700)
    (ll/"matrix2").mkdir(mode=0o700)
    evidence=dict(tariffs=t.TARIFFS,freeApproved=True,googleRoute=p.pilot["googleRoute"],
                  fishVoice=p.pilot["fishVoice"],routes={})
    for r in t.ROUTES:
        pol=p.pilot["profiles"][r] if r in ("G","X","F") else p.pilot[r]
        evidence["routes"][r]={k:pol[k] for k in ("perRequest","maxBytes","tariff")}
    write_private_once(ll/"matrix2/tariff-evidence.json",evidence)
    write_private_once(old/"start-usage",{})
    (old/"cost.sqlite").write_text("not a database")
    (old/"start-usage").chmod(0o600)
    asr=ll/"lexical-study/model-attestation.json"
    asr.parent.mkdir(mode=0o700); asr.write_text("fixture"); asr.chmod(0o600)
    router=tmp_path.resolve()/"router"; router.write_text("fixture"); router.chmod(0o600)
    parent=(p.parent,p.plan,p.by,p.order,p.baseline,p.registration,p.pilot,
            evidence)
    monkeypatch.setattr(installer,"load_tail_parent",lambda *args:parent)
    monkeypatch.setattr(installer,"load_failed_tail_parent",lambda *args:t.R1_FAILED_PARENT)
    monkeypatch.setattr(installer.TailInstaller,"check_network",lambda self:None)
    monkeypatch.setattr(installer,"measure_tail_review",lambda *args:p.candidate)
    monkeypatch.setattr(installer,"snapshot",lambda *args:copy.deepcopy(opening))
    monkeypatch.setattr(installer,"runtime_hashes",lambda *args,**kwargs:{"fixture":"a"*64})
    obj=installer.TailInstaller(tmp_path.resolve(),ll,old,lambda *args:None,lambda *args:None,generation="r1")
    with pytest.raises(ValueError): obj.prepare(review,digest(review),"0"*64,campaign_id=ID)
    assert not (ll/"matrix3-r1").exists()
    reg=obj.prepare(review,digest(review),digest(opening),campaign_id=ID)
    loaded=obj.load(reg)[1]
    assert loaded==p.plan_for(ID,opening,generation="r1",failed_parent=t.R1_FAILED_PARENT)
    assert loaded["blocks"]==tail["blocks"]
    with pytest.raises(FileExistsError): obj.prepare(review,digest(review),digest(opening),campaign_id=ID)
    calls=[]
    obj.prepare_runtime(reg,build=lambda root,base,*,campaign:calls.append(campaign))
    assert calls==["matrix3"]
    import hashlib
    router_sha=hashlib.sha256(router.read_bytes()).hexdigest()
    seal_sha=obj.seal(0,reg,digest(opening),router,router_sha,asr,
                     runtime_builder=lambda *args:runtime)
    assert digest(json.loads((ll/"matrix3-r1/approval-0.json").read_text()))==seal_sha
    with pytest.raises((ValueError,GlobalStop)):
        obj.seal(0,reg,digest(opening),router,router_sha,asr,
                 runtime_builder=lambda *args:runtime)
