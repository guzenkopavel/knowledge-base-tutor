"""Closed matrix-only guard. No service or network access."""
import hashlib
import json
import os
from pathlib import Path
from uuid import UUID
from matrix_lifecycle import private_file
from coordinator import digest

def canonical(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

def read_scope(directory, expected=None):
    base = Path.home() / ".local/share/persea-tts-pilot/ll5/matrix2"
    directory = Path(directory)
    if directory != base or directory.resolve(strict=True) != base:
        raise ValueError("Invalid matrix directory")
    st = directory.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o777 != 0o700:
        raise ValueError("Unsafe matrix directory")
    plan = json.loads(private_file(base / "plan.json").read_text())
    manifest = json.loads(private_file(base / "matrix-manifest.json").read_text())
    rows = json.loads(private_file(base / "matrix-slots.json").read_text())
    from ordered_coordinator import validate_ordered
    validate_ordered(plan)
    body = dict(plan)
    sha = body.pop("sha")
    if (canonical(body) != sha or manifest.get("planSha") != sha
            or manifest.get("slotsSha") != canonical(rows) or plan.get("actionSha") != canonical(rows) or plan.get("campaign") != "matrix2" or len(rows) != 2016
            or len({r["slot"] for r in rows}) != 2016
            or len({r["subject"] for r in rows}) != 2016):
        raise ValueError("Matrix registration mismatch")
    from matrix_provision import verify_parent, disjoint
    if manifest.get("schema") != 2 or manifest.get("parent") != plan.get("parent"):
        raise ValueError("Invalid revision binding")
    old_rows = verify_parent(base.parent, plan["parent"], manifest["limits"], manifest["baseSha"])
    disjoint(rows, old_rows, plan["run"], plan["parent"]["run"])
    if expected is not None and manifest.get("approval") != expected:
        raise ValueError("Matrix approval mismatch")
    return plan, rows

def slot_scope(directory, slot, subject, arm, origin, dsn, *, claim):
    plan, rows = read_scope(directory)
    matches = [r for r in rows if r["slot"] == slot and r["subject"] == subject and r["metadata"]["version"] == arm]
    if len(matches) != 1 or str(UUID(slot)) != slot or str(UUID(subject)) != subject:
        raise ValueError("Invalid matrix slot")
    claims = [(b["index"], i) for b in plan["blocks"] for i, stage in enumerate(b["stages"])
              if slot in stage["slots"]]
    if (len(claims) != 1 or tuple(claims[0]) != tuple(claim[:2])
            or not any(r["slot"] == slot for r in stage_scope(directory, *claims[0], arm, approval=claim[2]))):
        raise ValueError("Unclaimed matrix slot")
    home = Path(directory) / ("native-A" if arm == "A" else "native-D")
    from latency_block import load_env
    if origin != "http://127.0.0.1:" + ("19750" if arm == "A" else "19950") or dsn != load_env(private_file(home / "local.env"))["COURSES_DSN"]:
        raise ValueError("Invalid matrix endpoint")
    return matches[0]

def stage_scope(directory, index, stage, arm, *, approval):
    plan, rows = read_scope(directory)
    if type(index) is not int or type(stage) is not int or index < 0 or stage < 0:
        raise ValueError("Invalid matrix indices")
    if not isinstance(approval, str) or len(approval) != 64 or any(c not in "0123456789abcdef" for c in approval):
        raise ValueError("Invalid matrix approval")
    seal = json.loads(private_file(Path(directory) / f"approval-{index}.json").read_text())
    if digest(seal) != approval or seal.get("planSha") != plan["sha"] or seal.get("block") != index:
        raise ValueError("Unapproved matrix stage")
    block = plan["blocks"][index]
    selected = block["stages"][stage]
    if selected["arm"] != arm:
        raise ValueError("Invalid matrix stage")
    by_slot = {r["slot"]: r for r in rows}
    if os.path.lexists(Path(directory) / f"block-{index}.done"):
        raise ValueError("Completed matrix block")
    started = json.loads(private_file(Path(directory) / f"block-{index}.start").read_text())
    expected_slots = [s for st in block["stages"] for s in st["slots"]]
    if started.get("sha") != plan["sha"] or started.get("slots") != expected_slots:
        raise ValueError("Invalid block claim")
    result = [by_slot[s] for s in selected["slots"] if s in started["slots"]]
    if any(r["metadata"]["version"] != arm for r in result):
        raise ValueError("Mixed matrix stage")
    return result

def stage_cli(arm):
    directory = os.environ["COURSES_TTS_DIRECTORY"]
    campaign=os.environ.get("COURSES_DIALOGUE_CAMPAIGN")
    tail_flag=os.environ.get("COURSES_MATRIX3_APPROVED")
    if campaign=="matrix3" or tail_flag is not None:
        if campaign!="matrix3" or tail_flag!="1" or os.environ.get("COURSES_MATRIX_APPROVED") is not None:
            raise ValueError("Conflicting matrix campaign")
        index=int(os.environ["COURSES_MATRIX_BLOCK"])
        stage=int(os.environ["COURSES_MATRIX_STAGE"])
        if index<0 or stage<0: raise ValueError("Invalid Matrix3 indices")
        rows=tail_stage_scope(directory,index,stage,arm,approval=os.environ["COURSES_MATRIX_APPROVAL_SHA"])
        expected=[["a","demo",r["subject"]] for r in rows]
        if not rows or json.loads(os.environ["COURSES_TTS_SUBJECTS"])!=expected:
            raise ValueError("Invalid Matrix3 grants")
        engines={r["metadata"]["engine"] for r in rows}
        if len(engines)!=1 or not engines<={"reference","deeptutor"}:
            raise ValueError("Mixed Matrix3 engines")
        print(engines.pop())
        return
    index = int(os.environ["COURSES_MATRIX_BLOCK"])
    stage = int(os.environ["COURSES_MATRIX_STAGE"])
    if index < 0 or stage < 0:
        raise ValueError("Invalid matrix stage")
    rows = stage_scope(directory, index, stage, arm, approval=os.environ["COURSES_MATRIX_APPROVAL_SHA"])
    expected = [["a", "demo", r["subject"]] for r in rows]
    if not rows or json.loads(os.environ["COURSES_TTS_SUBJECTS"]) != expected:
        raise ValueError("Invalid matrix grants")
    engines = {r["metadata"]["engine"] for r in rows}
    if len(engines) != 1 or not engines <= {"reference", "deeptutor"}:
        raise ValueError("Mixed matrix engines")
    print(engines.pop())


def load_tail_completed(base,tail,provision,runtime,index):
    from matrix_provision import load_tail_completed as load
    return load(base,tail,provision,runtime,index)


def read_tail_scope(directory):
    """Separate Matrix3 guard. Matrix2 paths and checks remain unchanged."""
    from latency_block import LL, ROOT, tree_hash
    from matrix_provision import (TailProvision, directory as private_directory,
                                  load_failed_tail_parent, load_tail_parent, measure_tail_review, read)
    from matrix_tail import generation_base
    base=Path(directory)
    if os.environ.get("COURSES_MATRIX3_GENERATION")!="r1" or base!=generation_base(LL,"r1"):
        raise ValueError("Invalid Matrix3 directory")
    private_directory(base)
    parent=load_tail_parent(LL,tree_hash)
    tail=read(base/"plan.json")
    if tail.get("generation")!="r1" or tail.get("failedParent")!=load_failed_tail_parent(LL):
        raise ValueError("Invalid Matrix3 generation")
    review=read(base/"source-review.json")
    # The independently reviewed digest is bound into the plan and then the
    # externally approved per-block seal. No self-approval is performed here.
    binding=measure_tail_review(ROOT,review,tail["candidate"]["reviewSha"],tree_hash)
    provision=TailProvision(parent,binding,parent[6],parent[5]["limits"])
    provision.verify(tail)
    provision.verify_manifest(tail,read(base/"matrix-manifest.json"))
    return tail,provision.by


def tail_stage_scope(directory,index,stage,arm,*,approval):
    if type(index) is not int or type(stage) is not int or index<0 or stage<0:
        raise ValueError("Invalid Matrix3 indices")
    from matrix_tail import verify_claim
    from matrix_provision import read
    tail,by=read_tail_scope(directory)
    base=Path(directory)
    seal=read(base/f"approval-{index}.json")
    claim=read(base/f"block-{index}.start")
    from matrix_tail import runtime_binding
    if runtime_binding(tail,read(base/"runtime-manifest.json"))!=seal.get("runtimeSha"):
        raise ValueError("Matrix3 runtime changed")
    if os.path.lexists(base/f"block-{index}.done"):
        raise ValueError("Completed Matrix3 block")
    slots=verify_claim(tail,seal,approval,claim,by,index,stage,arm)
    return [by[s] for s in slots]


def tail_slot_scope(directory,slot,subject,arm,origin,dsn,*,claim):
    from matrix_tail import verify_slot
    from matrix_provision import read
    from latency_block import load_env
    index,stage,approval=claim
    # Check types before using indices as path components.
    if type(index) is not int or type(stage) is not int or index<0 or stage<0:
        raise ValueError("Invalid Matrix3 indices")
    tail,by=read_tail_scope(directory)
    base=Path(directory)
    if os.path.lexists(base/f"block-{index}.done"):
        raise ValueError("Completed Matrix3 block")
    seal=read(base/f"approval-{index}.json")
    block=read(base/f"block-{index}.start")
    from matrix_tail import runtime_binding
    if runtime_binding(tail,read(base/"runtime-manifest.json"))!=seal.get("runtimeSha"):
        raise ValueError("Matrix3 runtime changed")
    # Slot must already be a registered UUID before constructing its path.
    if slot not in by or str(UUID(slot))!=slot:
        raise ValueError("Invalid Matrix3 slot")
    started=read(base/"results"/(slot+".start"))
    row=verify_slot(tail,seal,approval,block,by,index,stage,arm,slot,subject,started)
    home=base/("native-A" if arm=="A" else "native-D")
    if origin!="http://127.0.0.1:"+("19750" if arm=="A" else "19950") or dsn!=load_env(private_file(home/"local.env"))["COURSES_DSN"]:
        raise ValueError("Invalid Matrix3 endpoint")
    return row

if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "stage" or sys.argv[2] not in ("A", "D"):
        raise ValueError("Invalid matrix command")
    stage_cli(sys.argv[2])
