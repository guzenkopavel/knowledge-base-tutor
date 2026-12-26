"""Matrix3 one-block operator. No provisioning or implicit approvals.

Only an independently sealed block may be checked or executed. The shared
operator lock covers verification, execution, drain and reconciliation.
"""
import argparse
from functools import wraps
import os
from pathlib import Path
import sys

from coordinator import digest
from latency_block import LL, OLD, ledger
from ledger_controller import LedgerController, snapshot, write_private_once
from matrix_lifecycle import Matrix3Lifecycle, private_file, sha
from matrix_provision import (directory, load_failed_tail_parent, load_tail_parent, load_tail_completed, read)
from ordered_coordinator import execute_tail_block
import matrix_tail as t

BASE=t.generation_base(LL,"r1")

FAILURE_STAGES=frozenset({
    "ipam_preflight","native_memory_start","native_courses_a_start","native_courses_d_start",
    "memory_start","memory_ready","baseline_start","baseline_ready","stack_start","stack_ready",
    "publish","active","stop_drain","stop_processes","stop_clusters","stop_cleanup","reconcile",
})
FAILURE_TYPES=frozenset(("GlobalStop","TailError","ValueError","RuntimeError",
    "OSError","TimeoutError","FileNotFoundError","PermissionError","CalledProcessError",
    "JSONDecodeError","ConnectionError","KeyboardInterrupt","SystemExit"))

def safe_error_type(exc):
    name=type(exc).__name__
    return name if name in FAILURE_TYPES else "Other"

def traced(stage):
    def decorate(fn):
        @wraps(fn)
        def call(self,*args,**kwargs):
            try:
                return fn(self,*args,**kwargs)
            except BaseException as exc:
                self.record_failure(stage,exc)
                raise
        return call
    return decorate


class TailController(LedgerController):
    def __init__(self, folder, ledger_path, plan, pilot, limits, life, provision):
        super().__init__(folder,ledger_path,plan,pilot,limits,life)
        self.provision=provision
        self.by=provision.by

    def verify_session(self, sha):
        t.require(os.environ.get("COURSES_MATRIX3_GENERATION")=="r1"
                  and self.plan.get("generation")=="r1"
                  and self.plan.get("failedParent")==load_failed_tail_parent(LL)
                  and sha==self.plan["sha"] and self.folder==BASE,"invalid Matrix3 session")
        directory(self.folder)
        t.require((self.folder/"cost.sqlite").is_symlink()
            and (self.folder/"cost.sqlite").resolve(strict=True)==self.ledger_path.resolve(strict=True),
            "shared ledger changed")
        self.lifecycle.verify_session(sha,self.plan["tariffs"],self.limits,self.ledger_path,
                                      digest(self.base))
        self.policy_seal=digest([self.plan,self.base,self.limits])
        self.verified=True
        return self.by

    def authorize_tail(self,index):
        self.current=None
        self.installed=False
        self.allowed_slots=set()
        t.require(self.verified and self.policy_seal==digest([self.plan,self.base,self.limits])
                  and index==self.lifecycle.block,"invalid Matrix3 authorization")
        self.lifecycle.assert_stopped()
        self.lifecycle.assert_background_terminal()
        snap=snapshot(self.ledger_path,ledger)
        completed=load_tail_completed(self.folder,self.plan,self.provision,self.lifecycle.runtime,index)
        expected=self.provision.seal(self.plan,index,snap,completed,runtime=self.lifecycle.runtime)
        t.require(expected==self.lifecycle.manifest and digest(expected)==self.lifecycle.approval,
                  "Matrix3 approval changed")
        from ledger_controller import tail_config
        cfg=tail_config(self.plan,index,snap,self.base,self.limits)
        self.current=(index,cfg)
        self.allowed_slots=set(self.plan["blocks"][index]["slots"])

    def preflight(self, folder, meta):
        from matrix_runner import budget_check
        t.require(Path(folder).resolve(strict=True)==self.folder and self.current is not None
                  and self.installed and meta.get("slot") in self.allowed_slots
                  and meta.get("version")==self.active_arm
                  and self.by[meta["slot"]]["metadata"]==meta,"invalid Matrix3 action")
        self.lifecycle.assert_active_owner(self.active_arm)
        t.require(read(self.folder/"pilot.json")==self.current[1],"active policy changed")
        before=budget_check(self.folder,meta)
        self.before_action=(meta,before)

    def after_action(self,action):
        self.lifecycle.after_action(action)
        t.require(hasattr(self,"before_action") and self.before_action[0]==action["metadata"],
                  "missing action boundary")
        before=self.before_action[1]
        after=ledger(self.ledger_path)
        bound=t.sum_upper([action["slot"]],self.by,revision=2)
        delta={k:after["counts"].get(k,0)-before["counts"].get(k,0) for k in t.ROUTES}
        t.require(all(0<=delta[k]<=bound[k] for k in t.ROUTES),"action dispatch ceiling")
        profile=action["metadata"]["profile"]
        t.require(not any(delta[k] for k in ("G","X","F") if k!=profile),
                  "unexpected voice dispatch")
        del self.before_action
        self.last_after=after
        return delta


class TailBridge:
    def __init__(self,controller):
        self.controller=controller
        self.life=controller.lifecycle
        self.plan=controller.plan
        self.base=controller.folder
        self.stage=None
        self.claimed=False

    def record_failure(self,stage,exc):
        # Record only a fixed stage and exception class after the verified
        # exclusive block claim. Never include exception messages or stderr.
        try:
            if not self.claimed:
                return
            index=self.life.block
            claim_path=self.base/f"block-{index}.start"
            if not os.path.lexists(claim_path):
                return
            claim=read(claim_path)
            t.require(claim==t.block_claim(self.plan,self.life.manifest),"failure claim changed")
            detail=getattr(self.life,"failure_stage",None) if stage in ("start","stop","drain") else None
            record=dict(schema=3,generation="r1",planSha=self.plan["sha"],
                        approvalSha=self.life.approval,index=index,stage=stage,
                        detailStage=detail if detail in FAILURE_STAGES else None,
                        errorType=safe_error_type(exc))
            suffix="stop-failure" if stage in ("stop","drain") else "failure"
            path=self.base/f"block-{index}.{suffix}.json"
            if not os.path.lexists(path):
                write_private_once(path,record)
        except BaseException:
            exc.add_note("Safe failure evidence could not be saved")

    @traced("verify")
    def verify_session(self,plan,index):
        t.require(plan==self.plan and index==self.life.block,"changed execution scope")
        return self.controller.verify_session(plan["sha"])

    @traced("authorize")
    def authorize_tail(self,index):
        self.controller.authorize_tail(index)

    @traced("claim")
    def begin_tail(self,index):
        from matrix_lifecycle import verify_docker_subnet
        verify_docker_subnet()
        block=self.plan["blocks"][index]
        t.require(not any((self.base/"results"/(s+".start")).exists() for s in block["slots"]),
                  "slot already started")
        t.require(not (self.base/f"block-{index}.done").exists()
                  and not (self.base/f"block-{index}.stop.json").exists(),"block already attempted")
        write_private_once(self.base/f"block-{index}.start",
                           t.block_claim(self.plan,self.life.manifest))
        self.claimed=True

    @traced("start")
    def start(self,arm,index,stage,slots):
        self.stage=(index,stage)
        env=self.controller.start(arm,index,stage,slots)
        return dict(env,COURSES_MATRIX_BLOCK=str(index),COURSES_MATRIX_STAGE=str(stage),
                    COURSES_MATRIX_APPROVAL_SHA=self.life.approval)

    @traced("execute")
    def execute(self,action,env):
        from matrix_runner import execute_tail_action
        stdout=execute_tail_action(self.base,action,env,preflight=self.controller.preflight,
            setup=self.life.provision,plan_sha=self.plan["sha"],approval_sha=self.life.approval)
        delta=self.controller.after_action(action)
        entry=read(self.base/"results"/(action["slot"]+".json"))
        t.require(entry.get("slot")==action["slot"] and entry.get("stdout")==stdout,
                  "persisted action mismatch")
        entry["dispatchDelta"]=delta
        entry["afterAction"]=self.controller.last_after
        return entry

    @traced("classify")
    def classify(self,action,decoded):
        return self.controller.classify(action,decoded)

    @traced("record")
    def record_tail(self,action,entry):
        slot=action["slot"]
        result=self.base/"results"/(slot+".json")
        accounting=self.base/"results"/(slot+".accounting.json")
        classification=self.base/"results"/(slot+".classification.json")
        write_private_once(self.base/"results"/(slot+".receipt.json"),
            dict(schema=3,planSha=self.plan["sha"],approvalSha=self.life.approval,
                 slot=slot,subject=action["subject"],arm=action["metadata"]["version"],
                 dispatchDelta=entry["dispatchDelta"],afterAction=entry["afterAction"],
                 resultSha=sha(private_file(result)),
                 accountingSha=sha(private_file(accounting)),
                 classificationSha=sha(private_file(classification))))

    @traced("stop")
    def stop(self):
        self.controller.stop()

    @traced("drain")
    def drain_and_reconcile(self):
        self.controller.drain_and_reconcile()

    @traced("finish")
    def finish_tail(self,index):
        snap=snapshot(self.controller.ledger_path,ledger)
        stop=read(self.base/f"block-{index}.stop.json")
        expected=dict(schema=3,planSha=self.plan["sha"],approvalSha=self.life.approval,index=index,
            processes="stopped",ports="released",containers="stopped",postgres="stopped",
            pending=0,snapshotSha=digest(snap))
        t.require(stop==expected,"stop proof mismatch")
        block=self.plan["blocks"][index]
        receipts=[digest(read(self.base/"results"/(s+".receipt.json"))) for s in block["slots"]]
        done=dict(schema=3,planSha=self.plan["sha"],approvalSha=self.life.approval,index=index,
                  slots=block["slots"],status="reconciled",snapshot=snap,
                  receiptsSha=digest(receipts),stopSha=digest(stop))
        write_private_once(self.base/f"block-{index}.done",done)
        load_tail_completed(self.base,self.plan,self.controller.provision,self.life.runtime,index+1)


def load_approved(approval,index):
    from latency_block import tree_hash
    from matrix_provision import measure_tail_review, TailProvision
    t.require(t.hexsha(approval) and type(index) is int and index>=0,"invalid approval")
    t.require(os.environ.get("COURSES_MATRIX3_GENERATION")=="r1","invalid Matrix3 generation")
    directory(BASE)
    manifest=read(BASE/f"approval-{index}.json")
    t.require(digest(manifest)==approval and manifest.get("block")==index,"approval mismatch")
    plan=read(BASE/"plan.json")
    t.require(plan.get("generation")=="r1"
              and plan.get("failedParent")==load_failed_tail_parent(LL),"failed generation changed")
    parent=load_tail_parent(LL,tree_hash)
    review=read(BASE/"source-review.json")
    from latency_block import ROOT
    candidate=measure_tail_review(ROOT,review,plan["candidate"]["reviewSha"],tree_hash)
    provision=TailProvision(parent,candidate,parent[6],parent[5]["limits"])
    provision.verify_manifest(plan,read(BASE/"matrix-manifest.json"))
    t.require(read(BASE/"pilot-base.json")==parent[6],"pilot binding changed")
    life=Matrix3Lifecycle(plan,approval,index,manifest["routerPath"] if "routerPath" in manifest
                          else read(BASE/"runtime-manifest.json")["routerPath"],manifest)
    controller=TailController(BASE,OLD/"cost.sqlite",plan,parent[6],parent[5]["limits"],life,provision)
    return plan,controller,life


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check-approval")
    group.add_argument("--approve")
    parser.add_argument("--block",type=int,required=True)
    args=parser.parse_args()
    approval=args.check_approval or args.approve
    from latency_runner import operator_lock
    with operator_lock():
        plan,controller,life=load_approved(approval,args.block)
        if args.check_approval:
            controller.verify_session(plan["sha"])
            print("Matrix3 approval verified; no services started")
            return
        from latency_compare import verify_turbo
        verify_turbo()
        bridge=TailBridge(controller)
        try:
            execute_tail_block(plan,args.block,bridge)
        except BaseException as exc:
            bridge.record_failure("coordinator",exc)
            raise
    print("One Matrix3 block reconciled")


if __name__=="__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print("Matrix3 halted",safe_error_type(exc),file=sys.stderr)
        raise SystemExit(1) from None
