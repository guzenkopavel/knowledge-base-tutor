"""Offline draft: cumulative limits on the existing PilotLedger.

No provider clients and no shadow dispatch ledger. The operator must supply
verified approval and lifecycle callbacks. Only the voice pilot's existing
pilot.json is consumed by its dispatcher. Per-block policy artifacts are
immutable copies of that configuration, not a second accounting source.
"""
from contextlib import closing
import json
import os
import re
from pathlib import Path
import sqlite3
import stat

from coordinator import GlobalStop, GroupBlocked, ROUTES, hold, digest, group, sum_upper, upper
from ordered_coordinator import validate_ordered as validate

class RouteLimit(Exception):
    def __init__(self, route):
        self.route = route
        super().__init__("route ceiling exhausted")


TOTAL = 10_000_000
STATES = {"reserved", "dispatched", "unknown", "settled", "unsent"}


def snapshot(path, ledger_reader):
    """Compare a read-only, consistent SQLite snapshot with the product reader.

    Must be called after the operator has stopped all writers and confirmed
    background drain. Unreconciled windows are not safe block boundaries.
    """
    path = Path(path).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows = db.execute("""SELECT route,count(*),coalesce(sum(coalesce(actual,reserve)),0)
                             FROM dispatch WHERE state!='unsent' GROUP BY route""").fetchall()
        if any(route not in ROUTES or type(n) is not int or n < 0
               or type(cost) is not int or cost < 0 for route,n,cost in rows):
            raise GlobalStop("invalid route accounting")
        pending = db.execute("""SELECT count(*) FROM dispatch
                                WHERE state IN ('reserved','dispatched')""").fetchone()[0]
        bad = db.execute("""SELECT count(*) FROM dispatch WHERE state NOT IN
                            ('reserved','dispatched','unknown','settled','unsent')
                            OR state IS NULL OR reserve IS NULL OR reserve<0 OR actual<0""").fetchone()[0]
        window = db.execute("""SELECT through_id,router_micro,xai_bound,covered
                               FROM billing_window ORDER BY seq DESC LIMIT 1""").fetchone()
        last = db.execute("SELECT max(rowid) FROM dispatch").fetchone()[0]
        runs = db.execute("SELECT DISTINCT run FROM dispatch WHERE state!='unsent'").fetchall()
        if pending or bad or not window or last is None or window[0] < last or len(runs) != 1:
            raise GlobalStop("unsettled dispatch or billing window")
        counts = {k: 0 for k in ROUTES}
        spent = {k: 0 for k in ROUTES}
        for route, n, cost in rows:
            counts[route], spent[route] = n, cost
        if window[3] != sum(counts.values()):
            raise GlobalStop("billing request coverage mismatch")
        if any(type(x) is not int or x < 0 for x in window):
            raise GlobalStop("invalid billing window")
    authoritative = ledger_reader(path)
    if (authoritative["counts"] != {k:v for k,v in counts.items() if v}
            or authoritative["spent"] != window[1] + window[2]
            or authoritative["through"] != window[0] or authoritative["last"] != last):
        raise GlobalStop("product ledger disagrees with snapshot")
    return dict(counts=counts, routeSpent=spent, spent=authoritative["spent"],
                through=window[0], last=last, run=runs[0][0])


def config(base, snap, counts, tariffs, cap, absolute_limits):
    """Freeze one block's limits in the shared ledger's cumulative units.

    Counts are ceilings. Actual unknown maxima may exhaust them and yield
    incomplete results. A denied dispatch must never trigger a hidden retry.
    """
    if (base.get("total") != TOTAL or set(counts) != set(ROUTES)
            or any(type(n) is not int or n < 0 for n in counts.values())
            or type(cap) is not int or cap <= 0 or hold(counts, tariffs) > cap
            or set(absolute_limits) != set(ROUTES)):
        raise GlobalStop("invalid approved limits")
    need = hold(counts, tariffs)
    if snap["run"] != base.get("run"):
        raise GlobalStop("ledger run mismatch")
    cfg = {k: base[k] for k in ("run", "total", "googleRoute")}
    if "fishVoice" in base: cfg["fishVoice"] = base["fishVoice"]
    cfg["profiles"] = {}
    cfg["requests"] = sum(snap["counts"].values()) + sum(counts.values())
    if cfg["requests"] <= 0:
        raise GlobalStop("empty dispatch policy")
    for route in ROUTES:
        policy = base["profiles"].get(route) if route in ("G","X","F") else base.get(route)
        if not policy or policy.get("perRequest") != tariffs[route]:
            raise GlobalStop("tariff changed or route unavailable")
        if (type(policy.get("maxBytes")) is not int or not 1 <= policy["maxBytes"] <= 65536
                or not isinstance(policy.get("tariff"), str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", policy["tariff"])):
            raise GlobalStop("invalid tariff policy")
        if ((route == "G" and tariffs[route] < 120000)
                or (route == "X" and tariffs[route] < 15 * policy["maxBytes"])
                or (route in ("tutor","grader","memory") and tariffs[route] < 22000)):
            raise GlobalStop("unpriced request")
        limit = absolute_limits[route]
        if (set(limit) != {"requests", "microUsd"} or
                any(type(v) is not int or v < 0 for v in limit.values())):
            raise GlobalStop("invalid cumulative route limit")
        requests = snap["counts"][route] + counts[route]
        money = snap["routeSpent"][route] + counts[route] * tariffs[route]
        if requests > limit["requests"] or money > limit["microUsd"]:
            if route in ("G", "X", "F"):
                raise RouteLimit(route)
            raise GlobalStop("shared route ceiling exhausted")
        if counts[route]:
            p = dict(tariff=policy["tariff"], requests=requests, microUsd=money,
                     perRequest=tariffs[route], maxBytes=policy["maxBytes"])
            if requests <= 0: raise GlobalStop("empty route policy")
            if route in ("G","X","F"): cfg["profiles"][route] = p
            else: cfg[route] = p
    if snap["spent"] + need > TOTAL:
        raise GlobalStop("global budget exhausted")
    return cfg


def tail_config(tail, index, snap, base, absolute_limits):
    """Use the existing dispatcher policy for one verified Matrix3 block."""
    import matrix_tail as t
    t.require(tail.get("schema")==3 and tail.get("campaign")=="matrix3"
              and tail.get("tariffs")==t.TARIFFS and base.get("run")==tail.get("billingRun")
              and type(index) is int and 0<=index<len(tail["blocks"]),
              "invalid Matrix3 billing scope")
    block=tail["blocks"][index]
    t.require(block["index"]==index and block["holdMicro"]==hold(block["upper"],tail["tariffs"]),
              "invalid Matrix3 block ceiling")
    return config(base,snap,block["upper"],tail["tariffs"],tail["blockCap"],absolute_limits)


def write_private_once(path, value):
    path = Path(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, sort_keys=True, separators=(",", ":"))
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())


def install_policy(folder, index, cfg):
    """Called only after exclusive owner and stopped-writer verification."""
    folder = Path(folder)
    artifact = folder / ("policy-" + str(index) + ".json")
    write_private_once(artifact, cfg)
    temp = folder / (".pilot-" + str(index) + ".tmp")
    write_private_once(temp, cfg)
    os.replace(temp, folder / "pilot.json")
    fd = os.open(folder, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)


class LedgerController:
    """Financial controller; lifecycle is provided by the pilot operator.

    lifecycle.verify_session verifies signed plan/approval, identity of the
    shared ledger and fixed tariffs (including proof of free F).
    lifecycle.assert_stopped verifies all dispatchers stopped;
    assert_background_terminal proves accepted jobs cannot dispatch later.
    stop() must drain each arm before stopping its workers. The existing
    reconciliation must cover every dispatch, including Memory and voice.
    """
    def __init__(self, directory, ledger_path, plan, base, absolute_limits, lifecycle):
        self.folder = Path(directory)
        self.ledger_path = Path(ledger_path)
        self.plan = json.loads(json.dumps(plan))
        self.base = json.loads(json.dumps(base))
        self.limits = json.loads(json.dumps(absolute_limits))
        self.lifecycle = lifecycle
        self.verified = False
        self.policy_seal = None
        self.current = None
        self.installed = False
        self.active_arm = None
        self.allowed_slots = set()

    def verify_session(self, sha):
        if sha != self.plan["sha"]: raise GlobalStop("wrong plan")
        st = self.folder.stat()
        if (self.folder.resolve(strict=True) != self.folder or st.st_uid != os.getuid()
                or stat.S_IMODE(st.st_mode) != 0o700):
            raise GlobalStop("unsafe directory")
        validate(self.plan)
        if (self.folder / "cost.sqlite").resolve(strict=True) != self.ledger_path.resolve(strict=True):
            raise GlobalStop("shared ledger mismatch")
        self.lifecycle.verify_session(sha, self.plan["tariffs"], self.limits, self.ledger_path,
                                      digest(self.base))
        self.policy_seal = digest([self.plan, self.base, self.limits])
        self.verified = True

    def authorize(self, sha, index, counts, tariffs, cap, groups):
        self.current = None
        self.installed = False
        self.allowed_slots = set()
        if (not self.verified or self.policy_seal != digest([self.plan, self.base, self.limits])
                or sha != self.plan["sha"] or tariffs != self.plan["tariffs"]
                or cap != self.plan["blockCap"] or type(index) is not int
                or not 0 <= index < len(self.plan["blocks"])):
            raise GlobalStop("policy drift or missing approval")
        by_slot = validate(self.plan)
        block = self.plan["blocks"][index]
        allowed = {tuple(g) for g in block["groups"]}
        if not groups or not set(groups) <= allowed:
            raise GlobalStop("invalid group selection")
        slots = [s for stage in block["stages"] for s in stage["slots"]
                 if group(by_slot[s]["metadata"]) in groups]
        if counts != sum_upper(slots, by_slot, revision=2 if self.plan.get("campaign") == "matrix2" else 1):
            raise GlobalStop("unregistered dispatch allowance")
        self.lifecycle.assert_stopped()
        self.lifecycle.assert_background_terminal()
        from latency_block import ledger
        snap = snapshot(self.ledger_path, ledger)
        try:
            cfg = config(self.base, snap, counts, tariffs, cap, self.limits)
        except RouteLimit as exc:
            affected = {g for g in groups if g[-1] == exc.route}
            if not affected: raise GlobalStop("unattributed route limit") from exc
            raise GroupBlocked(affected) from exc
        self.current = (index, cfg)
        self.allowed_slots = set(slots)
        self.installed = False

    def start(self, arm, index, stage, slots):
        if self.current is None or index != self.current[0] or arm not in ("A", "D"):
            raise GlobalStop("missing block authorization")
        index, cfg = self.current
        self.lifecycle.assert_stopped()
        if not self.installed:
            install_policy(self.folder, index, cfg)
            self.installed = True
        else:
            actual = json.loads((self.folder / "pilot.json").read_text())
            if actual != cfg: raise GlobalStop("active policy changed")
        env = self.lifecycle.start(arm, index, stage, slots)
        self.active_arm = arm
        return env

    def preflight(self, directory, meta):
        from latency_block import ledger
        if (Path(directory).resolve(strict=True) != self.folder.resolve(strict=True)
                or self.current is None or not self.installed
                or meta.get("slot") not in self.allowed_slots
                or meta.get("version") != self.active_arm):
            raise GlobalStop("unregistered or inactive action")
        index, cfg = self.current
        active = json.loads((self.folder / "pilot.json").read_text())
        if active != cfg: raise GlobalStop("active policy changed")
        self.lifecycle.assert_active_owner(self.active_arm)
        by_slot = validate(self.plan)
        if by_slot[meta["slot"]]["metadata"] != meta:
            raise GlobalStop("changed action")
        needed = {k: upper(meta, revision=2 if self.plan.get("campaign") == "matrix2" else 1)[k] for k in ROUTES}
        authoritative = ledger(self.ledger_path)
        with closing(sqlite3.connect(self.ledger_path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            rows = db.execute("""SELECT route,count(*),coalesce(sum(coalesce(actual,reserve)),0)
                                 FROM dispatch WHERE state!='unsent' GROUP BY route""").fetchall()
            last = db.execute("SELECT max(rowid) FROM dispatch").fetchone()[0]
        used = {k:(n, cost) for k,n,cost in rows}
        if (any(k not in ROUTES or type(n) is not int or type(cost) is not int or cost < 0
                for k,n,cost in rows) or {k:n for k,(n,_) in used.items()} != authoritative["counts"]
                or last != authoritative["last"]):
            raise GlobalStop("concurrent or inconsistent accounting")
        for route, n in needed.items():
            if not n: continue
            policy = cfg["profiles"].get(route) if route in ("G","X","F") else cfg.get(route)
            calls, spent = used.get(route, (0,0))
            if (not policy or calls + n > policy["requests"]
                    or spent + n * policy["perRequest"] > policy["microUsd"]):
                raise GlobalStop("remaining block allowance insufficient")
        if (sum(authoritative["counts"].values()) + sum(needed.values()) > cfg["requests"]
                or authoritative["spent"] + hold(needed, self.plan["tariffs"]) > TOTAL):
            raise GlobalStop("remaining global allowance insufficient")
        self.before_action = (meta, authoritative)
        return authoritative

    def after_action(self, action):
        self.lifecycle.after_action(action)
        from latency_block import ledger
        if not hasattr(self, "before_action") or self.before_action[0] != action["metadata"]:
            raise GlobalStop("missing preflight evidence")
        before = self.before_action[1]
        after = ledger(self.ledger_path)
        bound = upper(action["metadata"], revision=2 if self.plan.get("campaign") == "matrix2" else 1)
        delta = {k: after["counts"].get(k,0)-before["counts"].get(k,0) for k in ROUTES}
        if any(n < 0 or n > bound[k] for k,n in delta.items()):
            raise GlobalStop("slot exceeded registered bound")
        profile = action["metadata"]["profile"]
        if any(delta[k] for k in ("G","X","F") if k != profile):
            raise GlobalStop("unexpected voice route")
        del self.before_action
        return delta

    def stop(self):
        self.active_arm = None
        self.lifecycle.stop()
        self.lifecycle.assert_stopped()
        self.lifecycle.assert_background_terminal()
    def confirm_quiescent(self): return self.lifecycle.confirm_quiescent()
    def classify(self, action, decoded): return self.lifecycle.classify(action, decoded)
    def block_group(self, group, reason): self.lifecycle.block_group(group, reason)
    def load_blocked(self, sha): return self.lifecycle.load_blocked(sha)
    def drain_and_reconcile(self):
        self.lifecycle.drain_and_reconcile()
        self.lifecycle.assert_stopped()
        self.lifecycle.assert_background_terminal()
        from latency_block import ledger
        snapshot(self.ledger_path, ledger)
