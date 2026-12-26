"""Deterministic ordering proposal for the complete registered matrix.

The canonical action list and each pair's A/D order remain unchanged.
No runtime, provider or ledger operations are performed.
"""
from collections import OrderedDict, deque
from coordinator import (ROUTES, actions, digest, group, hold, stages, stratum,
                         sum_upper, upper, validate)

ORDER = "external-dialogue-first-v1"

def ordered_pairs(aa):
    pairs=OrderedDict()
    for a in aa:
        pairs.setdefault(a["metadata"]["pair"],[]).append(a)
    if any(len(p)!=2 or {a["metadata"]["version"] for a in p}!={"A","D"} for p in pairs.values()):
        raise ValueError("Invalid pair")
    remaining=OrderedDict(pairs)
    priority=[]
    def take(**spec):
        for key,pair in remaining.items():
            meta=pair[0]["metadata"]
            if all(meta.get(k)==v for k,v in spec.items()):
                priority.append(remaining.pop(key))
                return
        raise ValueError("Missing priority stratum")

    # One pair per external voice and dialogue kind.
    for profile in ("G","F","X"):
        for kind in ("role","personal"):
            take(kind=kind,profile=profile,start="first" if kind=="role" else "continuation")
    # Cover every feedback case in both modes and both series.
    for series in (1,2):
        for mode in ("review","auto"):
            for i,case in enumerate(("success","error","help")):
                take(kind="feedback",series=series,case=case,mode=mode,
                     profile=("G","F","X")[(i+series-1+int(mode=="auto"))%3])
    # One example per interruption phase and action, using external voices.
    for i,phase in enumerate(("early","middle","late")):
        for j,action in enumerate(("speech","button")):
            spec=dict(kind="interrupt",phase=phase,action=action)
            candidates=[p[0]["metadata"]["profile"] for p in remaining.values()
                        if all(p[0]["metadata"].get(k)==v for k,v in spec.items())]
            voice=next((v for v in ("G","F","X")[(i+j)%3:]+("G","F","X")[:(i+j)%3]
                        if v in candidates),None)
            if voice is None: raise ValueError("Missing external interruption")
            take(**spec,profile=voice)
    for kind in ("role","personal","feedback","interrupt"):
        take(kind=kind,profile="L")
    # Remaining pairs rotate across detailed cells inside each broad stratum.
    strata=OrderedDict()
    for p in remaining.values():
        m=p[0]["metadata"]
        detail=tuple(str(m.get(k,"")) for k in
                     ("profile","mode","series","case","phase","action","start","lesson","scenario"))
        strata.setdefault(stratum(m),OrderedDict()).setdefault(detail,deque()).append(p)
    queues={}
    for key,cells in strata.items():
        active=deque(cells[k] for k in sorted(cells))
        result=deque()
        while active:
            cell=active.popleft()
            result.append(cell.popleft())
            if cell: active.append(cell)
        queues[key]=result
    tail=OrderedDict()
    while queues:
        for key in list(queues):
            tail.setdefault(key,deque()).append(queues[key].popleft())
            if not queues[key]: del queues[key]
    return priority,tail

def register_ordered(run,tariffs,block_cap,max_pairs=24):
    if type(max_pairs) is not int or not 1<=max_pairs<=64 or type(block_cap) is not int or block_cap<=0:
        raise ValueError("Invalid limits")
    hold(dict.fromkeys(ROUTES,0),tariffs)
    aa=list(actions(run))
    priority,tail=ordered_pairs(aa)
    blocks=[]
    def add(selected):
        slots=[a["slot"] for pair in selected for a in pair]
        counts=sum_upper(slots,{a["slot"]:a for a in aa})
        micro=hold(counts,tariffs)
        if micro>block_cap: raise ValueError("Pair exceeds block ceiling")
        m=selected[0][0]["metadata"]
        blocks.append(dict(index=len(blocks),stratum=list(stratum(m)),
            pairs=[p[0]["metadata"]["pair"] for p in selected],
            groups=[list(group(p[0]["metadata"])) for p in selected],
            stages=stages(selected),upper=counts,holdMicro=micro))
    for p in priority: add([p])
    queues=OrderedDict((k,deque(v)) for k,v in tail.items())
    while queues:
        for key in list(queues):
            queue=queues[key]
            selected=[]; counts=dict.fromkeys(ROUTES,0)
            while queue and len(selected)<max_pairs:
                pair=queue[0]
                delta={k:sum(upper(a["metadata"])[k] for a in pair) for k in ROUTES}
                combined={k:counts[k]+delta[k] for k in ROUTES}
                if hold(combined,tariffs)>block_cap:
                    if not selected: raise ValueError("Pair exceeds block ceiling")
                    break
                selected.append(queue.popleft()); counts=combined
            add(selected)
            if not queue: del queues[key]
    plan=dict(schema=1,ordering=ORDER,run=run,maxPairs=max_pairs,blockCap=block_cap,
              tariffs=tariffs,actionSha=digest(aa),blocks=blocks)
    plan["sha"]=digest(plan)
    validate_ordered(plan)
    return plan

def validate_ordered(plan):
    by_slot=validate(plan)
    if plan.get("ordering")!=ORDER: raise ValueError("Unknown ordering")
    aa=list(actions(plan["run"]))
    priority,tail=ordered_pairs(aa)
    expected=[p[0]["metadata"]["pair"] for p in priority]
    queues=OrderedDict((k,deque(v)) for k,v in tail.items())
    # Rebuild the exact blocks without trusting the supplied order.
    actual=[p for b in plan["blocks"] for p in b["pairs"]]
    if actual[:len(expected)]!=expected: raise ValueError("Priority order changed")
    if any(len(b["pairs"])!=1 for b in plan["blocks"][:len(expected)]):
        raise ValueError("Priority block changed")
    for b in plan["blocks"][len(expected):]:
        key=next(iter(queues))
        if list(key)!=b["stratum"]: raise ValueError("Stratum order changed")
        q=queues[key]; selection=[]; counts=dict.fromkeys(ROUTES,0)
        while q and len(selection)<plan["maxPairs"]:
            pair=q[0]
            combined={k:counts[k]+sum(upper(a["metadata"])[k] for a in pair) for k in ROUTES}
            if hold(combined,plan["tariffs"])>plan["blockCap"]:
                break
            selection.append(q.popleft()[0]["metadata"]["pair"]); counts=combined
        if not selection or selection!=b["pairs"]: raise ValueError("Stratified order changed")
        del queues[key]
        if q: queues[key]=q
    if queues: raise ValueError("Incomplete ordering")
    return by_slot


def execute_strict_block(plan, index, ops):
    """One fixed block only. No result-dependent exclusions or automatic retry.

    The caller must own the operator lock and verify the sealed registration.
    The existing controller must enforce the real ledger and durable begin.
    """
    from coordinator import GlobalStop, GroupBlocked, decode_action, sum_upper
    if plan.get("schema") != 2 or plan.get("campaign") != "matrix2":
        raise GlobalStop("Legacy execution is disabled")
    by_slot = validate_ordered(plan)
    if type(index) is not int or not 0 <= index < len(plan["blocks"]):
        raise GlobalStop("invalid block index")
    b = plan["blocks"][index]
    slots = [s for stage in b["stages"] for s in stage["slots"]]
    counts = sum_upper(slots, by_slot, revision=2)
    try:
        ops.authorize(plan["sha"], index, counts, plan["tariffs"], plan["blockCap"],
                      {group(by_slot[s]["metadata"]) for s in slots})
    except GroupBlocked as exc:
        raise GlobalStop("registered block refused; no slots skipped") from exc
    ops.begin(plan["sha"], index, slots, counts)
    stopped = True
    failure = None
    for stage_index, stage in enumerate(b["stages"]):
        stopped = False
        try:
            env = ops.start(stage["arm"], index, stage_index, stage["slots"])
            for slot in stage["slots"]:
                entry = ops.execute(by_slot[slot], env)
                if not isinstance(entry, dict) or entry.get("slot") != slot:
                    raise GlobalStop("missing or mismatched persisted result")
                decoded = decode_action(by_slot[slot], entry.get("stdout"), entry.get("semanticState"))
                decoded["bindingVerified"] = entry.get("bindingVerified") is True
                decoded["dispatchDelta"] = entry.get("dispatchDelta", {})
                if ops.classify(by_slot[slot], decoded) != "continue":
                    raise GlobalStop("registered block halted; no slots skipped")
                if (decoded["outcome"] == "unknown" and
                    decoded.get("browserOutcome") not in ("timeout", "lost", "text")):
                    raise GlobalStop("unclassified result cannot continue")
        except BaseException as exc:
            failure = exc
        try:
            ops.stop()
            stopped = True
        except BaseException as exc:
            if failure is None:
                failure = exc
            else:
                failure.add_note("stop also failed; manual reconciliation required")
        if failure is not None:
            break
    if stopped:
        try:
            ops.drain_and_reconcile()
        except BaseException as exc:
            if failure is None:
                failure = exc
            else:
                failure.add_note("drain or reconciliation also failed")
    if failure is not None:
        raise failure
    ops.finish(plan["sha"], index)

# Matrix revision 2. The earlier functions remain available for historical
# verification only. All runtime callers use the closed revision-2 planner.
validate_legacy_ordered = validate_ordered
register_legacy_ordered = register_ordered
ORDER_V2 = "balanced-lessons-v2"

def _parent_identity(parent):
    from uuid import UUID
    import re
    if not isinstance(parent, dict) or set(parent) != {"run", "planSha", "slotsSha", "registrationSha"}:
        raise ValueError("Invalid historical identity")
    if str(UUID(parent["run"])) != parent["run"] or any(
        not isinstance(parent[k], str) or not re.fullmatch(r"[0-9a-f]{64}", parent[k])
        for k in ("planSha", "slotsSha", "registrationSha")
    ):
        raise ValueError("Invalid historical identity")


def _serial_stages(pairs):
    # A pair is completed before starting the next. Merge adjacent same-arm
    # actions only, preserving the logical pair order and the registered A/D order.
    result = []
    for pair in pairs:
        for action in pair:
            arm = action["metadata"]["version"]
            if result and result[-1]["arm"] == arm:
                result[-1]["slots"].append(action["slot"])
            else:
                result.append(dict(arm=arm, slots=[action["slot"]]))
    return result


def _revision_plan(run, tariffs, block_cap, max_pairs, parent):
    from uuid import UUID
    from tts_series import ORDER as VOICES
    _parent_identity(parent)
    if str(UUID(run)) != run or run == parent["run"]:
        raise ValueError("A fresh plan UUID is required")
    if type(max_pairs) is not int or not 1 <= max_pairs <= 64 or type(block_cap) is not int or not 0 < block_cap <= 6500000:
        raise ValueError("Invalid revision ceiling")
    hold(dict.fromkeys(ROUTES, 0), tariffs)
    aa = list(actions(run))
    by_slot = {a["slot"]: a for a in aa}
    pairs = OrderedDict()
    for a in aa:
        pairs.setdefault(a["metadata"]["pair"], []).append(a)
    if len(aa) != 2016 or len(by_slot) != 2016 or len({a["subject"] for a in aa}) != 2016:
        raise ValueError("Invalid revision identities")
    for pair in pairs.values():
        if len(pair) != 2 or {a["metadata"]["version"] for a in pair} != {"A","D"}:
            raise ValueError("Invalid revision pair")
        if pair[0]["metadata"]["lesson"] != pair[1]["metadata"]["lesson"]:
            raise ValueError("Mixed lesson")
    voices = ("L","G","F","X")
    dialogue, feedback, interrupt = {}, {}, {}
    for pair in pairs.values():
        m = pair[0]["metadata"]
        kind, voice = m["kind"], m["profile"]
        if kind in ("role","personal"):
            dialogue.setdefault((kind, voice), []).append(pair)
        elif kind == "feedback":
            feedback.setdefault((m["mode"],m["series"],voice), []).append(pair)
        elif kind == "interrupt":
            interrupt.setdefault((m["phase"],m["action"],voice), []).append(pair)
        else:
            raise ValueError("Unknown revision kind")
    ordered = []
    def rotation(i):
        # Each row is a permutation of all four voices.
        return VOICES[i % 4]
    # Cover every voice and dialogue kind and all interruption phases/actions
    # before the long tail. Each C4 queue retains its original alternating
    # lesson sequence and each pair retains its original A/D order.
    for kind in ("role","personal"):
        for voice in rotation(0):
            q=dialogue[(kind,voice)]
            if len(q)!=36 or {p[0]["metadata"]["lesson"] for p in q[:2]}!={"cafe","hotel"}:
                raise ValueError("Invalid dialogue coverage")
            ordered.extend(q[:2])
    for phase in ("early","middle","late"):
        for action,n in (("speech",10),("button",2)):
            for voice in rotation(0):
                q=interrupt[(phase,action,voice)]
                if len(q)!=n: raise ValueError("Invalid interruption coverage")
                ordered.append(q[0])
    # Rotate families in bounded batches, preserving each queue's order.
    # Batching keeps identical-stratum blocks and avoids one stack per slot.
    for chunk in range(1,18):
        for kind in ("role","personal"):
            for voice in rotation(chunk):
                ordered.extend(dialogue[(kind,voice)][2*chunk:2*chunk+2])
        for series in (1,2):
            for mode in ("review","auto"):
                for voice in rotation(chunk):
                    q=feedback[(mode,series,voice)]
                    if len(q)!=36: raise ValueError("Invalid feedback coverage")
                    ordered.extend(q[2*chunk-2:2*chunk])
        for phase in ("early","middle","late"):
            for action,n in (("speech",10),("button",2)):
                if chunk>=n: continue
                for voice in rotation(chunk):
                    ordered.append(interrupt[(phase,action,voice)][chunk])
    # The feedback queues have one final two-pair batch.
    for series in (1,2):
        for mode in ("review","auto"):
            for voice in rotation(18):
                ordered.extend(feedback[(mode,series,voice)][34:36])
    if len(ordered) != 1008 or len({p[0]["metadata"]["pair"] for p in ordered}) != 1008:
        raise ValueError("Incomplete revision")
    blocks, selected = [], []
    counts = dict.fromkeys(ROUTES, 0)
    def flush():
        nonlocal selected, counts
        if not selected:
            return
        m = selected[0][0]["metadata"]
        blocks.append(dict(index=len(blocks), stratum=list(stratum(m)),
            pairs=[p[0]["metadata"]["pair"] for p in selected],
            groups=[list(group(p[0]["metadata"])) for p in selected],
            stages=(_serial_stages(selected) if m["kind"] in ("role","personal")
                    else stages(selected)), upper=counts, holdMicro=hold(counts,tariffs)))
        selected, counts = [], dict.fromkeys(ROUTES, 0)
    for pair in ordered:
        key = stratum(pair[0]["metadata"])
        increment = {k:sum(upper(a["metadata"],revision=2)[k] for a in pair) for k in ROUTES}
        if hold(increment,tariffs) > block_cap:
            raise ValueError("Pair exceeds immutable ceiling")
        merged = {k:counts[k]+increment[k] for k in ROUTES}
        if selected and (stratum(selected[0][0]["metadata"]) != key
                         or len(selected) >= max_pairs or hold(merged,tariffs) > block_cap):
            flush()
            merged = increment
        selected.append(pair)
        counts = merged
    flush()
    plan = dict(schema=2, campaign="matrix2", ordering=ORDER_V2, parent=parent,
                run=run, maxPairs=max_pairs, blockCap=block_cap, tariffs=tariffs,
                actionSha=digest(aa), blocks=blocks)
    plan["sha"] = digest(plan)
    return plan


def register_ordered(run, tariffs, block_cap, max_pairs=24, *, parent=None):
    # Pure legacy planning remains available for historical offline fixtures.
    # Execution independently requires the revision-2 campaign.
    if parent is None:
        return register_legacy_ordered(run, tariffs, block_cap, max_pairs)
    return _revision_plan(run, tariffs, block_cap, max_pairs, parent)


def validate_ordered(plan):
    if plan.get("schema") == 1:
        return validate_legacy_ordered(plan)
    by_slot = validate(plan)
    if plan.get("schema") != 2 or plan.get("campaign") != "matrix2":
        raise ValueError("Legacy execution is disabled")
    expected = _revision_plan(plan["run"], plan["tariffs"], plan["blockCap"],
                              plan["maxPairs"], plan["parent"])
    if plan != expected:
        raise ValueError("Revision order or coverage changed")
    return by_slot


def execute_tail_block(plan,index,ops):
    """Execute one independently approved Matrix3 block with a supplied operator.

    The operator must verify the full parent, reviewed candidate, sealed
    boundary and shared ledger before begin. No retry or exclusion is allowed.
    """
    from coordinator import GlobalStop, decode_action
    by=ops.verify_session(plan,index)
    if type(index) is not int or not 0<=index<len(plan["blocks"]):
        raise GlobalStop("invalid Matrix3 block")
    block=plan["blocks"][index]
    from matrix_tail import stages_for
    ops.authorize_tail(index)
    ops.begin_tail(index)
    failure=None
    stopped=True
    for stage_no,stage in enumerate(stages_for(block,by)):
        stopped=False
        try:
            env=ops.start(stage["arm"],index,stage_no,stage["slots"])
            for slot in stage["slots"]:
                action=by[slot]
                entry=ops.execute(action,env)
                if not isinstance(entry,dict) or entry.get("slot")!=slot:
                    raise GlobalStop("missing Matrix3 result")
                decoded=decode_action(action,entry.get("stdout"),entry.get("semanticState"))
                decoded["bindingVerified"]=entry.get("bindingVerified") is True
                decoded["dispatchDelta"]=entry.get("dispatchDelta",{})
                if ops.classify(action,decoded)!="continue":
                    raise GlobalStop("Matrix3 result halted")
                if decoded.get("decodeReason") or decoded.get("browserOutcome") not in (
                        "ok","cancelled","timeout","lost","text"):
                    raise GlobalStop("unclassified Matrix3 result")
                ops.record_tail(action,entry)
        except BaseException as exc:
            failure=exc
        try:
            ops.stop()
            stopped=True
        except BaseException as exc:
            if failure is None: failure=exc
            else: failure.add_note("Matrix3 stop also failed")
        if failure is not None: break
    if stopped:
        try: ops.drain_and_reconcile()
        except BaseException as exc:
            if failure is None: failure=exc
            else: failure.add_note("Matrix3 reconciliation also failed")
    if failure is not None: raise failure
    ops.finish_tail(index)
