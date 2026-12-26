"""Pinned, read-only lineage for the single interrupted quality1 registration.

No ledger, credentials, service or environment configuration is read here.
"""
import hashlib
import json
import os
from pathlib import Path
import stat
from uuid import UUID, uuid5

PLAN_FILE = "9bfafd295cb76859585b30deadcd240fdf221f9264d7f35099caacad8817cd5a"
PLAN = "6ea541dcfa81225d9fa0db48da9c3da34b68a0210ec745565e4e95adc49cfa05"
SEAL = "6f013efd87efa8e612c9edd829f4fe78c6e15a945ae3b1f67fc10f17bae0e450"
BASELINE = "ab4b3631b6779ab4095cfb91a7a84cd50ad696f9e1cc114d318a2dbcc6c891bc"
RUN = "85b8c3109de0e1f995318374d55560f6b7c49f1a25711ba0cda8805f73a11d2d"
BLOCK_START = "f7b706451dc62e381dfc17c0b1817a415649808ba60b3188222815f2d6eacb50"
ACTION_START = "48c73e9151eb0137a7c615e73844cba97782c7793c3e9f4df565dd6fdacc2d1d"
FAILURE = "14e825d5b3f7f138f566b922e9aa2ab82d5756d00a7df9a568f8644af44cb417"
QUARANTINE = "62a900bd2f76f1670b7a517ddf940426fb1c77c8d424b2f07cae916998ceddba"
TAIL_SPEC = "0c6c85e4e47758908104af2ae6267c39918c8ef2c0cfb93573a12fa4d24b5f35"
TARIFFS = "fc896e767fd60449f12ee95930a06e7dab166f296c34f4b77f778c5dae0072a7"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(obj):
    return sha(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def expected_binding():
    return dict(schema=1, planSha=PLAN, planFileSha=PLAN_FILE, sealSha=SEAL,
                baselineSha=BASELINE,
                evidenceSha=digest([BLOCK_START, ACTION_START, FAILURE, QUARANTINE]))


def validate_binding(parent):
    if parent != expected_binding():
        raise ValueError("Changed quality1 parent")


def validate_run(run):
    value = UUID(run)
    if str(value) != run or value.version != 4 or sha(run.encode()) == RUN:
        raise ValueError("Reused or invalid quality run")


def _directory(path):
    st = path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or path.resolve(strict=True) != path
            or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700):
        raise ValueError("Unsafe parent directory")


def _read(path, expected):
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
            or stat.S_IMODE(st.st_mode) != 0o600 or st.st_nlink != 1):
        raise ValueError("Unsafe parent evidence")
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(fd, "rb") as f:
        actual = os.fstat(f.fileno())
        if (actual.st_dev, actual.st_ino) != (st.st_dev, st.st_ino):
            raise ValueError("Changed parent evidence")
        data = f.read()
    if sha(data) != expected:
        raise ValueError("Changed parent evidence")
    return data


def verified_parent(ll, *, run=None):
    """Verify only pinned metadata; never open secret files or the ledger.

    With run supplied, also compare all generated identities against quality1.
    The operator must separately reconcile the shared ledger under its lock.
    """
    base = Path(ll) / "quality1"
    if not base.is_absolute():
        raise ValueError("Absolute parent root required")
    _directory(base)
    _directory(base / "blocks")
    plan = json.loads(_read(base / "plan.json", PLAN_FILE))
    seal = json.loads(_read(base / "seal.json", SEAL))
    if (plan.get("sha") != PLAN or digest({k: v for k, v in plan.items() if k != "sha"}) != PLAN
            or digest(plan["baseline"]) != BASELINE or plan["baseline"]["through"] != 8420
            or plan["baseline"]["last"] != 8420 or plan["baseline"]["spent"] != 2456572
            or seal["files"]["plan.json"] != PLAN_FILE or seal["sources"] != plan["sourceHashes"]
            or len(plan["actions"]) != 244 or not plan["blocks"]
            or digest(plan["tariffs"]) != TARIFFS
            or digest([{k: a[k] for k in ("metadata", "upper")} for a in plan["actions"][1:]]) != TAIL_SPEC):
        raise ValueError("Changed quality1 lineage")
    action = plan["actions"][0]
    block = plan["blocks"][0]
    if (action["index"] != 0 or action["metadata"]["version"] != "A"
            or action["metadata"]["engine"] != "reference" or action["metadata"]["action"] != "matrix"
            or any(action["upper"].values()) or block["actions"][0] != 0
            or digest({k: v for k, v in block.items() if k != "sha"}) != block["sha"]):
        raise ValueError("Changed interrupted action")
    block_start = base / ("block-" + block["sha"] + ".start")
    action_start = base / ("action-" + action["slot"] + ".start")
    result = base / "blocks" / ("action-" + action["slot"] + ".json")
    failure = base / "blocks" / ("action-" + action["slot"] + ".failure.json")
    quarantine = base / "blocks" / (block["sha"] + ".quarantine.json")
    if (set(base.glob("block-*.start")) != {block_start}
            or set(base.glob("action-*.start")) != {action_start}
            or set((base / "blocks").glob("*.json")) != {failure, quarantine}):
        raise ValueError("Unexpected quality1 execution evidence")
    _read(block_start, BLOCK_START)
    _read(action_start, ACTION_START)
    if result.exists() or result.is_symlink():
        raise ValueError("Unexpected quality1 completion")
    _read(failure, FAILURE)
    if json.loads(_read(quarantine, QUARANTINE)) != {"status": "unproven"}:
        raise ValueError("Changed quality1 quarantine")
    if run is not None:
        validate_run(run)
        old = {plan["run"]}
        for a in plan["actions"]:
            old.update([a["slot"], *a["subjects"], *a["voices"]])
        seed = UUID(run)
        new = {run}
        for i in range(1, 244):
            slot = uuid5(seed, "quality/" + str(i))
            new.add(str(slot))
            for j in range(len(plan["actions"][i]["subjects"])):
                new.add(str(uuid5(slot, "subject/" + str(j))))
                new.add(str(uuid5(slot, "voice/" + str(j))))
        if old & new:
            raise ValueError("Overlapping quality identities")
    return expected_binding()
