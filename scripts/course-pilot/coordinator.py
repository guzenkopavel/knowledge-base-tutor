"""Offline draft. Operator supplies the existing ledger, stack and one-shot runner.

No provider client, service control, credential loading or live CLI is included.
Registration and execution order are distinct. Every slot retains its original
metadata and every pair retains its original A/D order.
"""
from collections import Counter, OrderedDict, deque
import hashlib
import json

from latency_matrix import actions, decode_action, decode_journal
from latency_report import report

ROUTES = ("G", "X", "F", "tutor", "grader", "memory")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def stratum(m):
    if m["kind"] == "feedback":
        return ("feedback", m["mode"], m["series"])
    if m["kind"] == "interrupt":
        return ("interrupt", m["phase"], m["action"])
    return (m["kind"], m["start"])


def group(m):
    return (*stratum(m), m["profile"])


def upper(m, *, revision=1):
    """Per-action allocations, enforced by the shared dispatch ledger.

    A native DeepTutor prepare or grade may perform several provider calls.
    Four is an allocation per operation, not a guarantee of native behavior.
    Exhaustion must stop the action without retry. Memory and TTS allocations
    likewise bound spend and can leave a result incomplete.
    """
    kind, engine, lesson, profile = (m[k] for k in ("kind", "engine", "lesson", "profile"))
    if lesson not in ("cafe", "hotel") or profile not in ("L", "G", "X", "F"):
        raise ValueError("unknown stimulus")
    if revision not in (1, 2):
        raise ValueError("unknown allocation revision")
    if revision == 2:
        # Personal always runs two setup turns. Role continuation adds a
        # preceding browser turn. These are hard allocations, not forecasts.
        memory = (96 if kind == "personal" else
                  32 if kind == "role" and m.get("start") == "continuation" else 16)
    else:
        memory = 96 if kind == "personal" and m.get("start") == "continuation" else 16
    c = Counter(memory=memory)
    if profile != "L":
        c[profile] = 8
    hotel = lesson == "hotel"
    if kind == "feedback":
        if engine != "deeptutor" or m.get("case") not in ("success", "error", "help"):
            raise ValueError("invalid feedback stimulus")
        # Every page starts with the cafe card. Hotel requires a successful
        # cafe submission and next, before the measured card. Hint/repeat
        # does not prepare or grade a new card.
        c["grader"] = 4 * 2 * (1 + int(hotel))
    elif kind in ("role", "personal"):
        if engine != "reference" or m.get("start") not in ("first", "continuation"):
            raise ValueError("invalid dialogue stimulus")
        # Each generated reply allows at most two provider attempts.
        # Continuation adds one browser reply. Personal setup_contact
        # generates two earlier replies on edition 2 before the browser
        # opens edition 1, using the same subject and personal scope.
        c["tutor"] = 2 * (1 + int(m["start"] == "continuation")) + 4 * int(kind == "personal")
    elif kind == "interrupt":
        if engine != "reference" or m.get("action") not in ("speech", "button"):
            raise ValueError("invalid interruption stimulus")
        # The setup grade is Reference; interrupting playback does not
        # generate a tutor reply.
    else:
        raise ValueError("unknown kind")
    return c


def sum_upper(slots, by_slot, *, revision=1):
    result = Counter()
    for s in slots:
        result.update(upper(by_slot[s]["metadata"], revision=revision))
    return {k: result[k] for k in ROUTES}


def hold(counts, tariffs):
    if set(tariffs) != set(ROUTES) or any(type(v) is not int or v < 0 for v in tariffs.values()):
        raise ValueError("invalid tariff snapshot")
    return sum(counts[k] * tariffs[k] for k in ROUTES)


def stages(pairs):
    """Topological batching: only ready slots, stable order within each arm."""
    pending = [deque(pair) for pair in pairs]
    out = []
    while any(pending):
        arm = next(p[0]["metadata"]["version"] for p in pending if p)
        chosen = []
        for p in pending:
            if p and p[0]["metadata"]["version"] == arm:
                chosen.append(p.popleft()["slot"])
        if not chosen:
            raise AssertionError("no ready slots")
        out.append(dict(arm=arm, slots=chosen))
    return out


def register(run, tariffs, block_cap, max_pairs=24):
    if type(max_pairs) is not int or not 1 <= max_pairs <= 64:
        raise ValueError("invalid block size")
    if type(block_cap) is not int or block_cap <= 0:
        raise ValueError("invalid block ceiling")
    hold(dict.fromkeys(ROUTES, 0), tariffs)
    aa = list(actions(run))
    by_slot = {a["slot"]: a for a in aa}
    if len(by_slot) != len(aa) or len({a["subject"] for a in aa}) != len(aa):
        raise ValueError("duplicate identity")
    pairs = OrderedDict()
    for a in aa:
        pairs.setdefault(a["metadata"]["pair"], []).append(a)
    queues = OrderedDict()
    for pair in pairs.values():
        if len(pair) != 2 or {a["metadata"]["version"] for a in pair} != {"A", "D"}:
            raise ValueError("invalid pair")
        first, second = (a["metadata"] for a in pair)
        if group(first) != group(second):
            raise ValueError("mixed pair")
        queues.setdefault(stratum(first), OrderedDict()).setdefault(group(first), deque()).append(pair)
    blocks = []
    strata = deque(queues)
    rotations = {k: deque(v) for k, v in queues.items()}
    while strata:
        key = strata.popleft()
        profiles, rotation = queues[key], rotations[key]
        selected, counts = [], Counter()
        while rotation and len(selected) < max_pairs:
            g = rotation[0]
            pair = profiles[g][0]
            increment = Counter()
            for a in pair:
                increment.update(upper(a["metadata"]))
            if hold({k: (counts + increment)[k] for k in ROUTES}, tariffs) > block_cap:
                if not selected:
                    raise ValueError("one pair exceeds block ceiling")
                break
            rotation.popleft()
            selected.append(profiles[g].popleft())
            counts.update(increment)
            if profiles[g]:
                rotation.append(g)
        if not selected:
            raise AssertionError("empty queue")
        ss = stages(selected)
        blocks.append(dict(index=len(blocks), stratum=list(key),
                           pairs=[p[0]["metadata"]["pair"] for p in selected],
                           groups=[list(group(p[0]["metadata"])) for p in selected],
                           stages=ss, upper={k: counts[k] for k in ROUTES},
                           holdMicro=hold({k: counts[k] for k in ROUTES}, tariffs)))
        if rotation:
            strata.append(key)
    obj = dict(schema=1, run=run, maxPairs=max_pairs, blockCap=block_cap,
               tariffs=tariffs, actionSha=digest(aa), blocks=blocks)
    obj["sha"] = digest(obj)
    validate(obj)
    return obj


def validate(plan):
    expected = dict(plan)
    sha = expected.pop("sha")
    if sha != digest(expected):
        raise ValueError("registration changed")
    if (type(plan["maxPairs"]) is not int or not 1 <= plan["maxPairs"] <= 64
            or type(plan["blockCap"]) is not int or plan["blockCap"] <= 0):
        raise ValueError("invalid registered limits")
    hold(dict.fromkeys(ROUTES, 0), plan["tariffs"])
    aa = list(actions(plan["run"]))
    if plan["actionSha"] != digest(aa):
        raise ValueError("registered stimuli changed")
    by_slot = {a["slot"]: a for a in aa}
    original = {}
    for a in aa:
        original.setdefault(a["metadata"]["pair"], []).append(a["slot"])
    seen, seen_pairs = set(), set()
    for i, b in enumerate(plan["blocks"]):
        if b["index"] != i or len(b["pairs"]) > plan["maxPairs"]:
            raise ValueError("invalid block")
        slots = [s for st in b["stages"] for s in st["slots"]]
        if len(set(slots)) != len(slots) or seen.intersection(slots):
            raise ValueError("duplicate slot")
        if any(s not in by_slot for s in slots):
            raise ValueError("unknown slot")
        if any(by_slot[s]["metadata"]["version"] != st["arm"] for st in b["stages"] for s in st["slots"]):
            raise ValueError("wrong arm")
        if len(set(b["pairs"])) != len(b["pairs"]) or seen_pairs.intersection(b["pairs"]):
            raise ValueError("duplicate pair")
        positions = {s: i for i, s in enumerate(slots)}
        if set(slots) != {s for p in b["pairs"] for s in original[p]}:
            raise ValueError("partial pair")
        for p in b["pairs"]:
            a, d = original[p]
            if positions[a] >= positions[d]:
                raise ValueError("pair order changed")
        if (b["upper"] != sum_upper(slots, by_slot, revision=2 if plan.get("schema") == 2 and plan.get("campaign") == "matrix2" else 1)
                or b["holdMicro"] != hold(b["upper"], plan["tariffs"])
                or b["holdMicro"] > plan["blockCap"]):
            raise ValueError("changed upper bound")
        first_slots = [original[p][0] for p in b["pairs"]]
        if (any(list(stratum(by_slot[s]["metadata"])) != b["stratum"] for s in first_slots)
                or [list(group(by_slot[s]["metadata"])) for s in first_slots] != b["groups"]):
            raise ValueError("changed grouping")
        seen.update(slots)
        seen_pairs.update(b["pairs"])
    if seen != set(by_slot) or seen_pairs != set(original):
        raise ValueError("incomplete registration")
    return by_slot


def decode_registered(plan, entries):
    """Accept execution-order evidence and report in the original canonical order.

    Entries are actual runner results keyed by slot. No fabricated evidence.
    The canonical-prefix case is cross-checked against decode_journal.
    """
    by_slot = validate(plan)
    order = [s for b in plan["blocks"] for st in b["stages"] for s in st["slots"]]
    rank = {s: i for i, s in enumerate(order)}
    seen, decoded, previous = set(), [], -1
    for e in entries:
        slot = e["slot"]
        if slot not in by_slot or slot in seen or rank[slot] <= previous:
            raise ValueError("duplicate, unknown or out-of-order journal slot")
        previous = rank[slot]
        seen.add(slot)
        decoded.append(decode_action(by_slot[slot], e.get("stdout"), e.get("semanticState")))
    canonical = list(actions(plan["run"]))
    indexed = {r["slot"]: r for r in decoded}
    rows = [indexed[a["slot"]] for a in canonical if a["slot"] in indexed]
    if [e["slot"] for e in entries] == [a["slot"] for a in canonical[:len(entries)]]:
        _, prefix = decode_journal(plan["run"], entries)
        if prefix != rows:
            raise ValueError("canonical decoder disagreement")
    return report(plan["run"], rows)


class GlobalStop(Exception):
    pass


class GroupBlocked(Exception):
    def __init__(self, groups):
        self.groups = set(groups)
        super().__init__("known route/group unavailable")


class RunnerBridge:
    """Draft adapter to the existing one-shot runner.

    The operator supplies controller, holding latency_runner.operator_lock for
    the entire session. Its authorization MUST enforce the registered caps in
    the existing shared dispatch ledger. This class does not implement billing,
    credentials, stack startup or a live CLI. An interrupted block is never
    reopened by this adapter.
    """
    def __init__(self, directory, controller, plan):
        from pathlib import Path
        from latency_block import LL
        directory = Path(directory)
        if (directory.resolve(strict=True) != directory or directory.parent != LL.resolve()
                or directory.name != "matrix2"):
            raise GlobalStop("invalid matrix directory")
        import os, stat
        st = directory.stat()
        if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
            raise GlobalStop("unsafe matrix directory")
        validate(plan)
        self.directory, self.controller, self.sha = directory, controller, plan["sha"]

    def _check_sha(self, sha):
        if sha != self.sha:
            raise GlobalStop("registration changed")

    def _write_once(self, name, obj):
        import os
        path = self.directory / name
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        dfd = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)

    def _next(self, sha, index):
        self._check_sha(sha)
        if index:
            previous = self.directory / f"block-{index-1}.done"
            if not previous.is_file() or previous.is_symlink():
                raise GlobalStop("previous block not closed")
            record = json.loads(previous.read_text())
            if record.get("sha") != sha or record.get("status") not in ("reconciled", "excluded"):
                raise GlobalStop("previous block not verified")
        if (self.directory / f"block-{index}.start").exists() or (self.directory / f"block-{index}.done").exists():
            raise GlobalStop("block already attempted")

    def authorize(self, sha, index, counts, tariffs, cap, groups):
        self._next(sha, index)
        if hold(counts, tariffs) > cap:
            raise GlobalStop("block ceiling")
        # Controller must verify sealed code/config, approval, verified tariff,
        # current shared ledger and dispatch-side route limits before returning.
        self.controller.authorize(sha, index, counts, tariffs, cap, groups)

    def begin(self, sha, index, slots, counts):
        self._next(sha, index)
        if any((self.directory / "results" / (s + ".start")).exists() for s in slots):
            raise GlobalStop("slot already attempted")
        self._write_once(f"block-{index}.start", dict(sha=sha, slots=slots, upper=counts))

    def start(self, arm, index, stage, slots):
        return self.controller.start(arm, index, stage, slots)

    def execute(self, action, env):
        from matrix_runner import execute_action
        stdout = execute_action(self.directory, action, env, preflight=self.controller.preflight,
                                setup=self.controller.lifecycle.provision)
        delta = self.controller.after_action(action)
        result = json.loads((self.directory / "results" / (action["slot"] + ".json")).read_text())
        if result.get("slot") != action["slot"] or result.get("stdout") != stdout:
            raise GlobalStop("persisted result mismatch")
        result["dispatchDelta"] = delta
        return result

    def classify(self, action, decoded):
        return self.controller.classify(action, decoded)

    def confirm_quiescent(self):
        return self.controller.confirm_quiescent()

    def block_group(self, key, reason):
        self.controller.block_group(key, reason)

    def stop(self):
        self.controller.stop()

    def drain_and_reconcile(self):
        self.controller.drain_and_reconcile()

    def finish(self, sha, index):
        self._check_sha(sha)
        self._write_once(f"block-{index}.done", dict(sha=sha, status="reconciled"))


def validate_matrix3(plan, parent, candidate, old_plan, by_slot, order):
    """Explicit revision-3 validation. Legacy validate() remains closed."""
    from matrix_tail import validate_tail
    return validate_tail(plan,parent,candidate,old_plan,by_slot,order)
