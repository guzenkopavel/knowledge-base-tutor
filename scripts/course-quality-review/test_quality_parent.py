import copy
from pathlib import Path
import sys
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "course-pilot"))
import latency_quality_run as protocol
import quality_parent as parent


def put(path, data):
    path.write_bytes(data if isinstance(data, bytes) else protocol.canonical(data))
    path.chmod(0o600)


@pytest.fixture
def lineage(tmp_path, monkeypatch):
    base = tmp_path / "quality1"
    base.mkdir(mode=0o700)
    (base / "blocks").mkdir(mode=0o700)
    baseline = dict(counts={r: 0 for r in protocol.ROUTES}, through=8420,
                    last=8420, spent=2456572)
    tariffs = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)
    run = str(uuid4())
    plan = protocol.register(run, baseline, tariffs, {"fixture": "source"})
    put(base / "plan.json", plan)
    seal = dict(files={"plan.json": parent.sha((base / "plan.json").read_bytes())},
                sources=plan["sourceHashes"])
    put(base / "seal.json", seal)
    block, action = plan["blocks"][0], plan["actions"][0]
    put(base / ("block-" + block["sha"] + ".start"), b"block-start")
    put(base / ("action-" + action["slot"] + ".start"), b"action-start")
    failure = dict(status="unproven", exit=1, setup=[])
    put(base / "blocks" / ("action-" + action["slot"] + ".failure.json"), failure)
    put(base / "blocks" / (block["sha"] + ".quarantine.json"), dict(status="unproven"))
    for key, value in dict(PLAN_FILE=parent.sha((base / "plan.json").read_bytes()),
                           PLAN=plan["sha"], SEAL=parent.sha((base / "seal.json").read_bytes()),
                           BASELINE=parent.digest(baseline), RUN=parent.sha(run.encode()),
                           BLOCK_START=parent.sha(b"block-start"), ACTION_START=parent.sha(b"action-start"),
                           FAILURE=parent.sha(protocol.canonical(failure)),
                           QUARANTINE=parent.sha(protocol.canonical(dict(status="unproven")))).items():
        monkeypatch.setattr(parent, key, value)
    return tmp_path, base, plan, baseline, tariffs


def test_tail_is_exact_suffix_and_old_protocol_unchanged(lineage):
    root, _, old, baseline, tariffs = lineage
    binding = parent.verified_parent(root)
    run = str(uuid4())
    assert parent.verified_parent(root, run=run) == binding
    tail = protocol.register_tail(run, baseline, tariffs, old["sourceHashes"], False, binding)
    protocol.verify(old, old["sourceHashes"])
    protocol.verify(tail, old["sourceHashes"], parent=binding)
    assert [a["originalIndex"] for a in tail["actions"]] == list(range(1, 244))
    assert [i for b in tail["blocks"] for i in b["actions"]] == list(range(243))
    assert not ({a["slot"] for a in old["actions"]} & {a["slot"] for a in tail["actions"]})
    assert tail["actions"][0]["metadata"] == old["actions"][1]["metadata"]
    with pytest.raises(ValueError):
        protocol.verify(tail, old["sourceHashes"])
    with pytest.raises(ValueError):
        parent.verified_parent(root, run=old["run"])
    with pytest.raises(ValueError):
        protocol.register_tail(run, dict(baseline, spent=0), tariffs, {}, False, binding)
    altered = copy.deepcopy(tail)
    altered["actions"][0]["originalIndex"] = 0
    with pytest.raises(ValueError):
        protocol.verify(altered, old["sourceHashes"], parent=binding)


@pytest.mark.parametrize("mutation", ["extra", "changed", "symlink", "mode", "missing"])
def test_parent_rejects_changed_evidence(lineage, mutation):
    root, base, _, _, _ = lineage
    path = next((base / "blocks").glob("*.quarantine.json"))
    if mutation == "extra":
        put(base / "action-extra.start", b"x")
    elif mutation == "changed":
        put(path, dict(status="pass"))
    elif mutation == "symlink":
        original = path.read_bytes()
        path.unlink()
        target = root / "target"
        put(target, original)
        path.symlink_to(target)
    elif mutation == "mode":
        path.chmod(0o644)
    else:
        path.unlink()
    with pytest.raises((ValueError, OSError)):
        parent.verified_parent(root)
