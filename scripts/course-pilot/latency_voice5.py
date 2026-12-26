"""Candidate AT-03 admission checks. No registration or service actions."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from uuid import UUID

# Source approval is external to the hashed source tree.
D1_TREE = "2b0ffd8f154de13ff46efd9302ad5d92921bd6a0be8d7b06e1ef4e44df43250e"
FOURTH = {
    "seal.json": "518e2617c64b1fc5c38c4e3cbeb32a0e8ddd4af3a5f16c24f40011fda04af1ca",
    "plan.json": "41c0836d3b68c576818c51aa5ac340d969a1c710358109bad64795bcacd68268",
    "A.accounting.json": "f24e19a5048612ced7dee1e3c23e44768c85f5532effc7d297d9e7f7b8b1a310",
    "A.browser-failure.json": "2d56837ad92fa38440b77a48d19d4369a6a7c0f4a0e2d0ce1e29e68d4ae5ea90",
    "A.failure.json": "487c9be52b5829cb3d19465b1c341cc4ffb5b05f8acbee43efeb7e5bde692722",
    "quarantine.json": "4b86720998283a563329ff55202eec3baebc9acab918edb6ac5563324e4e9d9d",
    "A.started.json": "9c923c504b1d3232400c8e9df1be618dfa610bc804c14d1ed7b37f23968c91b2",
    "arm-A.boundary.json": "acd1b199e63476672d99fe7a2cc6e9212529eef17c07b733e7a448e46c870079",
}
ARM = dict(G=3, X=3, F=3, tutor=38, grader=6, memory=128)
TARIFF = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)
LIMIT = 10_000_000
FOLDERS = (
    "apps/courses-web/src","apps/courses-web/tests","services/common","services/courses",
    "services/memory","services/user_profile","services/agent-profile/src","services/voice-api/src",
    "services/voice-input/voice_input","packages","scripts/course-memory","scripts/course-voice",
    "scripts/course-pilot","package-lock.json","apps/voice-web/public/capture-worklet.js",
)
SUPPLEMENTS = ("scripts/course-matrix","scripts/course-matrix-report")
REVIEW_FILES = {
    "services/voice-api/src/course-live.ts": "c19190854df99bd9481f0bf19c744728bf98db964929f3e48eb1be2b046b5370",
    "services/voice-api/tests/course-live-order.test.ts": "81915596b54cc1ee9ec2144e515244520edfd4b93fbe8e839546bc17b761c2fa",
    "scripts/course-pilot/latency_window_evidence.py": None,
    "deploy/postgres/provision.sh": None,
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def private_dir(path):
    path = Path(path)
    st = path.lstat()
    if path.resolve(strict=True) != path or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Unsafe private directory")


def read_file(path):
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("Unsafe private file")
        return stream.read()


def lineage(ll):
    # Existing validators pin the first three attempts, including the source archive.
    from latency_voice4 import previous_evidence
    ll = Path(ll)
    private_dir(ll)
    earlier = previous_evidence(ll)
    base = ll / "voice-memory4"
    private_dir(base)
    if not (base / "quarantine.start").is_file() or any((base / p).exists() for p in ("D.started.json", "D.approved.start")):
        raise ValueError("Fourth attempt is not quarantined")
    for name, expected in FOURTH.items():
        if hashlib.sha256(read_file(base / name)).hexdigest() != expected:
            raise ValueError("Fourth attempt changed")
    if json.loads(read_file(base / "quarantine.json")) != dict(lastArm="A", status="unproven"):
        raise ValueError("Unexpected fourth outcome")
    fourth_plan = json.loads(read_file(base / "plan.json"))
    if fourth_plan.get("predecessor") != earlier:
        raise ValueError("Broken fourth lineage")
    return dict(earlier, **{"voice-memory4": dict(FOURTH)})


def identities(plan):
    def uid(value):
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError("Invalid identity")
        return value
    ids = [uid(plan["run"])]
    if len(plan["slots"]) != 2 or {s["arm"] for s in plan["slots"]} != {"A", "D"}:
        raise ValueError("Invalid arms")
    for row in plan["slots"]:
        if row["run"] != plan["run"]:
            raise ValueError("Wrong run")
        ids.extend((uid(row["slot"]), uid(row["subject"])))
    if set(plan["voices"]) != {"A", "D"}:
        raise ValueError("Invalid voices")
    for arm in "AD":
        slots = plan["voices"][arm]["slots"]
        if len(slots) != 24:
            raise ValueError("Invalid voice slots")
        ids.extend(uid(s) for s in slots)
    if len(ids) != len(set(ids)):
        raise ValueError("Repeated identity")
    return set(ids)


def fresh(plan, previous_plans):
    current = identities(plan)
    for old in previous_plans:
        if current & identities(old):
            raise ValueError("Reused identity")


def valid_sha(value):
    return isinstance(value,str) and len(value)==64 and all(c in "0123456789abcdef" for c in value)


def selected_source(approval, ll):
    if not valid_sha(approval):
        raise ValueError("Explicit D2 source approval SHA required")
    base=Path(ll)/"matrix-audit"
    private_dir(base)
    raw=read_file(base/"voice5-source-approval.json")
    if hashlib.sha256(raw).hexdigest()!=approval:
        raise ValueError("Source approval changed")
    pin=json.loads(raw)
    if (not isinstance(pin,dict) or set(pin)!={"tree","manifest","parity","parityManifest","review"}
        or not all(valid_sha(pin[k]) for k in ("tree","manifest","parity","parityManifest"))
        or pin["tree"]==D1_TREE):
        raise ValueError("Invalid D2 pin")
    review=pin["review"]
    if (not isinstance(review,dict) or set(review)!={"reviewer","verdict","tree","checks"}
        or review["reviewer"]!="Astra" or review["verdict"]!="approved" or review["tree"]!=pin["tree"]
        or not isinstance(review["checks"],dict) or set(review["checks"])!=set(REVIEW_FILES)
        or any(not valid_sha(review["checks"][k]) or (v is not None and review["checks"][k]!=v)
               for k,v in REVIEW_FILES.items())):
        raise ValueError("Invalid D2 pin")
    return pin


def genesis(source, predecessor, baseline, nominal, scenario, approval):
    if not valid_sha(approval) or set(source)!={"tree","manifest","parity","parityManifest","review"}:
        raise ValueError("Unapproved source")
    if set(predecessor) != {f"voice-memory{i}" for i in range(1, 5)}:
        raise ValueError("Incomplete lineage")
    if set(nominal)!=set(ARM) or any(type(n) is not int or n<0 for n in nominal.values()):
        raise ValueError("Invalid nominal basis")
    return digest(dict(version="voice-memory5", source=source, sourceApproval=approval, predecessor=predecessor,
                       baseline=baseline, nominal=nominal, scenario=scenario,
                       armUpper=ARM, tariffs=TARIFF, total=LIMIT))


def admission(snapshot, cfg, arm, used):
    if arm not in ("A", "D") or cfg["total"] != LIMIT:
        raise ValueError("Invalid admission")
    from latency_voice_ops import admit_arm
    return admit_arm(snapshot, cfg, TARIFF, ARM, used)


def cleanup_pg(name, owner, armed, provision, *, drain_proven, run=None):
    # No deletion of anonymous volumes on an unproven drain.
    if type(drain_proven) is not bool:
        raise ValueError("Explicit drain evidence required")
    helper=shared_cleanup_module(provision.parents[2])
    return helper.cleanup_pg(name,owner,armed,provision,run,preserve=not drain_proven)


def verify_snapshot(base, *, tree, manifest):
    """Verify a pinned snapshot including its complete inventoried source groups."""
    private_dir(base)
    raw = read_file(Path(base) / "manifest.json")
    if hashlib.sha256(raw).hexdigest() != manifest:
        raise ValueError("Source manifest changed")
    data = json.loads(raw)
    if data.get("format") != 1 or data.get("treeHash") != tree:
        raise ValueError("Source tree changed")
    if tuple(data.get("folders",()))!=FOLDERS or set(data.get("supplements",{}))!=set(SUPPLEMENTS):
        raise ValueError("Unexpected source inventory scope")
    suffix = {".py", ".ts", ".tsx", ".js", ".mjs", ".sh", ".json", ".sql", ".css", ".html"}
    skip = {".venv", "node_modules", "__pycache__", ".git", "dist"}
    groups = [("tree", data["folders"], tree)]
    groups += [("supplement", [folder], value) for folder,value in data["supplements"].items()]
    seen = set()
    for group, folders, expected in groups:
        root = Path(base) / group
        private_dir(root)
        paths = set()
        for folder in folders:
            rel = Path(folder)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError("Invalid source path")
            p = root / rel
            if p.resolve(strict=True) != p or p.is_symlink():
                raise ValueError("Unsafe source path")
            if p.is_file():
                paths.add(str(rel))
            else:
                for directory, dirs, names in os.walk(p, followlinks=False):
                    dirs[:] = sorted(d for d in dirs if d not in skip)
                    if any((Path(directory)/d).is_symlink() for d in dirs):
                        raise ValueError("Unsafe source directory")
                    for name in names:
                        f = Path(directory)/name
                        if f.suffix in suffix:
                            paths.add(str(f.relative_to(root)))
        h = hashlib.sha256()
        for rel in sorted(paths):
            entry = data["files"].get(rel)
            if not entry or entry["group"] != group or rel in seen:
                raise ValueError("Unexpected source file")
            f = root / rel
            if f.resolve(strict=True) != f:
                raise ValueError("Unsafe source file")
            content = read_file(f)
            if hashlib.sha256(content).hexdigest() != entry["sha256"]:
                raise ValueError("Source file changed")
            h.update(rel.encode()+b"\0")
            h.update(content)
            seen.add(rel)
        if h.hexdigest() != expected:
            raise ValueError("Source inventory changed")
    if seen != set(data["files"]):
        raise ValueError("Incomplete source inventory")
    return tree


def verify_control(root, ll, pin):
    """Verify the existing parity tree against a separately reviewed external inventory."""
    raw=read_file(Path(ll)/"matrix-audit/voice5-parity-manifest.json")
    if hashlib.sha256(raw).hexdigest()!=pin["parityManifest"]:
        raise ValueError("Parity manifest changed")
    data=json.loads(raw)
    if (set(data)!={"format","folders","treeHash","files","web"} or data["format"]!=1
        or tuple(data["folders"])!=FOLDERS or data["treeHash"]!=pin["parity"]):
        raise ValueError("Invalid parity inventory")
    root=Path(root)
    private_dir(root)
    checked_tree_paths(root,FOLDERS)
    suffix={".py",".ts",".tsx",".js",".mjs",".sh",".json",".sql",".css",".html"}
    skip={".venv","node_modules","__pycache__",".git","dist"}
    paths=set()
    for folder in FOLDERS:
        p=root/folder
        if p.is_file(): paths.add(str(p.relative_to(root)))
        else:
            for base,dirs,files in os.walk(p,followlinks=False):
                dirs[:]=[d for d in dirs if d not in skip]
                paths.update(str((Path(base)/n).relative_to(root)) for n in files if Path(n).suffix in suffix)
    if paths!=set(data["files"]):
        raise ValueError("Parity inventory changed")
    h=hashlib.sha256()
    for rel in sorted(paths):
        content=source_file(root,rel)
        if hashlib.sha256(content).hexdigest()!=data["files"][rel]:
            raise ValueError("Parity source changed")
        h.update(rel.encode()+b"\0"); h.update(content)
    if h.hexdigest()!=pin["parity"]: raise ValueError("Parity tree changed")
    from latency_diag import tree_hash
    web=("apps/courses-web/dist/index.html","apps/courses-web/dist/assets")
    checked_tree_paths(root,web)
    if not valid_sha(data["web"]) or tree_hash(root,web)!=data["web"]:
        raise ValueError("Parity web changed")
    return pin["parity"]


def pinned_lineage():
    from latency_voice2 import PREVIOUS
    from latency_voice3 import SECOND
    from latency_voice4 import THIRD
    return {"voice-memory1": PREVIOUS, "voice-memory2": SECOND,
            "voice-memory3": THIRD, "voice-memory4": FOURTH}


def scenario_contract():
    from latency_voice4 import scenario_contract as previous
    return dict(previous(), version="voice-memory5")


def verify_live_sources(root, ll, approval):
    """Bind the full candidate and the unchanged control to reviewed inventories."""
    from latency_diag import tree_hash
    root, ll=Path(root),Path(ll)
    pin=selected_source(approval,ll)
    frozen=ll/"matrix-audit/frozen-d2"
    verify_snapshot(frozen,tree=pin["tree"],manifest=pin["manifest"])
    verify_control(ll/"baseline-parity",ll,pin)
    checked_tree_paths(root,FOLDERS+SUPPLEMENTS)
    if tree_hash(root,FOLDERS)!=pin["tree"]:
        raise ValueError("Runtime candidate differs from reviewed snapshot")
    manifest=json.loads(read_file(frozen/"manifest.json"))
    for folder in SUPPLEMENTS:
        if tree_hash(root,(folder,))!=manifest["supplements"][folder]:
            raise ValueError("Runtime supplement differs from reviewed snapshot")
    for rel,expected in pin["review"]["checks"].items():
        content=reviewed_file(root,rel)
        if hashlib.sha256(content).hexdigest()!=expected:
            raise ValueError("Reviewed runtime file changed")
    evidence=reviewed_file(root,"scripts/course-pilot/latency_window_evidence.py").decode()
    if "class MemoryReadProbe:" not in evidence or "def memory_read_probe(" not in evidence:
        raise ValueError("Memory read probe missing")
    return pin


def shared_cleanup_module(root):
    folder=Path(root)/"scripts/course-matrix"
    sys.path.insert(0,str(folder))
    try:
        import owned_volume_cleanup as helper
        if Path(helper.__file__).resolve()!=folder/"owned_volume_cleanup.py":
            raise ValueError("Wrong cleanup helper")
        return helper
    finally:
        sys.path.remove(str(folder))


def resource_names(kind, run=None):
    if kind not in ("container","network"): raise ValueError("Invalid resource kind")
    run=run or subprocess.run
    args=["docker",kind,"ls"]+(["--all"] if kind=="container" else [])
    args+=["--format","{{.Names}}" if kind=="container" else "{{.Name}}"]
    result=run(args,capture_output=True,text=True,timeout=15)
    if result.returncode: raise ValueError("Docker inventory unproven")
    return set(result.stdout.splitlines())


def fresh_resources(campaign,arm,run=None):
    if campaign!="voice-memory5" or arm not in ("A","D"): raise ValueError("Invalid resource scope")
    prefix="persea-latency5-"+campaign+"-"+arm
    if ({prefix+"-pg",prefix+"-hs"} & resource_names("container",run)
        or prefix+"-net" in resource_names("network",run)):
        raise ValueError("Existing resource; cannot claim ownership")
    return True


def source_file(root,rel):
    root=Path(root); rel=Path(rel)
    if rel.is_absolute() or ".." in rel.parts: raise ValueError("Unsafe source path")
    path=root/rel
    if root.resolve(strict=True)!=root or path.resolve(strict=True)!=path:
        raise ValueError("Unsafe source path")
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd,"rb") as stream:
        st=os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid():
            raise ValueError("Unsafe source file")
        return stream.read()


def reviewed_file(root,rel):
    if rel not in REVIEW_FILES: raise ValueError("Unexpected review path")
    return source_file(root,rel)


def checked_tree_paths(root,folders):
    root=Path(root)
    if root.resolve(strict=True)!=root: raise ValueError("Unsafe source root")
    skip={".venv","node_modules","__pycache__",".git","dist"}
    for folder in folders:
        rel=Path(folder)
        if rel.is_absolute() or ".." in rel.parts: raise ValueError("Unsafe source scope")
        p=root/rel
        if p.resolve(strict=True)!=p or p.is_symlink(): raise ValueError("Unsafe source path")
        if p.is_dir():
            for base,dirs,files in os.walk(p,followlinks=False):
                dirs[:]=[d for d in dirs if d not in skip]
                if any((Path(base)/n).is_symlink() for n in dirs+files):
                    raise ValueError("Source links are forbidden")
        elif not p.is_file(): raise ValueError("Missing source path")


def cleanup_voice_pg(root,owner,arm,armed,drain_proven,run=None):
    if arm not in ("A","D") or type(drain_proven) is not bool:
        raise ValueError("Invalid cleanup scope")
    if not armed or not drain_proven:
        return False  # Preserve all evidence and volumes on an unproven drain.
    name="persea-latency5-voice-memory5-"+arm+"-pg"
    if name not in resource_names("container",run):
        raise ValueError("Armed PostgreSQL container missing")
    root=Path(root)
    provision=root/"deploy/postgres/provision.sh"
    if root.resolve(strict=True)!=root or provision.resolve(strict=True)!=provision or not provision.is_file():
        raise ValueError("Unsafe provision path")
    cleanup_pg(name,owner,armed,provision,
               drain_proven=True,run=run)
    return True

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description="Verify reviewed source only; no registration or services")
    parser.add_argument("--check-source",action="store_true",required=True)
    parser.add_argument("--source-approval",required=True)
    args=parser.parse_args()
    from latency_block import ROOT, LL
    verify_live_sources(ROOT,LL,args.source_approval)
    print("Reviewed source verified")
