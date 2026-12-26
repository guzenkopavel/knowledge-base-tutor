"""Operator-only preparation. No invocation on import and no paid requests."""
import json
import os
import secrets
import subprocess
from uuid import uuid4

import voice_memory_runner as protocol
from latency_voice_ops import deep_root, fingerprint, policy, sha


def prepare(*, campaign="voice-memory1", source_approval=None):
    from latency_block import LL, OLD, ROOT, ledger, private_json
    from latency_runner import operator_lock
    from latency_diag import validate_billing_run, provision_courses, cluster
    from latency_provision import write_private
    import latency_native_memory as native
    from latency_dialogue_run import require_reconciled
    from latency_voice2 import campaign_name, previous_evidence, require_fresh
    campaign_name(campaign)
    base=LL/campaign
    with operator_lock():
        snapshot=ledger()
        require_reconciled(OLD/"cost.sqlite",snapshot["last"])
        old=json.loads((OLD/"pilot.json").read_text())
        validate_billing_run(old["run"],OLD/"cost.sqlite")
        upper=dict(G=6,X=6,F=6,tutor=76,grader=4,memory=256)
        from latency_voice_ops import nominal_snapshot
        nominal=nominal_snapshot(OLD/"cost.sqlite",snapshot)
        cfg,tariffs=policy(old,snapshot,upper,nominal)
        extras={}
        if campaign=="voice-memory5":
            from latency_voice5 import verify_live_sources, lineage
            source=verify_live_sources(ROOT,LL,source_approval)
            upper["grader"]=12
            cfg,tariffs=policy(old,snapshot,upper,nominal)
            extras=dict(campaign=campaign,nominal=nominal,predecessor=lineage(LL),
                        source=source,source_approval=source_approval)
        elif source_approval is not None:
            raise ValueError("Source approval belongs to voice-memory5")
        if campaign in ("voice-memory2","voice-memory3","voice-memory4"):
            upper["grader"]=12
            cfg,tariffs=policy(old,snapshot,upper,nominal)
            if campaign=="voice-memory4":
                from latency_voice4 import previous_evidence as third_evidence
                predecessor=third_evidence(LL)
            elif campaign=="voice-memory3":
                from latency_voice3 import previous_evidence as second_evidence
                predecessor=second_evidence(LL)
            else:
                predecessor=previous_evidence(LL)
            extras=dict(campaign=campaign,nominal=nominal,predecessor=predecessor)
        if not (deep_root()/"venv/bin/python").is_file() or not (deep_root()/"src").is_dir():
            raise ValueError("Installed DeepTutor unavailable")
        plan=protocol.register(str(uuid4()),tariffs,snapshot,**extras)
        protocol.verify(plan)
        if campaign in ("voice-memory2","voice-memory3","voice-memory4"):
            require_fresh(plan,json.loads((LL/"voice-memory1/plan.json").read_text()))
        if campaign=="voice-memory3":
            require_fresh(plan,json.loads((LL/"voice-memory2/plan.json").read_text()))
        if campaign=="voice-memory4":
            from latency_voice4 import require_all_fresh
            require_all_fresh(plan,LL)
        if campaign=="voice-memory5":
            from latency_voice5 import fresh
            fresh(plan,[json.loads((LL/("voice-memory"+str(i))/"plan.json").read_text()) for i in range(1,5)])
        if plan["upper"]!=upper: raise ValueError("Protocol policy mismatch")
        base.mkdir(mode=0o700)  # never reuse or overwrite a campaign
        (base/"cost.sqlite").symlink_to((OLD/"cost.sqlite").resolve(strict=True))
        private_json(base/"plan.json",plan)
        private_json(base/"pilot.json",cfg)  # registration only; never the runtime configuration
        manifest=json.loads((ROOT/"packages/courses-contracts/manifest.a1.json").read_text())
        private_json(base/"manifest-setup.json",manifest)
        write_private(base/"trace-salt",secrets.token_hex(32))
        for arm in "AD":
            arm_dir=LL/(campaign+"-"+arm)
            arm_dir.mkdir(mode=0o700)
            for name in ("memory","credentials","review"):
                (arm_dir/name).mkdir(mode=0o700)
            (arm_dir/"cost.sqlite").symlink_to((OLD/"cost.sqlite").resolve(strict=True))
            private_json(arm_dir/"plan.json",plan)
            private_json(arm_dir/"manifest-setup.json",manifest)
            for name,value in (("trace-salt",secrets.token_hex(32)),("memory/proxy",secrets.token_hex(32)),
                               ("hindsight-status",""),("embedding-timings","")):
                write_private(arm_dir/name,value)
            previous=(native.HOME,native.PORT)
            try:
                native.HOME,native.PORT=arm_dir/"native-pg",20449
                native.prepare()
                cluster(native.HOME,native.PORT,False)
            finally:
                native.HOME,native.PORT=previous
            provision_courses(arm_dir/("native-"+arm),19749 if arm=="A" else 19949)
        for name,flag in (("web-on","1"),("web-off","0")):
            env={k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
            env["VITE_COURSES_LIVE_PREPARE"]=flag
            subprocess.run([str(ROOT/"node_modules/.bin/vite"),"build","--outDir",str(base/name)],
                cwd=ROOT/"apps/courses-web",env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            for arm in "AD":
                (LL/(campaign+"-"+arm)/name).symlink_to(base/name, target_is_directory=True)
        return base  # sealing is a separate operator action


def seal(*, campaign="voice-memory1"):
    from latency_block import LL, OLD, ledger, private_json
    from latency_runner import operator_lock
    from latency_voice2 import campaign_name, previous_evidence
    base=LL/campaign_name(campaign)
    with operator_lock():
        plan=json.loads((base/"plan.json").read_text())
        protocol.verify(plan)
        if plan.get("campaign","voice-memory1")!=campaign: raise ValueError("Wrong campaign")
        if campaign=="voice-memory2" and plan["predecessor"]!=previous_evidence(LL): raise ValueError("Previous attempt changed")
        if campaign=="voice-memory3":
            from latency_voice3 import previous_evidence as second_evidence
            if plan["predecessor"]!=second_evidence(LL): raise ValueError("Previous attempt changed")
        if campaign=="voice-memory4":
            from latency_voice4 import previous_evidence as third_evidence, require_all_fresh
            if plan["predecessor"]!=third_evidence(LL): raise ValueError("Previous attempt changed")
            require_all_fresh(plan,LL)
        if campaign=="voice-memory5":
            from latency_voice5 import verify_live_sources, lineage, fresh
            from latency_block import ROOT
            if plan["source"]!=verify_live_sources(ROOT,LL,plan["sourceApproval"]) or plan["predecessor"]!=lineage(LL):
                raise ValueError("Fifth campaign changed")
            fresh(plan,[json.loads((LL/("voice-memory"+str(i))/"plan.json").read_text()) for i in range(1,5)])
        if ledger()!=plan["baseline"] or list(base.glob("*.start")) or (base/"seal.json").exists():
            raise ValueError("Cannot seal changed or consumed campaign")
        if not all((base/name/"index.html").is_file() for name in ("web-on","web-off")):
            raise ValueError("Missing prepared web build")
        for arm in "AD":
            arm_dir=LL/(campaign+"-"+arm)
            if (json.loads((arm_dir/"plan.json").read_text())!=plan or
                (arm_dir/"cost.sqlite").resolve(strict=True)!=(OLD/"cost.sqlite").resolve(strict=True) or
                (arm_dir/"pilot.json").exists() or (arm_dir/"seal.json").exists()):
                raise ValueError("Arm changed or consumed")
        private_json(base/"seal.json",fingerprint(base,OLD))
        return sha(base/"seal.json")


def approve(seal_sha,router,trusted,*,arm,continuation=None,campaign="voice-memory1"):
    """Explicit operator action. D requires a separately reviewed D.ready digest."""
    from latency_block import LL, ROOT
    from latency_voice_ops import Ops
    from latency_voice2 import campaign_name
    base=LL/campaign_name(campaign)
    plan=json.loads((base/"plan.json").read_text())
    ops=Ops(base,plan,router,ROOT,trusted,seal_sha,arm,continuation)
    return protocol.execute(plan,ops,arm)


def main():
    import argparse
    parser=argparse.ArgumentParser(description="Offline registration preview. Live operations require explicit operator APIs.")
    parser.add_argument("--plan",action="store_true",required=True,help="Print illustrative bounds without accessing services or local state")
    parser.parse_args()
    tariffs=dict(G=120000,X=15360,F=0,tutor=22000,grader=22000,memory=22000)
    plan=protocol.register("00000000-0000-0000-0000-000000000000",tariffs,{"last":0})
    protocol.verify(plan)
    print(json.dumps(dict(mode="offline illustrative",armUpper=plan["armUpper"],upper=plan["upper"],
        armBoundMicroUsd=sum(plan["armUpper"][r]*v for r,v in tariffs.items()),
        totalMicroUsd=plan["total"]),sort_keys=True))


if __name__=="__main__": main()
