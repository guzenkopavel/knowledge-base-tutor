"""Explicit local Matrix3 provisioning. Never approves or runs a block.

Creation is exclusive. A failed preparation remains quarantined for review.
The shared operator lock covers every mutation and ledger snapshot.
"""
import argparse
import os
from pathlib import Path
from uuid import uuid4

from coordinator import digest
from latency_block import ROOT, LL, OLD, ledger, tree_hash
from ledger_controller import snapshot, write_private_once
from matrix_lifecycle import (operator_hash, private_file, sha, verify_worklet_assets)
from matrix_provision import (FOLDERS, TailProvision, build_runtime, deep_fingerprint,
    directory, load_failed_tail_parent, load_tail_parent, measure_tail_review, read, runtime_hashes)
import matrix_tail as t


def write_bytes_once(path,data):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as f:
        f.write(data); f.flush(); os.fsync(f.fileno())


def sync_dir(path):
    fd=os.open(path,os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


class TailInstaller:
    """Explicit dependencies permit offline testing without starting services."""
    def __init__(self,root,ll,old,reader,hasher,*,generation):
        self.root,self.ll,self.old=map(Path,(root,ll,old))
        self.generation=generation
        self.base=t.generation_base(self.ll,generation)
        self.reader,self.tree_hash=reader,hasher

    def check_network(self):
        from matrix_lifecycle import verify_docker_subnet
        verify_docker_subnet()

    def inspect(self,review,review_sha,window_sha):
        t.require(window_sha==t.W82_FULL_SHA,"invalid opening approval")
        failed=load_failed_tail_parent(self.ll)
        self.check_network()
        parent=load_tail_parent(self.ll,self.tree_hash)
        candidate=measure_tail_review(self.root,review,review_sha,self.tree_hash)
        opening=snapshot(self.old/"cost.sqlite",self.reader)
        t.require(digest(opening)==window_sha,"ledger changed")
        provision=TailProvision(parent,candidate,parent[6],parent[5]["limits"])
        t.verify_snapshot(opening,dict(billingRun=parent[0]["billingRun"],opening=opening),
                          parent[4])
        return provision,opening,failed

    def prepare(self,review,review_sha,window_sha,*,campaign_id=None):
        provision,opening,failed=self.inspect(review,review_sha,window_sha)
        directory(self.ll)
        tail=provision.plan_for(campaign_id or str(uuid4()),opening,
                                generation=self.generation,failed_parent=failed)
        manifest=provision.manifest(tail)
        # No adoption or replacement of any existing campaign.
        self.base.mkdir(mode=0o700)
        directory(self.base)
        (self.base/"cost.sqlite").symlink_to((self.old/"cost.sqlite").resolve(strict=True))
        for name,obj in (("source-review.json",review),("plan.json",tail),
                         ("pilot-base.json",provision.pilot),
                         ("tariff-evidence.json",read(self.ll/"matrix2/tariff-evidence.json")),
                         ("matrix-manifest.json",manifest)):
            write_private_once(self.base/name,obj)
        write_bytes_once(self.base/"start-usage",private_file(self.old/"start-usage").read_bytes())
        sync_dir(self.base)
        sync_dir(self.ll)
        return digest(manifest)

    def load(self,registration_sha):
        t.require(t.hexsha(registration_sha),"invalid registration digest")
        directory(self.base)
        manifest=read(self.base/"matrix-manifest.json")
        t.require(digest(manifest)==registration_sha,"registration changed")
        tail=read(self.base/"plan.json")
        t.require(tail.get("generation")==self.generation
                  and tail.get("failedParent")==load_failed_tail_parent(self.ll),
                  "failed generation binding changed")
        review=read(self.base/"source-review.json")
        parent=load_tail_parent(self.ll,self.tree_hash)
        candidate=measure_tail_review(self.root,review,tail["candidate"]["reviewSha"],self.tree_hash)
        provision=TailProvision(parent,candidate,parent[6],parent[5]["limits"])
        provision.verify_manifest(tail,manifest)
        t.require(read(self.base/"pilot-base.json")==parent[6]
                  and read(self.base/"tariff-evidence.json")==parent[7]
                  and (self.base/"cost.sqlite").is_symlink()
                  and (self.base/"cost.sqlite").resolve(strict=True)==(self.old/"cost.sqlite").resolve(strict=True)
                  and private_file(self.base/"start-usage").read_bytes()==private_file(self.old/"start-usage").read_bytes(),
                  "registration artifacts changed")
        return provision,tail

    def prepare_runtime(self,registration_sha,build=build_runtime):
        provision,tail=self.load(registration_sha)
        self.check_network()
        t.require(snapshot(self.old/"cost.sqlite",self.reader)==tail["opening"],"ledger changed")
        expected={"cost.sqlite","source-review.json","plan.json","pilot-base.json","tariff-evidence.json",
                  "matrix-manifest.json","start-usage"}
        t.require({p.name for p in self.base.iterdir()}==expected,"unexpected runtime artifacts")
        write_private_once(self.base/"runtime-preparing.json",dict(registrationSha=registration_sha))
        build(self.root,self.base,campaign="matrix3")
        ready=runtime_hashes(self.root,self.base,campaign="matrix3")
        write_private_once(self.base/"runtime-ready.json",dict(registrationSha=registration_sha,files=ready))
        sync_dir(self.base)

    def seal(self,index,registration_sha,window_sha,router,router_sha,asr,*,runtime_builder=None):
        from matrix_provision import load_tail_completed
        provision,tail=self.load(registration_sha)
        self.check_network()
        current=snapshot(self.old/"cost.sqlite",self.reader)
        t.require(t.hexsha(window_sha) and digest(current)==window_sha,"ledger changed")
        t.require(t.hexsha(router_sha) and sha(private_file(router))==router_sha,"router changed")
        t.require(private_file(asr)==self.ll/"lexical-study/model-attestation.json","invalid ASR path")
        ready=read(self.base/"runtime-ready.json")
        t.require(ready.get("registrationSha")==registration_sha
                  and ready.get("files")==runtime_hashes(self.root,self.base,campaign="matrix3"),"runtime changed")
        if runtime_builder is None:
            runtime=self.runtime_manifest(provision,tail,ready,router,router_sha,asr)
        else:
            runtime=runtime_builder(provision,tail,ready,router,router_sha,asr)
        t.runtime_binding(tail,runtime)
        completed=load_tail_completed(self.base,tail,provision,runtime,index)
        seal=provision.seal(tail,index,current,completed,runtime=runtime)
        # No block may be sealed twice or while any unproven start exists.
        t.require(not any(os.path.lexists(self.base/f"block-{index}.{ext}")
                          for ext in ("start","done","stop.json"))
                  and not os.path.lexists(self.base/f"approval-{index}.json"),"block already attempted")
        expected_slots={s for b in tail["blocks"][:index] for s in b["slots"]}
        t.require({p.name[:-6] for p in (self.base/"results").glob("*.start")}==expected_slots,
                  "unexpected slot starts")
        runtime_path=self.base/"runtime-manifest.json"
        if os.path.lexists(runtime_path):
            t.require(read(runtime_path)==runtime,"runtime manifest changed")
        else:
            t.require(index==0,"missing runtime manifest")
            write_private_once(runtime_path,runtime)
        write_private_once(self.base/f"approval-{index}.json",seal)
        sync_dir(self.base)
        return digest(seal)

    def runtime_manifest(self,provision,tail,ready,router,router_sha,asr):
        from latency_compare import verify_turbo
        from latency_voice_ops import verify_speech
        verify_turbo()
        verify_speech(self.root,provision.pilot)
        parity=self.ll/"baseline-parity"
        verify_speech(parity,provision.pilot)
        verify_worklet_assets(self.base,parity)
        review=read(self.base/"source-review.json")
        runtime=dict(**deep_fingerprint(),operatorSha=operator_hash(self.root,campaign="matrix3"),
            asr="turbo",asrAttestationSha=sha(asr),routerPath=str(router),routerSha=router_sha,
            sourceHashes=review["sources"],sourceTree=self.tree_hash(self.root,FOLDERS),
            parityTree=self.tree_hash(parity,FOLDERS),
            manifestFiles={n:sha(private_file(self.base/n)) for n in ("manifest-ui.json","manifest-setup.json")},
            runtimeReadySha=sha(private_file(self.base/"runtime-ready.json")),runtimeFiles=ready["files"],
            tariffEvidenceSha=sha(private_file(self.base/"tariff-evidence.json")),
            parityWeb=self.tree_hash(parity,("apps/courses-web/dist/index.html","apps/courses-web/dist/assets")),
            candidateWeb=self.tree_hash(self.base,("web-on/index.html","web-on/assets","web-off/index.html","web-off/assets")))
        t.runtime_binding(tail,runtime)
        return runtime


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    ops=parser.add_mutually_exclusive_group(required=True)
    for name in ("prepare","prepare-runtime","seal"): ops.add_argument("--"+name,action="store_true")
    for name in ("review","review-sha","window-sha","registration-sha","router","router-sha","asr"):
        parser.add_argument("--"+name)
    parser.add_argument("--generation",choices=("r1",),required=True)
    parser.add_argument("--block",type=int)
    args=parser.parse_args()
    supplied={k for k,v in vars(args).items() if v is not None and v is not False}
    required=({"prepare","review","review_sha","window_sha"} if args.prepare else
              {"prepare_runtime","registration_sha"} if args.prepare_runtime else
              {"seal","registration_sha","window_sha","router","router_sha","asr","block"})
    required.add("generation")
    if supplied!=required: parser.error("arguments do not match operation")
    from latency_runner import operator_lock
    with operator_lock():
        installer=TailInstaller(ROOT,LL,OLD,ledger,tree_hash,generation=args.generation)
        if args.prepare:
            value=installer.prepare(read(Path(args.review)),args.review_sha,args.window_sha)
            print("registration-sha",value)
        elif args.prepare_runtime:
            installer.prepare_runtime(args.registration_sha)
            print("Local runtime prepared; no approval or execution")
        else:
            value=installer.seal(args.block,args.registration_sha,args.window_sha,
                Path(args.router),args.router_sha,Path(args.asr))
            print("review-required approval-sha",value)


if __name__=="__main__":
    main()
