"""Offline validation and one-block-only execution of a separately sealed pilot.

No provisioning, no automatic next block, no replay. --check is entirely
in-memory. --check-approval reads an already provisioned installation only.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"scripts/course-pilot"))
from coordinator import digest, RunnerBridge, GlobalStop
from ordered_coordinator import register_ordered, validate_ordered, execute_strict_block
from ledger_controller import LedgerController
from latency_block import OLD
from latency_matrix import actions
from matrix_lifecycle import BASE, Lifecycle, private_file
from matrix_provision import TARIFFS, BLOCK_CAP

def check_plan():
    # Fixed test UUID, never an operational registration.
    p=register_ordered("00000000-0000-4000-8000-000000000001", TARIFFS, BLOCK_CAP, max_pairs=24,
        parent=dict(run="00000000-0000-4000-8000-000000000002",
                    planSha="0"*64,slotsSha="0"*64,registrationSha="0"*64))
    validate_ordered(p)
    totals={k:sum(b["upper"][k] for b in p["blocks"]) for k in TARIFFS}
    return dict(slots=len(list(actions(p["run"]))), blocks=len(p["blocks"]),
                upper=totals, upperMicro=sum(b["holdMicro"] for b in p["blocks"]),
                maxBlockMicro=max(b["holdMicro"] for b in p["blocks"]),
                mode="offline", tariffStatus="provisional")

def load_approved(sha, index):
    if len(sha)!=64 or any(c not in "0123456789abcdef" for c in sha) or index < 0:
        raise GlobalStop("invalid approval")
    manifest=json.loads(private_file(BASE/f"approval-{index}.json").read_text())
    if digest(manifest)!=sha or manifest.get("block")!=index:
        raise GlobalStop("approval mismatch")
    plan=json.loads(private_file(BASE/"plan.json").read_text())
    by_slot=validate_ordered(plan)
    rows=json.loads(private_file(BASE/"matrix-slots.json").read_text())
    if rows != list(actions(plan["run"])) or index >= len(plan["blocks"]):
        raise GlobalStop("registered actions mismatch")
    base=json.loads(private_file(BASE/"pilot-base.json").read_text())
    lifecycle=Lifecycle(plan,sha,index,manifest["routerPath"],manifest)
    controller=LedgerController(BASE,OLD/"cost.sqlite",plan,base,manifest["limits"],lifecycle)
    return plan,controller,lifecycle

def main():
    parser=argparse.ArgumentParser()
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check",action="store_true")
    group.add_argument("--check-approval")
    group.add_argument("--approve")
    parser.add_argument("--block",type=int)
    args=parser.parse_args()
    if args.check:
        if args.block is not None: parser.error("--block is only for an existing approval")
        print(json.dumps(check_plan(),sort_keys=True))
        return
    if args.block is None or args.block < 0: parser.error("nonnegative --block required")
    sha=args.check_approval or args.approve
    plan,controller,life=load_approved(sha,args.block)
    if args.check_approval:
        controller.verify_session(plan["sha"])
        print("Approval and local fingerprints verified; no services started")
        return
    from latency_runner import operator_lock
    with operator_lock():
        controller.verify_session(plan["sha"])
        # Validate the already-attested local ASR before any service starts.
        from latency_compare import verify_turbo
        verify_turbo()
        life.assert_stopped()
        bridge=RunnerBridge(BASE,controller,plan)
        bridge._next(plan["sha"],args.block)
        if life.load_blocked(plan["sha"]):
            raise GlobalStop("Exclusions are forbidden in an ordered campaign")
        if args.block:
            previous=json.loads(private_file(BASE/f"block-{args.block-1}.done").read_text())
            if previous.get("status") != "reconciled":
                raise GlobalStop("Previous block not fully reconciled")
        execute_strict_block(plan,args.block,bridge)
    print("One block reconciled")

if __name__=="__main__":
    main()
