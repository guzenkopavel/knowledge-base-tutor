"""Pure Matrix3 suffix protocol. No registration, execution or ledger writes.

The parent is the sealed Matrix2 campaign. Original slot identities and pair
order remain intact. A new reviewed candidate is required for all new D
observations. Historical D2 observations are never relabelled as D3.
"""
from collections import defaultdict
import re
from uuid import UUID

from coordinator import ROUTES, digest, hold, sum_upper
from ordered_coordinator import validate_ordered

PARENT_PLAN = "dad19b9e26a03efaaef41a4c7d67375cc909f4ed5c38ef583f1b9557cdc5ab1e"
PARENT_APPROVAL = "336852889e81cf359e8f07ed09b0233048b7ae55dfd86e49da57d35a8ebab771"
PARENT_REG = "86722e5b803fd3fb430e77b0367d3c5de319d7b1473c25853f88c3de2b38b8c6"
D2_TREE = "74aabd4e1551277e07aac358f0bac190da365217fe18e50efd88b4c96e3f750c"
A_TREE = "100ac0c4c567613a56ddcbad1a045f021945ea7a6fdbf4f0f96172898919ed80"
EVIDENCE_SHA = "4e8ef6f638486071375d0858505d1f69b02220a97af1c46e6004a404af9ce8ff"
W82_SHA = "ab4b3631b6779ab4095cfb91a7a84cd50ad696f9e1cc114d318a2dbcc6c891bc"
W82_FULL_SHA = "ae580261f61c6d7b355a79bf32ae6a7382a32a85eada82c74113063ece3e38e0"
TOTAL = 10_000_000
TARIFFS = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)

# Matrix3's first startup claimed a block but never started a slot. These
# independently pinned artifacts are historical evidence, never an executable
# fallback. A new generation must prove that exact zero-slot boundary.
R1_FAILED_PARENT = dict(
    idSha="7f369c6ac331c3a167e7cf34b8b0042c5dc85c4816f8383e5d56af93c0fe2323",
    planSha="c79c5acfd754e9dd1b48c913843d8fa5d778b2f279ad18ed3b1e7b96db0648d4",
    planFileSha="eb2d2b63799c237d0d81b08c62d14654f4b0c83bec373748ec258a991a2f4b2b",
    registrationSha="a0a88850761c6119e6994e2b5da67c6fbb8a0ccb523b527257ac810f10d9880a",
    approvalSha="64b21ff494960e1482697d8c5049755416d2d7e18818f7d4d55251dc2ee9ce74",
    claimSha="13feab17558f62ad10a4eb6d4f979939f5783212a1b6e788fa4eb64802211c9f",
    runtimeSha="5672d95f67e6ee96b22bb27c06804f7ee2009eaa33924dd61c65ae1d0f6453ef",
    runtimeReadySha="6dab3555d116509c22bd1f3452bf2542dfcd226a7548380e0c43127859a5d951",
    reviewSha="b333c34c033fa2db0a562d17b8f02b34af1a1bc3b1429c7e3f92d027fc824e41",
    openingSha=W82_FULL_SHA, consumedSlots=[])

def generation_base(ll, generation):
    from pathlib import Path
    require(generation=="r1", "unsupported Matrix3 generation")
    return Path(ll)/"matrix3-r1"

REVIEW_REQUIRED={"services/voice-api/src/course-live.ts","services/voice-api/tests/course-live-order.test.ts",
              "scripts/course-pilot/latency_window_evidence.py","deploy/postgres/provision.sh",
              "scripts/course-pilot/matrix_tail.py","scripts/course-pilot/matrix_provision.py",
              "scripts/course-pilot/ledger_controller.py","scripts/course-pilot/latency_matrix_guard.py",
              "scripts/course-pilot/coordinator.py","scripts/course-pilot/ordered_coordinator.py",
              "scripts/course-pilot/matrix_runner.py","scripts/course-pilot/matrix_lifecycle.py",
              "scripts/course-pilot/latency-stack.sh","scripts/course-pilot/latency_memory.py",
              "scripts/course-pilot/latency_campaign.py","scripts/course-pilot/latency_diag_client.py",
              "scripts/course-pilot/latency_matrix.py","scripts/course-pilot/matrix_correlation.py",
              "apps/courses-web/tests/matrix-setup.ts","apps/courses-web/tests/matrix-fixture.ts",
              "apps/courses-web/tests/live-dialogue.ts","apps/courses-web/tests/live-fixtures.ts",
              "apps/courses-web/tests/live-measure.ts","services/courses/interaction/dispatch.py",
              "services/courses/interaction/messages.py","services/courses/companion_client.py"}


class TailError(ValueError):
    pass

def require(ok, reason):
    if not ok:
        raise TailError(reason)

def hexsha(x):
    return isinstance(x,str) and re.fullmatch(r"[0-9a-f]{64}",x) is not None

def uuid4_string(x):
    try:
        u=UUID(x)
        return str(u)==x and u.version==4
    except (ValueError,TypeError,AttributeError):
        return False

def parent_binding(plan, registration, approval, evidence, baseline):
    """Verify independently pinned parent objects. Evidence is a filename->SHA map.

    The caller must hash all actual parent evidence files and verify the frozen
    trees before calling. No live ledger is opened by this module.
    """
    by=validate_ordered(plan)
    require(plan.get("sha")==PARENT_PLAN and plan.get("campaign")=="matrix2"
            and plan.get("tariffs")==TARIFFS,"parent plan")
    require(digest(registration)==PARENT_REG and registration.get("planSha")==PARENT_PLAN
            and registration.get("slotsSha")==plan["actionSha"],"parent registration")
    require(digest(approval)==PARENT_APPROVAL and approval.get("planSha")==PARENT_PLAN
            and approval.get("sourceTree")==D2_TREE and approval.get("parityTree")==A_TREE
            and approval.get("block")==0,"parent approval")
    require(digest(evidence)==EVIDENCE_SHA,"parent evidence")
    require(digest(baseline)==W82_SHA and baseline.get("through")==8420
            and baseline.get("last")==8420 and baseline.get("spent")==2456572,
            "parent baseline")
    order=[s for b in plan["blocks"] for st in b["stages"] for s in st["slots"]]
    require(len(order)==len(set(order))==2016 and len(by)==2016,"coverage")
    # The evidence hash pins the exact start, result, accounting and
    # classification files for the three consumed slots.
    return dict(planSha=PARENT_PLAN,registrationSha=PARENT_REG,approvalSha=PARENT_APPROVAL,
                d2Tree=D2_TREE,parityTree=A_TREE,evidenceSha=EVIDENCE_SHA,
                baselineSha=W82_SHA,billingRun=registration["initial"]["run"],consumed=order[:3]), by, order

def review_binding(review, expected_sha, *, actual_tree, actual_parity, actual_sources):
    """Require an independently supplied review digest and measured source hashes.

    The review is a new artifact outside the hashed tree. It is not created or
    approved by this module. Source measurements are supplied by the caller.
    """
    require(hexsha(expected_sha) and digest(review)==expected_sha,"review digest")
    require(isinstance(review,dict) and set(review)==
            {"schema","reviewer","verdict","parentTree","d3Tree","parityTree","sources"},
            "review shape")
    require(review["schema"]==1 and review["reviewer"]=="Astra"
            and review["verdict"]=="approved" and review["parentTree"]==D2_TREE
            and hexsha(review["d3Tree"]) and review["d3Tree"]!=D2_TREE
            and review["d3Tree"]==actual_tree and review["parityTree"]==actual_parity==A_TREE,
            "review source identity")
    required=REVIEW_REQUIRED
    sources=review["sources"]
    require(isinstance(sources,dict) and required<=set(sources)
            and all(isinstance(k,str) and not k.startswith("/") and ".." not in k.split("/")
                    and hexsha(v) for k,v in sources.items())
            and sources==actual_sources,"review source hashes")
    return dict(reviewSha=expected_sha,d3Tree=actual_tree,parityTree=actual_parity,
                sourcesSha=digest(sources))

def propose(campaign_id, parent, review, plan, by, order, opening, *, generation=None, failed_parent=None):
    require(uuid4_string(campaign_id) and campaign_id not in (plan["run"],parent["billingRun"]),"campaign identity")
    require(parent["consumed"]==order[:3] and parent["planSha"]==PARENT_PLAN,
            "consumed prefix")
    require(set(review)=={"reviewSha","d3Tree","parityTree","sourcesSha"}
            and all(hexsha(v) for v in review.values()) and review["d3Tree"]!=D2_TREE
            and review["parityTree"]==A_TREE,"review binding")
    blocks=[]
    def add(original, slots, partial=False):
        upper=sum_upper(slots,by,revision=2)
        bound=hold(upper,TARIFFS)
        require(bound<=plan["blockCap"],"block ceiling")
        blocks.append(dict(index=len(blocks),originalBlock=original,slots=list(slots),
                           partialPair=partial,upper=upper,holdMicro=bound))
    add(0,order[3:4],True)
    add(0,order[4:6])
    require([by[s]["metadata"]["version"] for s in order[4:6]]==["D","A"]
            and all(by[s]["metadata"]["profile"]=="G" for s in order[4:6])
            and by[order[4]]["metadata"]["pair"]==by[order[5]]["metadata"]["pair"],
            "first Gemini pair")
    for b in plan["blocks"][1:]:
        add(b["index"],[s for st in b["stages"] for s in st["slots"]])
    out=dict(schema=3,campaign="matrix3",id=campaign_id,billingRun=parent["billingRun"],opening=opening,
             parent=parent,candidate=review,actionSha=plan["actionSha"],tariffs=TARIFFS,
             blockCap=plan["blockCap"],denominator=2016,blocks=blocks)
    if generation is not None or failed_parent is not None:
        require(generation=="r1" and failed_parent==R1_FAILED_PARENT
                and digest(campaign_id)!=failed_parent["idSha"],
                "failed generation boundary")
        out.update(generation=generation,failedParent=failed_parent)
    require(digest(opening)==W82_FULL_SHA,"opening full snapshot")
    out["sha"]=digest(out)
    return out

def validate_tail(tail, parent, review, plan, by, order):
    expected=propose(tail["id"],parent,review,plan,by,order,tail["opening"],
                     generation=tail.get("generation"),failed_parent=tail.get("failedParent"))
    require(tail==expected,"tail identity or order changed")
    slots=[s for b in tail["blocks"] for s in b["slots"]]
    require(len(slots)==len(set(slots))==2013 and slots==order[3:]
            and not set(slots)&set(parent["consumed"]),"tail coverage")
    pairs=defaultdict(list)
    for s in order: pairs[by[s]["metadata"]["pair"]].append(s)
    partial=[p for p in pairs.values() if len(set(p)&set(slots))==1]
    require(partial==[order[2:4]],"partial pair")
    for pair in pairs.values():
        require([by[s]["metadata"]["version"] for s in pair] in (["A","D"],["D","A"]),
                "pair order")
    return tail

def verify_progress(tail, completed, active=None):
    """Validate an exact prefix of independently verified durable receipts.

    Each completed entry contains block index, plan SHA, ordered slots, status
    and a reconciled snapshot. Caller verifies the actual receipt files, their
    exclusive claims and stopped/drained resources before passing them here.
    """
    require(isinstance(completed,list) and len(completed)<=len(tail["blocks"]),"progress length")
    for i,entry in enumerate(completed):
        b=tail["blocks"][i]
        require(isinstance(entry,dict) and set(entry)=={"index","sha","slots","status","snapshot"}
                and entry["index"]==i and entry["sha"]==tail["sha"]
                and entry["slots"]==b["slots"] and entry["status"]=="reconciled"
                and isinstance(entry["snapshot"],dict),"unproven predecessor")
    require(active is None,"active or quarantined block")
    return len(completed)


def stages_for(block, by):
    """Consecutive arms only, preserving the original serial slot order."""
    stages=[]
    for s in block["slots"]:
        arm=by[s]["metadata"]["version"]
        if not stages or stages[-1]["arm"]!=arm:
            stages.append(dict(arm=arm,slots=[]))
        stages[-1]["slots"].append(s)
    return stages


def verify_snapshot(snap, tail, baseline, previous=None, allowance=None):
    """Validate an externally obtained, stopped and reconciled ledger snapshot.

    The caller must obtain this via ledger_controller.snapshot under the shared
    operator lock, after drain. This function never opens the ledger.
    """
    require(isinstance(snap,dict) and set(snap)=={"counts","routeSpent","spent","through","last","run"}
            and snap["run"]==tail["billingRun"],"ledger identity")
    for k in ("counts","routeSpent"):
        require(isinstance(snap[k],dict) and set(snap[k])==set(ROUTES)
                and all(type(v) is int and v>=0 for v in snap[k].values()),"ledger routes")
    require(all(type(snap[k]) is int and snap[k]>=0 for k in ("spent","through","last"))
            and snap["through"]>=snap["last"] and snap["spent"]<=TOTAL,"ledger boundary")
    require(digest(baseline)==W82_SHA,"baseline identity")
    if previous is None:
        require(all(snap[k]==baseline[k] for k in ("counts","spent","through","last")),
                "opening ledger drift")
        require(snap==tail["opening"] and digest(snap)==W82_FULL_SHA,
                "opening route accounting drift")
    else:
        require(allowance is not None and set(allowance)==set(ROUTES),"missing allowance")
        require(previous["run"]==snap["run"] and snap["through"]>=previous["through"]
                and snap["last"]>=previous["last"] and snap["spent"]>=previous["spent"]
                and snap["spent"]-previous["spent"]<=hold(allowance,tail["tariffs"]),
                "ledger transition")
        for k in ROUTES:
            dc=snap["counts"][k]-previous["counts"][k]
            dm=snap["routeSpent"][k]-previous["routeSpent"][k]
            require(0<=dc<=allowance[k] and 0<=dm<=allowance[k]*tail["tariffs"][k],
                    "route transition")
    return snap


def runtime_binding(tail, runtime):
    keys={"deepTutor","deepRuntime","operatorSha","asr","asrAttestationSha","routerPath","routerSha","sourceHashes",
          "sourceTree","parityTree","manifestFiles","runtimeReadySha","runtimeFiles",
          "tariffEvidenceSha","parityWeb","candidateWeb"}
    require(isinstance(runtime,dict) and set(runtime)==keys,"runtime manifest shape")
    require(runtime["sourceTree"]==tail["candidate"]["d3Tree"]
            and runtime["parityTree"]==tail["candidate"]["parityTree"]
            and isinstance(runtime["sourceHashes"],dict)
            and digest(runtime["sourceHashes"])==tail["candidate"]["sourcesSha"],
            "runtime source binding")
    require(all(hexsha(runtime[k]) for k in ("deepTutor","deepRuntime","operatorSha","asrAttestationSha","routerSha",
        "sourceTree","parityTree","runtimeReadySha","tariffEvidenceSha","parityWeb","candidateWeb"))
        and isinstance(runtime["routerPath"],str) and runtime["routerPath"]
        and isinstance(runtime["asr"],str) and runtime["asr"]
        and isinstance(runtime["manifestFiles"],dict) and isinstance(runtime["runtimeFiles"],dict),
        "runtime identity")
    return digest(runtime)


def seal_at_boundary(tail, index, baseline, snapshot, limits, pilot, previous_receipt, *, runtime):
    """Internal single-boundary builder; prior receipts must already be verified."""
    from ledger_controller import tail_config
    require(type(index) is int and 0<=index<len(tail["blocks"]),"block index")
    if index==0:
        require(previous_receipt is None,"unexpected predecessor")
        verify_snapshot(snapshot,tail,baseline)
    else:
        require(isinstance(previous_receipt,dict) and previous_receipt["index"]==index-1
                and previous_receipt["sha"]==tail["sha"]
                and previous_receipt["status"]=="reconciled"
                and previous_receipt["snapshot"]==snapshot,"predecessor snapshot drift")
    b=tail["blocks"][index]
    tail_config(tail,index,snapshot,pilot,limits)
    runtime_binding(tail,runtime)
    seal=dict(schema=3,campaign="matrix3",id=tail["id"],planSha=tail["sha"],
             block=index,parentSha=digest(tail["parent"]),candidate=tail["candidate"],
             slotsSha=digest(b["slots"]),upper=b["upper"],baseline=snapshot,
             limitsSha=digest(limits),pilotSha=digest(pilot),runtimeSha=digest(runtime),
             previousSha=digest(previous_receipt) if previous_receipt else None)
    if tail.get("generation")=="r1":
        seal.update(generation="r1",failedParentSha=digest(tail["failedParent"]))
    return seal


def seal_manifest(tail, index, baseline, snapshot, limits, pilot, completed, *, runtime, active=None):
    """Build an in-memory seal after validating the complete receipt prefix."""
    require(verify_progress(tail,completed,active)==index,"predecessor count")
    previous=tail["opening"]
    verify_snapshot(previous,tail,baseline)
    for i,receipt in enumerate(completed):
        verify_snapshot(receipt["snapshot"],tail,baseline,previous,tail["blocks"][i]["upper"])
        previous=receipt["snapshot"]
    require(snapshot==previous,"current snapshot changed")
    return seal_at_boundary(tail,index,baseline,snapshot,limits,pilot,
                            completed[-1] if completed else None,runtime=runtime)


def verify_claim(tail, seal, expected_sha, claim, by, index, stage, arm):
    """Validate a stage claim before a future browser adapter uses it.

    The adapter must read these objects from owner-only files, verify the
    externally approved seal digest and verify the slot's exclusive start.
    """
    require(hexsha(expected_sha) and digest(seal)==expected_sha
            and seal.get("schema")==3 and seal.get("campaign")=="matrix3"
            and seal.get("id")==tail["id"] and seal.get("planSha")==tail["sha"]
            and seal.get("block")==index and seal.get("candidate")==tail["candidate"]
            and seal.get("parentSha")==digest(tail["parent"]),"seal binding")
    require(type(index) is int and 0<=index<len(tail["blocks"]),"block index")
    block=tail["blocks"][index]
    require(seal.get("slotsSha")==digest(block["slots"]) and seal.get("upper")==block["upper"],
            "seal scope")
    expected_claim=dict(schema=3,planSha=tail["sha"],approvalSha=expected_sha,index=index,
                        slots=block["slots"],upper=block["upper"])
    if tail.get("generation")=="r1":
        require(seal.get("generation")=="r1" and
                seal.get("failedParentSha")==digest(tail["failedParent"]),"generation seal")
        expected_claim["generation"]="r1"
    require(claim==expected_claim,"block claim")
    stages=stages_for(block,by)
    require(type(stage) is int and 0<=stage<len(stages) and stages[stage]["arm"]==arm,
            "stage scope")
    return stages[stage]["slots"]


def verify_slot(tail, seal, expected_sha, claim, by, index, stage, arm, slot, subject, started):
    slots=verify_claim(tail,seal,expected_sha,claim,by,index,stage,arm)
    require(slot in slots and by[slot]["subject"]==subject
            and by[slot]["metadata"]["version"]==arm
            and started==dict(planSha=tail["sha"],approvalSha=expected_sha,slot=slot,
                              subject=subject),"slot claim")
    return by[slot]


def block_claim(tail, seal):
    b=tail["blocks"][seal["block"]]
    claim=dict(schema=3,planSha=tail["sha"],approvalSha=digest(seal),index=b["index"],
               slots=b["slots"],upper=b["upper"])
    if tail.get("generation")=="r1": claim["generation"]="r1"
    return claim
