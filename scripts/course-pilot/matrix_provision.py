"""Offline provisioning for one immutable matrix. Never launches a runtime.

Prepare, inspect and seal are separate operator actions. The returned SHA is
reviewed independently and passed to matrix_cli; this module cannot execute it.
No retries, ledger writes, credential lookup or service management.
"""
import argparse
import json
import os
from pathlib import Path
import re
import stat
from uuid import uuid4

from coordinator import GlobalStop, ROUTES, digest
from latency_matrix import actions
from ledger_controller import TOTAL, config, snapshot, write_private_once
from matrix_lifecycle import WORKLET_SOURCE, operator_hash, operator_paths, private_file, sha, verify_worklet_assets
from ordered_coordinator import register_ordered, validate_ordered, validate_legacy_ordered

TARIFFS = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)
BLOCK_CAP = 6_500_000
FOLDERS = ("apps/courses-web/src","apps/courses-web/tests","services/common","services/courses",
           "services/memory","services/user_profile","services/agent-profile/src","services/voice-api/src",
           "services/voice-input/voice_input","packages","scripts/course-memory",
           "scripts/course-voice","scripts/course-pilot","package-lock.json",WORKLET_SOURCE)
EXTRA = ("scripts/course-matrix/owned_volume_cleanup.py",WORKLET_SOURCE,"apps/courses-web/tests/matrix-setup.ts","apps/courses-web/tests/matrix-fixture.ts","apps/courses-web/tests/live-dialogue.ts",
         "apps/courses-web/tests/live-fixtures.ts","apps/courses-web/tests/live-measure.ts",
         "scripts/course-pilot/latency-stack.sh","scripts/course-pilot/latency_memory.py",
         "scripts/course-pilot/latency_campaign.py","scripts/course-pilot/latency_diag_client.py")


def require(ok, reason):
    if not ok:
        raise GlobalStop(reason)


def hexsha(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def read(path):
    return json.loads(private_file(path).read_text())


def directory(path):
    path = Path(path)
    st = path.lstat()
    require(path.resolve(strict=True) == path and stat.S_ISDIR(st.st_mode)
            and st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700,
            "unsafe private directory")
    return path


def validate_policy(base, evidence, limits):
    require(base.get("total") == TOTAL and set(limits) == set(ROUTES)
            and base.get("googleRoute") == "google-vertex/global"
            and isinstance(base.get("fishVoice"), str)
            and re.fullmatch(r"[a-z0-9]+", base["fishVoice"]), "invalid policy")
    require(evidence.get("tariffs") == TARIFFS and evidence.get("freeApproved") is True,
            "unapproved tariffs")
    require(evidence.get("googleRoute") == base.get("googleRoute")
            and evidence.get("fishVoice") == base.get("fishVoice"), "route identity mismatch")
    expected = {}
    for route in ROUTES:
        p = base["profiles"].get(route) if route in ("G","X","F") else base.get(route)
        require(isinstance(p, dict) and type(p.get("perRequest")) is int
                and p["perRequest"] == TARIFFS[route], "tariff mismatch")
        require(type(p.get("maxBytes")) is int and 1 <= p["maxBytes"] <= 65536
                and isinstance(p.get("tariff"), str)
                and re.fullmatch(r"[A-Za-z0-9_-]{1,64}",p["tariff"]), "invalid route policy")
        expected[route] = {k:p[k] for k in ("perRequest","maxBytes","tariff")}
        require(isinstance(limits[route],dict) and set(limits[route]) == {"requests","microUsd"}
                and all(type(n) is int and n >= 0 for n in limits[route].values()),
                "invalid absolute limit")
    require(base["profiles"]["X"]["tariff"] == "dec24-xai-15"
            and 15 * base["profiles"]["X"]["maxBytes"] <= TARIFFS["X"],
            "unbounded xAI tariff")
    require(evidence.get("routes") == expected, "route evidence mismatch")



RUNTIME_FILES = ("manifest-ui.json","manifest-setup.json","trace-salt","memory/proxy",
                 "memory/password","native-pg/credentials.json","native-A/local.env","native-D/local.env")


def historical_parent(ll, expected_sha):
    """Read-only anchor. The supplied digest must be independently approved."""
    require(hexsha(expected_sha), "Invalid historical registration digest")
    old = directory(Path(ll) / "matrix1")
    reg = read(old / "matrix-manifest.json")
    require(digest(reg) == expected_sha and reg.get("schema") == 1,
            "Historical registration changed")
    plan = read(old / "plan.json")
    validate_legacy_ordered(plan)
    rows = read(old / "matrix-slots.json")
    require(rows == list(actions(plan["run"])) and reg.get("planSha") == plan["sha"]
            and reg.get("slotsSha") == digest(rows) == plan["actionSha"],
            "Historical plan changed")
    identity = dict(run=plan["run"], planSha=plan["sha"], slotsSha=digest(rows),
                    registrationSha=expected_sha)
    return identity, reg, rows


def verify_parent(ll, identity, limits, base_sha):
    expected, old, rows = historical_parent(ll, identity["registrationSha"])
    require(expected == identity and old.get("limits") == limits and old.get("baseSha") == base_sha
            and old.get("tariffs") == TARIFFS,
            "Historical ceilings or identity changed")
    return rows


def disjoint(rows, old_rows, run, old_run):
    require(run != old_run and not ({r["slot"] for r in rows} & {r["slot"] for r in old_rows})
            and not ({r["subject"] for r in rows} & {r["subject"] for r in old_rows})
            and not ({r["metadata"]["pair"] for r in rows} & {r["metadata"]["pair"] for r in old_rows}),
            "Revision overlaps historical identities")


def source_hashes(root, campaign="matrix2"):
    """Fingerprint actual installed paths before provisioning or sealing."""
    root=Path(root).resolve(strict=True)
    paths=operator_paths(campaign) | set(EXTRA) | {"scripts/course-pilot/matrix_provision.py"}
    if campaign=="matrix3":
        from matrix_tail import REVIEW_REQUIRED
        paths |= REVIEW_REQUIRED
    hashes={}
    for rel in sorted(paths):
        path=(root/rel).resolve(strict=True)
        require(path.is_relative_to(root), "source escape")
        hashes[rel]=sha(path)
    return hashes


def build_runtime(root, base, *, campaign="matrix2"):
    """Local provisioning only. No provider, router, stack or browser start.

    The stock native helpers briefly start their own fresh clusters to create
    roles/databases, then stop them. The caller owns the exclusive reservation.
    """
    import secrets
    import subprocess
    from uuid import uuid4
    from latency_diag import cluster, provision_courses
    from latency_provision import write_private
    import latency_native_memory as native
    from matrix_lifecycle import PORTS
    import socket

    require(campaign in ("matrix2","matrix3"),"invalid runtime campaign")
    source_hashes(root,campaign)
    require(campaign!="matrix3" or base.name=="matrix3-r1","invalid runtime directory")
    if campaign=="matrix3":
        from matrix_lifecycle import verify_docker_subnet
        verify_docker_subnet()
    for port in PORTS:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",port))
    for name in ("memory","review","credentials","results"):
        (base/name).mkdir(mode=0o700)
    for arm in ("A","D"):
        write_private(base/("hindsight-status-"+arm),"")
    for name, value in (("trace-salt",secrets.token_hex(32)),
                        ("memory/proxy",secrets.token_hex(32)),
                        ("memory/password",secrets.token_hex(24))):
        write_private(base/name,value)
    canonical = json.loads((root/"packages/courses-contracts/manifest.a1.json").read_text())
    require(canonical.get("edition") == "1", "unexpected canonical edition")
    setup = dict(canonical,edition="2")
    write_private_once(base/"manifest-ui.json",canonical)
    write_private_once(base/"manifest-setup.json",setup)
    previous = native.HOME,native.PORT
    try:
        native.HOME,native.PORT = base/"native-pg",20449
        native.prepare()
        cluster(native.HOME,native.PORT,False)
    finally:
        native.HOME,native.PORT = previous
    for arm,port in (("A",19749),("D",19949)):
        provision_courses(base/("native-"+arm),port)
    env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
    env.update(COURSES_LATENCY_ROOT=str(root),
        COURSES_LATENCY_DIAG="1",COURSES_TTS_COMPARE="1",COURSES_DIALOGUE_CAMPAIGN=campaign,
        COURSES_DIAG_OWNER=str(uuid4()),COURSES_LATENCY_NATIVE_MEMORY="1",
        COURSES_LATENCY_NATIVE_DSN_FILE=str(base/"native-pg/credentials.json"),
        PYTHONDONTWRITEBYTECODE="1")
    env["COURSES_MATRIX3_APPROVED" if campaign=="matrix3" else "COURSES_MATRIX_APPROVED"]="1"
    if campaign=="matrix3":
        env["COURSES_TTS_DIRECTORY"]=str(base)
        env["COURSES_MATRIX3_GENERATION"]="r1"
    memory_cmd=[str(root/".venv/bin/python"),str(root/"scripts/course-pilot/latency_memory.py")]
    if campaign=="matrix3":
        memory_cmd.append("--prepare-only")
    subprocess.run(memory_cmd,cwd=root,env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    for name, flag in (("web-on","1"),("web-off","0")):
        subprocess.run([str(root/"node_modules/.bin/vite"),"build","--outDir",str(base/name)],
            cwd=root/"apps/courses-web",env={**{k:env[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in env},
                "VITE_COURSES_LIVE_PREPARE":flag,"PYTHONDONTWRITEBYTECODE":"1"},
            check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        (base/name).chmod(0o700)


def runtime_hashes(root, base, *, campaign="matrix2"):
    canonical = json.loads((root/"packages/courses-contracts/manifest.a1.json").read_text())
    require(canonical.get("edition") == "1" and read(base/"manifest-ui.json") == canonical
            and read(base/"manifest-setup.json") == dict(canonical,edition="2"),
            "edition mismatch")
    require(json.loads((base.parent/"baseline-parity/packages/courses-contracts/manifest.a1.json").read_text()) == canonical,
            "baseline edition differs")
    for name in ("memory","review","credentials","results"):
        directory(base/name)
    for arm in ("A","D"):
        path=private_file(base/("hindsight-status-"+arm))
        require(path.stat().st_mode & 0o777 == 0o600, "unsafe observation file")
    for home in ("native-pg","native-A","native-D"):
        directory(base/home)
        require((base/home/"data").is_dir() and not os.path.lexists(base/home/"data/postmaster.pid"),
                "native cluster not stopped")
    for name in ("web-on/index.html","web-off/index.html","web-on/assets","web-off/assets"):
        require((base/name).exists(), "prepared web build missing")
    for name in RUNTIME_FILES:
        require((base/name).resolve(strict=True) == base/name, "runtime path escaped")
    for name in ("web-on","web-off"):
        directory(base/name)
        require(not any(p.is_symlink() for p in (base/name).rglob("*")), "linked web artifact")
    require(campaign in ("matrix2","matrix3"),"invalid runtime campaign")
    files=RUNTIME_FILES
    if campaign=="matrix3":
        require(base.name=="matrix3-r1","invalid runtime directory")
        files=files+tuple("memory/derived/"+name for name in
                           ("start.sh","serve.py","hindsight_run.py","proxy.py"))
    return {name:sha(private_file(base/name)) for name in files}

def deep_fingerprint():
    """Same external DeepTutor source/runtime fingerprint as the quality pilot."""
    from latency_voice_ops import deep_root
    from latency_block import tree_hash
    from latency_quality_ops import runtime_hash
    root=deep_root()
    require((root/"src").is_dir() and (root/"setup.py").is_file()
            and (root/"venv/bin/python").is_file(), "DeepTutor installation missing")
    return dict(deepTutor=tree_hash(root,("src","setup.py")),deepRuntime=runtime_hash(root))


class Provisioner:
    """Paths and read-only ledger adapter are explicit for isolated tests."""
    def __init__(self, root, ll, old, reader, tree_hash, op_hash, asr_verify, deep_verify=deep_fingerprint):
        self.root, self.ll, self.old = map(Path, (root, ll, old))
        self.base = self.ll / "matrix2"
        self.reader, self.tree_hash, self.op_hash, self.asr_verify = reader, tree_hash, op_hash, asr_verify
        self.deep_verify = deep_verify

    def inspect(self):
        s = snapshot(self.old / "cost.sqlite", self.reader)
        return dict(snapshot=s, sha=digest(s))

    def prepare(self, *, pilot, evidence, limits, expected_snapshot, parent_sha, run=None):
        """Create a new registration only. Any interrupted creation is quarantined."""
        from uuid import UUID
        require(hexsha(expected_snapshot), "invalid snapshot digest")
        directory(self.ll)
        s = self.inspect()["snapshot"]
        require(digest(s) == expected_snapshot, "ledger changed")
        validate_policy(pilot, evidence, limits)
        run = str(uuid4()) if run is None else run
        require(str(UUID(run)) == run, "invalid run")
        require(s["run"] == pilot.get("run"), "ledger run mismatch")
        parent, old, old_rows = historical_parent(self.ll, parent_sha)
        verify_parent(self.ll, parent, limits, digest(pilot))
        plan = register_ordered(run,TARIFFS,BLOCK_CAP,max_pairs=24,parent=parent)
        rows = list(actions(run))
        disjoint(rows, old_rows, run, parent["run"])
        validate_ordered(plan)
        require(len(rows) == 2016, "unexpected matrix size")
        # mkdir is exclusive. Never adopt an existing directory, even an empty one.
        self.base.mkdir(mode=0o700)
        directory(self.base)
        (self.base/"cost.sqlite").symlink_to((self.old/"cost.sqlite").resolve(strict=True))
        write_private_once(self.base/"plan.json",plan)
        write_private_once(self.base/"matrix-slots.json",rows)
        write_private_once(self.base/"pilot-base.json",pilot)
        write_private_once(self.base/"tariff-evidence.json",evidence)
        # The existing lifecycle checks the exact opening bytes.
        opening = (self.old/"start-usage").read_bytes()
        fd = os.open(self.base/"start-usage",os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as f:
            f.write(opening); f.flush(); os.fsync(f.fileno())
        registration = dict(schema=2, parent=parent, planSha=plan["sha"], slotsSha=digest(rows),
                            baseSha=digest(pilot), limits=limits, tariffs=TARIFFS,
                            evidenceSha=sha(self.base/"tariff-evidence.json"),
                            openingSha=sha(self.base/"start-usage"), initial=s)
        write_private_once(self.base/"matrix-manifest.json",registration)
        return digest(registration)

    def prepare_runtime(self, registration_sha, build=build_runtime):
        """Explicit nonpaid stage. Failure leaves a permanent preparing marker."""
        reg,plan,_ = self.registration(registration_sha)
        require(self.inspect()["sha"] == digest(reg["initial"]), "ledger changed")
        self.boundary(plan,0)
        expected = {"cost.sqlite","plan.json","matrix-slots.json","pilot-base.json",
                    "tariff-evidence.json","start-usage","matrix-manifest.json"}
        require({p.name for p in self.base.iterdir()} == expected, "unexpected preparation artifacts")
        write_private_once(self.base/"runtime-preparing.json",dict(registrationSha=registration_sha))
        build(self.root,self.base)
        files=runtime_hashes(self.root,self.base)
        write_private_once(self.base/"runtime-ready.json",dict(registrationSha=registration_sha,files=files))

    def registration(self, expected):
        require(hexsha(expected), "invalid registration digest")
        directory(self.base)
        reg = read(self.base/"matrix-manifest.json")
        require(digest(reg) == expected and reg.get("schema") == 2, "registration changed")
        plan = read(self.base/"plan.json")
        validate_ordered(plan)
        rows = read(self.base/"matrix-slots.json")
        pilot = read(self.base/"pilot-base.json")
        evidence = read(self.base/"tariff-evidence.json")
        validate_policy(pilot,evidence,reg["limits"])
        require(reg.get("parent") == plan.get("parent"), "Historical binding changed")
        old_rows = verify_parent(self.ll, plan["parent"], reg["limits"], digest(pilot))
        disjoint(rows, old_rows, plan["run"], plan["parent"]["run"])
        require(plan["tariffs"] == TARIFFS and reg["tariffs"] == TARIFFS
                and reg["planSha"] == plan["sha"] and rows == list(actions(plan["run"]))
                and reg["slotsSha"] == digest(rows) == plan["actionSha"]
                and reg["baseSha"] == digest(pilot)
                and reg["evidenceSha"] == sha(self.base/"tariff-evidence.json")
                and reg["openingSha"] == sha(self.base/"start-usage") == sha(self.old/"start-usage")
                and (self.base/"cost.sqlite").is_symlink()
                and (self.base/"cost.sqlite").resolve(strict=True) == (self.old/"cost.sqlite").resolve(strict=True),
                "registration artifacts changed")
        return reg,plan,pilot

    def boundary(self, plan, index):
        require(type(index) is int and 0 <= index < len(plan["blocks"]), "invalid block")
        # A failed or partial block is never restarted. All predecessors must
        # have matching durable start/done records, with no gaps or exclusions.
        for i,b in enumerate(plan["blocks"]):
            start, done = self.base/f"block-{i}.start", self.base/f"block-{i}.done"
            if i < index:
                s,d = read(start),read(done)
                slots = [slot for stage in b["stages"] for slot in stage["slots"]]
                require(s.get("sha") == plan["sha"] and s.get("slots") == slots
                        and s.get("upper") == b["upper"] and d.get("sha") == plan["sha"]
                        and d.get("status") == "reconciled", "predecessor unproven")
            else:
                require(not os.path.lexists(start) and not os.path.lexists(done)
                        and not os.path.lexists(self.base/f"approval-{i}.json"),
                        "block already sealed or attempted")
        require(not list(self.base.glob("excluded-*.json")), "excluded group")
        for i in range(index):
            prior=read(self.base/f"approval-{i}.json")
            require(prior.get("planSha") == plan["sha"] and prior.get("block") == i,
                    "previous approval mismatch")
        for slot in plan["blocks"][index]["stages"]:
            for s in slot["slots"]:
                require(not os.path.lexists(self.base/"results"/(s+".start")), "slot already attempted")

    def seal(self, *, index, registration_sha, snapshot_sha, router, router_sha, asr_attestation):
        """Write exactly one reviewable manifest; never approve or start it."""
        require(hexsha(snapshot_sha) and hexsha(router_sha), "invalid evidence digest")
        reg,plan,pilot = self.registration(registration_sha)
        self.boundary(plan,index)
        s = self.inspect()["snapshot"]
        require(digest(s) == snapshot_sha, "ledger changed")
        if index == 0:
            require(s == reg["initial"], "initial billing boundary changed")
        ready=read(self.base/"runtime-ready.json")
        require(ready.get("registrationSha") == registration_sha
                and ready.get("files") == runtime_hashes(self.root,self.base), "runtime artifacts changed")
        block = plan["blocks"][index]
        # Uses the same cumulative config calculation as LedgerController.
        config(pilot,s,block["upper"],TARIFFS,plan["blockCap"],reg["limits"])
        router = private_file(router).resolve(strict=True)
        require(sha(router) == router_sha, "router fingerprint mismatch")
        asr = private_file(asr_attestation)
        self.asr_verify()
        require(asr.resolve(strict=True) == self.ll/"lexical-study/model-attestation.json",
                "ASR attestation location mismatch")
        parity = self.ll/"baseline-parity"
        verify_worklet_assets(self.base, parity)
        from latency_voice_ops import verify_speech
        verify_speech(self.root,pilot)
        verify_speech(parity,pilot)
        for root in (self.root,parity):
            require(root.is_dir() and all((root/p).exists() for p in FOLDERS),
                    "incomplete runtime tree")
        for p in ("web-on/index.html","web-off/index.html","web-on/assets","web-off/assets"):
            require((self.base/p).exists(), "prepared web build missing")
        hashes = source_hashes(self.root)
        deep=self.deep_verify()
        require(set(deep) == {"deepTutor","deepRuntime"} and all(hexsha(v) for v in deep.values()),
                "invalid DeepTutor fingerprint")
        manifest = dict(**deep,campaign="matrix2",parent=reg["parent"],runtimeFiles=ready["files"],runtimeReadySha=sha(self.base/"runtime-ready.json"),
            manifestFiles={name:sha(self.base/name) for name in ("manifest-ui.json","manifest-setup.json")},
            operatorSha=self.op_hash(),asr="turbo",asrAttestationSha=sha(asr),
            planSha=plan["sha"],block=index,tariffs=TARIFFS,limits=reg["limits"],baseSha=digest(pilot),
            routerPath=str(router),routerSha=router_sha,sourceHashes=hashes,
            tariffEvidenceSha=reg["evidenceSha"],baseline=s,sourceTree=self.tree_hash(self.root,FOLDERS),
            parityTree=self.tree_hash(parity,FOLDERS),
            parityWeb=self.tree_hash(parity,("apps/courses-web/dist/index.html","apps/courses-web/dist/assets")),
            candidateWeb=self.tree_hash(self.base,("web-on/index.html","web-on/assets","web-off/index.html","web-off/assets")))
        if index:
            first=read(self.base/"approval-0.json")
            # Only the per-block number and reconciled ledger snapshot may vary.
            stable=lambda m: {k:v for k,v in m.items() if k not in ("block","baseline")}
            require(stable(first) == stable(manifest), "sealed campaign changed between blocks")
        write_private_once(self.base/f"approval-{index}.json",manifest)
        return digest(manifest)


def load_failed_tail_parent(ll):
    """Read-only proof of the exact unstarted Matrix3 generation.

    A block claim is not a slot start. Any slot artifact, completion, changed
    seal, or changed historical plan permanently closes the r1 path.
    """
    import matrix_tail as t
    base=directory(Path(ll)/"matrix3")
    pin=t.R1_FAILED_PARENT
    plan=read(base/"plan.json")
    registration=read(base/"matrix-manifest.json")
    seal=read(base/"approval-0.json")
    claim=read(base/"block-0.start")
    runtime=read(base/"runtime-manifest.json")
    require(digest(plan["id"])==pin["idSha"] and plan.get("sha")==pin["planSha"]
            and digest({k:v for k,v in plan.items() if k!="sha"})==plan["sha"]
            and digest(plan)==pin["planFileSha"]
            and digest(registration)==pin["registrationSha"]
            and registration.get("planSha")==plan["sha"]
            and digest(seal)==pin["approvalSha"] and seal.get("planSha")==plan["sha"]
            and t.runtime_binding(plan,runtime)==pin["runtimeSha"]
            and seal.get("runtimeSha")==pin["runtimeSha"]
            and digest(claim)==pin["claimSha"] and claim==t.block_claim(plan,seal)
            and digest(read(base/"runtime-ready.json"))==pin["runtimeReadySha"]
            and digest(read(base/"source-review.json"))==pin["reviewSha"],
            "failed generation evidence changed")
    require({p.name for p in base.glob("block-*.start")}=={"block-0.start"}
            and not list(base.glob("block-*.done"))
            and not list(base.glob("block-*.stop.json"))
            and {p.name for p in base.glob("approval-*.json")}=={"approval-0.json"}
            and not list(directory(base/"results").iterdir()),
            "failed generation has slot or completion evidence")
    return dict(pin)


def load_tail_parent(ll, tree_hash):
    """Read the sealed parent and its exact three consumed outcomes only."""
    import matrix_tail as t
    ll=Path(ll)
    base=directory(ll/"matrix2")
    plan=read(base/"plan.json")
    registration=read(base/"matrix-manifest.json")
    approval=read(base/"approval-0.json")
    rows=read(base/"matrix-slots.json")
    require(digest(rows)==plan["actionSha"] and rows==list(actions(plan["run"])),
            "parent stimuli changed")
    frozen=ll/"matrix-audit/frozen-d2/tree"
    require(tree_hash(frozen,FOLDERS)==t.D2_TREE
            and tree_hash(ll/"baseline-parity",FOLDERS)==t.A_TREE,"parent tree changed")
    for rel,expected in approval["sourceHashes"].items():
        require(not Path(rel).is_absolute() and ".." not in Path(rel).parts,"unsafe parent source")
        path=frozen/rel
        if not path.is_file(): path=ll/"matrix-audit/frozen-d2/supplement"/rel
        require(path.resolve(strict=True).is_relative_to((ll/"matrix-audit/frozen-d2").resolve())
                and sha(path)==expected,"parent source changed")
    order=[slot for b in plan["blocks"] for st in b["stages"] for slot in st["slots"]]
    claim=read(base/"block-0.start")
    require(claim.get("sha")==t.PARENT_PLAN
            and claim.get("slots")==[s for st in plan["blocks"][0]["stages"] for s in st["slots"]]
            and len(list(base.glob("block-*.start")))==1
            and not list(base.glob("block-*.done")),"parent block state changed")
    results=directory(base/"results")
    require({p.name for p in results.glob("*.start")}=={s+".start" for s in order[:3]},
            "parent starts changed")
    evidence={}
    names=set()
    for slot in order[:3]:
        paths=[results/(slot+".start"),results/(slot+".json"),
               results/(slot+".accounting.json"),results/(slot+".classification.json")]
        result=read(paths[1])
        require(result.get("slot")==slot and result.get("bindingVerified") is True
                and result.get("semanticState")=="unavailable"
                and read(paths[3])==dict(safety="clear",evidence="dialogue_unproven",browserOutcome="ok"),
                "parent outcome changed")
        for path in paths:
            evidence[path.name]=sha(private_file(path))
            names.add(path.name)
    require({p.name for p in results.iterdir()}==names,"unexpected parent outcome")
    later=ll/"quality2"
    require(sha(private_file(later/"seal.json"))=="969942db05727e83ce21ee73b895d4be72b88fe4cb1cf65a2c25eaaeac9ea30e"
            and sha(private_file(later/"plan.json"))=="3a1b4270ed5a6837afeb7b9b7a70f6628dac2abe5c7ed792d697d2bb50d9a953",
            "historical W82 anchor changed")
    baseline=read(later/"plan.json")["baseline"]
    parent,by,order=t.parent_binding(plan,registration,approval,evidence,baseline)
    pilot=read(base/"pilot-base.json")
    tariffs=read(base/"tariff-evidence.json")
    require(digest(pilot)==registration["baseSha"]
            and sha(private_file(base/"tariff-evidence.json"))==registration["evidenceSha"],
            "parent tariff evidence changed")
    validate_policy(pilot,tariffs,registration["limits"])
    return parent,plan,by,order,baseline,registration,pilot,tariffs


def measure_tail_review(root, review, expected_sha, tree_hash):
    """Measure reviewed source on disk; the expected review SHA comes from outside."""
    import matrix_tail as t
    root=Path(root).resolve(strict=True)
    require(isinstance(review,dict) and isinstance(review.get("sources"),dict),"invalid review")
    actual={}
    for rel in review["sources"]:
        require(isinstance(rel,str) and not Path(rel).is_absolute() and ".." not in Path(rel).parts,
                "unsafe review path")
        path=(root/rel).resolve(strict=True)
        require(path==root/rel and path.is_relative_to(root) and path.is_file(),"linked review source")
        actual[rel]=sha(path)
    required=source_hashes(root,"matrix3")
    require(all(actual.get(k)==v for k,v in required.items()),"incomplete Matrix3 source review")
    return t.review_binding(review,expected_sha,actual_tree=tree_hash(root,FOLDERS),
                            actual_parity=tree_hash(Path.home()/".local/share/persea-tts-pilot/ll5/baseline-parity",FOLDERS),
                            actual_sources=actual)


class TailProvision:
    """In-memory Matrix3 provision/seal checks. No filesystem writes or live CLI.

    Source review SHA and fresh ledger snapshot must come from independent
    operator evidence. The latter must be captured after a stopped drain under
    the shared lock. This class cannot establish either fact by itself.
    """
    def __init__(self, parent_data, candidate_binding, pilot, limits):
        self.parent,self.plan,self.by,self.order,self.baseline,self.registration,base,tariffs=parent_data
        self.candidate=candidate_binding
        require(pilot==base and limits==self.registration["limits"],"parent policy mismatch")
        validate_policy(pilot,tariffs,limits)
        self.pilot,self.limits=pilot,limits

    def plan_for(self, campaign_id, opening, *, generation=None, failed_parent=None):
        import matrix_tail as t
        return t.propose(campaign_id,self.parent,self.candidate,self.plan,self.by,self.order,opening,
                         generation=generation,failed_parent=failed_parent)

    def verify(self, tail):
        import matrix_tail as t
        return t.validate_tail(tail,self.parent,self.candidate,self.plan,self.by,self.order)

    def manifest(self, tail):
        self.verify(tail)
        manifest=dict(schema=3,campaign="matrix3",id=tail["id"],planSha=tail["sha"],
                    parentSha=digest(self.parent),candidate=self.candidate,
                    billingRun=tail["billingRun"],limitsSha=digest(self.limits),
                    pilotSha=digest(self.pilot),baselineSha=digest(self.baseline))
        if tail.get("generation")=="r1":
            manifest.update(generation="r1",failedParentSha=digest(tail["failedParent"]))
        return manifest

    def verify_manifest(self, tail, manifest):
        require(manifest==self.manifest(tail),"tail registration changed")

    def seal(self, tail, index, snapshot, completed, *, runtime, active=None):
        import matrix_tail as t
        self.verify(tail)
        require(self.pilot["run"]==tail["billingRun"] and self.limits==self.registration["limits"],
                "shared billing policy changed")
        t.verify_snapshot(tail["opening"],tail,self.baseline)
        previous=tail["opening"]
        require(t.verify_progress(tail,completed,active)==index,"unproven progress")
        for i,receipt in enumerate(completed):
            t.verify_snapshot(receipt["snapshot"],tail,self.baseline,previous,tail["blocks"][i]["upper"])
            previous=receipt["snapshot"]
        require(previous==snapshot,"current snapshot changed")
        return t.seal_manifest(tail,index,self.baseline,snapshot,self.limits,self.pilot,completed,runtime=runtime,active=active)

def load_tail_completed(base, tail, provision, runtime, index):
    """Read and verify the exact durable Matrix3 receipt chain before block index.

    A stop receipt is an attestation by the lifecycle after its real ownership,
    port, process, drain and resource checks. The lifecycle must still verify
    current quiescence. A missing record never permits a replay.
    """
    import matrix_tail as t
    from latency_matrix import decode_action
    base=directory(base)
    require(type(index) is int and 0<=index<=len(tail["blocks"]),"invalid progress index")
    provision.verify(tail)
    t.runtime_binding(tail,runtime)
    completed=[]
    previous=tail["opening"]
    for i in range(index):
        block=tail["blocks"][i]
        seal=t.seal_at_boundary(tail,i,provision.baseline,previous,provision.limits,
                                provision.pilot,completed[-1] if completed else None,runtime=runtime)
        require(read(base/f"approval-{i}.json")==seal,"historical tail approval changed")
        claim=read(base/f"block-{i}.start")
        require(claim==t.block_claim(tail,seal),"historical block claim changed")
        receipt_hashes=[]
        totals=dict.fromkeys(ROUTES,0)
        prior_accounting=previous
        for slot in block["slots"]:
            row=provision.by[slot]
            start=read(base/"results"/(slot+".start"))
            require(start==dict(planSha=tail["sha"],approvalSha=digest(seal),
                                slot=slot,subject=row["subject"]),"historical slot claim changed")
            result_path=base/"results"/(slot+".json")
            accounting_path=base/"results"/(slot+".accounting.json")
            classification_path=base/"results"/(slot+".classification.json")
            receipt=read(base/"results"/(slot+".receipt.json"))
            result=read(result_path)
            classification=read(classification_path)
            require(set(receipt)=={"schema","planSha","approvalSha","slot","subject","arm",
                                   "dispatchDelta","afterAction","resultSha","accountingSha","classificationSha"}
                and receipt["schema"]==3 and receipt["planSha"]==tail["sha"]
                and receipt["approvalSha"]==digest(seal) and receipt["slot"]==slot
                and receipt["subject"]==row["subject"] and receipt["arm"]==row["metadata"]["version"]
                and receipt["resultSha"]==sha(private_file(result_path))
                and receipt["accountingSha"]==sha(private_file(accounting_path))
                and receipt["classificationSha"]==sha(private_file(classification_path)),
                "historical slot receipt changed")
            require(result.get("slot")==slot and classification.get("safety")=="clear",
                    "unproven slot outcome")
            decoded=decode_action(row,result.get("stdout"),result.get("semanticState"))
            require(not decoded.get("decodeReason") and decoded.get("browserOutcome") in
                    ("ok","cancelled","timeout","lost","text")
                    and classification.get("browserOutcome")==decoded.get("browserOutcome"),
                    "unclassified slot")
            if decoded["browserOutcome"] in ("ok","cancelled"):
                require(result.get("bindingVerified") is True,"missing slot binding")
            from live_metrics import intervals
            metrics=intervals(decoded) if decoded["browserOutcome"] in ("ok","cancelled") else {}
            kind=row["metadata"]["kind"]
            if kind=="feedback":
                evidence="feedback_measured" if all(k in metrics for k in ("C1","C2","C3")) else "feedback_unproven"
            elif kind=="interrupt":
                evidence="interrupt_measured" if "C5" in metrics else "interrupt_unproven"
            else:
                evidence=("dialogue_measured" if decoded.get("semanticMatch") is True
                    and decoded.get("fullCursor") is True and decoded.get("memory")=="ready"
                    and decoded.get("semanticState") in ("ready","empty") and "C4" in metrics
                    else "dialogue_unproven")
            require(classification==dict(safety="clear",evidence=evidence,
                    browserOutcome=decoded["browserOutcome"]),"classification mismatch")
            delta=receipt["dispatchDelta"]
            bound=t.sum_upper([slot],provision.by,revision=2)
            require(isinstance(delta,dict) and set(delta)==set(ROUTES)
                    and all(type(delta[k]) is int and 0<=delta[k]<=bound[k] for k in ROUTES),
                    "slot dispatch bounds")
            profile=row["metadata"]["profile"]
            require(not any(delta[k] for k in ("G","X","F") if k!=profile)
                    and (profile=="L" or decoded["browserOutcome"] not in ("ok","cancelled")
                         or delta[profile]>=1),"voice dispatch binding")
            for k in ROUTES: totals[k]+=delta[k]
            # The runner's first accounting file precedes the action drain.
            # Billing through may lag last, and reservations may later settle
            # downward. The post-drain envelope is the authoritative boundary.
            accounting=read(accounting_path)
            post=receipt["afterAction"]
            expected={k:previous["counts"][k]+totals[k] for k in ROUTES}
            prior_counts=prior_accounting["counts"]
            require(isinstance(post,dict) and set(post)=={"counts","spent","through","last"}
                    and isinstance(post["counts"],dict)
                    and all(type(n) is int and n>=0 for n in post["counts"].values())
                    and post["counts"]=={k:n for k,n in expected.items() if n}
                    and all(type(post[k]) is int and post[k]>=0 for k in ("spent","through","last"))
                    and post["spent"]<=t.TOTAL and post["last"]>=prior_accounting["last"]
                    and post["through"]>=prior_accounting["through"]
                    and post["through"]<=post["last"]
                    and post["spent"]<=prior_accounting["spent"]+t.hold(bound,t.TARIFFS),
                    "post-drain accounting mismatch")
            if accounting!={"status":"unknown"}:
                require(set(accounting)=={"counts","spent","through","last"}
                        and isinstance(accounting["counts"],dict)
                        and set(accounting["counts"])<=set(ROUTES)
                        and all(not n or k in accounting["counts"] for k,n in prior_counts.items())
                        and all(type(n) is int and prior_counts.get(k,0)<=n<=post["counts"].get(k,0)
                                for k,n in accounting["counts"].items())
                        and all(type(accounting[k]) is int and accounting[k]>=0
                                for k in ("spent","through","last"))
                        and accounting["spent"]<=t.TOTAL
                        and prior_accounting["last"]<=accounting["last"]<=post["last"]
                        and prior_accounting["through"]<=accounting["through"]<=post["through"]
                        and accounting["through"]<=accounting["last"],"pre-drain accounting mismatch")
            prior_accounting=post
            receipt_hashes.append(digest(receipt))
        done=read(base/f"block-{i}.done")
        stop=read(base/f"block-{i}.stop.json")
        require(set(done)=={"schema","planSha","approvalSha","index","slots","status","snapshot",
                            "receiptsSha","stopSha"} and done["schema"]==3
                and done["planSha"]==tail["sha"] and done["approvalSha"]==digest(seal)
                and done["index"]==i and done["slots"]==block["slots"]
                and done["status"]=="reconciled" and done["receiptsSha"]==digest(receipt_hashes)
                and done["stopSha"]==digest(stop),"block completion changed")
        require(stop==dict(schema=3,planSha=tail["sha"],approvalSha=digest(seal),index=i,
            processes="stopped",ports="released",containers="stopped",postgres="stopped",
            pending=0,snapshotSha=digest(done["snapshot"])),"stop evidence changed")
        after=done["snapshot"]
        require(after["through"]>=prior_accounting["through"]
                and after["last"]>=prior_accounting["last"],"final accounting regression")
        t.verify_snapshot(after,tail,provision.baseline,previous,block["upper"])
        require(all(after["counts"][k]-previous["counts"][k]==totals[k] for k in ROUTES),
                "unattributed dispatch")
        completed.append(dict(index=i,sha=tail["sha"],slots=block["slots"],
                              status="reconciled",snapshot=after))
        previous=after
    return completed


def installed():
    from latency_block import ROOT, LL, OLD, ledger, tree_hash
    from latency_compare import verify_turbo
    return Provisioner(ROOT,LL,OLD,ledger,tree_hash,operator_hash,verify_turbo)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    for name in ("check","inspect","prepare","prepare-runtime","seal"):
        group.add_argument("--"+name,action="store_true")
    for name in ("pilot","evidence","limits","router","asr-attestation","snapshot-sha","parent-sha",
                 "registration-sha","router-sha"):
        parser.add_argument("--"+name)
    parser.add_argument("--block",type=int)
    args = parser.parse_args()
    supplied = {k for k,v in vars(args).items() if v is not None and v is not False}
    required = ({"check"} if args.check else {"inspect"} if args.inspect else
                {"prepare_runtime","registration_sha"} if args.prepare_runtime else
                {"prepare","pilot","evidence","limits","snapshot_sha","parent_sha"} if args.prepare else
                {"seal","block","registration_sha","snapshot_sha","router","router_sha","asr_attestation"})
    if supplied != required:
        parser.error("arguments must match the selected operation exactly")
    if args.check:
        plan = register_ordered("00000000-0000-4000-8000-000000000001",TARIFFS,BLOCK_CAP,max_pairs=24,
                              parent=dict(run="00000000-0000-4000-8000-000000000002",
                                          planSha="0"*64,slotsSha="0"*64,registrationSha="0"*64))
        validate_ordered(plan)
        print(json.dumps(dict(mode="offline", blocks=len(plan["blocks"]), slots=len(list(actions(plan["run"]))))))
        return
    p = installed()
    if args.inspect:
        state=p.inspect()
        s=state["snapshot"]
        print(json.dumps(dict(sha=state["sha"],counts=s["counts"],spent=s["spent"],through=s["through"],last=s["last"]),sort_keys=True))
    elif args.prepare:
        from latency_runner import operator_lock
        with operator_lock():
            value = p.prepare(pilot=read(args.pilot),evidence=read(args.evidence),limits=read(args.limits),
                              expected_snapshot=args.snapshot_sha,parent_sha=args.parent_sha)
        print("registration-sha",value)
    elif args.prepare_runtime:
        from latency_runner import operator_lock
        with operator_lock():
            p.prepare_runtime(args.registration_sha)
        print("Local runtime prepared; no approval or execution")
    else:
        from latency_runner import operator_lock
        with operator_lock():
            value = p.seal(index=args.block,registration_sha=args.registration_sha,
                           snapshot_sha=args.snapshot_sha,router=args.router,router_sha=args.router_sha,
                           asr_attestation=args.asr_attestation)
        print("review-required approval-sha",value)


if __name__ == "__main__":
    main()
