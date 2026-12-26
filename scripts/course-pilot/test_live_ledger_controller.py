"""Synthetic SQLite and fake lifecycle only. Never touches the pilot."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import coordinator as c
import ledger_controller as lc
from latency_block import ledger

T = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)


def fixture(path, run):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
          CREATE TABLE dispatch(run TEXT,slot TEXT,ordinal INTEGER,route TEXT,state TEXT,
                               reserve INTEGER,actual INTEGER);
          CREATE TABLE memory_receipt(run TEXT,slot TEXT,ordinal INTEGER,nano INTEGER);
          CREATE TABLE billing_window(seq INTEGER PRIMARY KEY,through_id INTEGER,
                                      router_micro INTEGER,xai_bound INTEGER,covered INTEGER);
        """)
        for i, route in enumerate(c.ROUTES):
            db.execute("INSERT INTO dispatch VALUES(?,?,0,?,'unknown',?,NULL)",
                       (run, str(i), route, T[route]))
        db.execute("INSERT INTO billing_window VALUES(1,6,179000,15360,6)")
        db.commit()


class Lifecycle:
    def __init__(self): self.events = []
    def verify_session(self, *a): self.events.append("verify")
    def assert_stopped(self): self.events.append("stopped")
    def assert_background_terminal(self): self.events.append("terminal")
    def assert_active_owner(self, arm): self.events.append(("owner", arm))
    def start(self, arm, *stage): self.events.append(("start", arm)); return {"arm": arm}
    def stop(self): self.events.append("stop")
    def drain_and_reconcile(self): self.events.append("reconcile")
    def confirm_quiescent(self): return True
    def classify(self, *a): return "continue"
    def block_group(self, *a): pass
    def load_blocked(self, sha): return set()


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        self.run = str(uuid4())
        self.path = self.dir / "cost.sqlite"
        fixture(self.path, self.run)
        from ordered_coordinator import register_ordered
        self.plan = register_ordered(str(uuid4()), T, 6_500_000)
        def policy(route):
            return dict(tariff="test-" + route, perRequest=T[route], maxBytes=1024,
                        requests=99, microUsd=100000000)
        self.base = dict(run=self.run, total=lc.TOTAL, googleRoute="google-vertex/global",
                         profiles={k: policy(k) for k in ("G","X","F")},
                         **{k:policy(k) for k in ("memory","tutor","grader")})
        self.limits = {k:dict(requests=100000, microUsd=10000000000) for k in c.ROUTES}
        self.life = Lifecycle()
        self.ctrl = lc.LedgerController(self.dir, self.path, self.plan, self.base, self.limits, self.life)
        self.ctrl.verify_session(self.plan["sha"])

    def sql(self, statement, params=()):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(statement, params); db.commit()

    def test_matrix_action_budget_matches_frozen_routes(self):
        import matrix_runner
        from latency_matrix import actions
        rows=list(actions(str(uuid4())))
        examples={}
        for row in rows:
            m=row["metadata"]
            examples.setdefault((m["kind"],m["profile"],m.get("start")),m)
        self.assertTrue(examples)
        snap=lc.snapshot(self.path,ledger)
        with patch.object(matrix_runner,"OLD",self.dir):
            for meta in examples.values():
                upper=c.upper(meta,revision=2)
                counts={k:upper[k] for k in c.ROUTES}
                cfg=lc.config(self.base,snap,counts,T,6_500_000,self.limits)
                (self.dir/"pilot.json").write_text(json.dumps(cfg))
                matrix_runner.budget_check(self.dir,meta)
                cfg["memory"]["requests"]-=1
                (self.dir/"pilot.json").write_text(json.dumps(cfg))
                with self.assertRaisesRegex(ValueError,"Route budget exhausted"):
                    matrix_runner.budget_check(self.dir,meta)

    def test_snapshot_and_exact_caps(self):
        snap = lc.snapshot(self.path, ledger)
        counts = {k: 2 for k in c.ROUTES}
        cfg = lc.config(self.base, snap, counts, T, 7701227, self.limits)
        self.assertEqual(cfg["requests"], 18)
        for route in c.ROUTES:
            p = cfg["profiles"][route] if route in ("G","X","F") else cfg[route]
            self.assertEqual(p["requests"], 3)
            self.assertEqual(p["microUsd"], snap["routeSpent"][route] + 2*T[route])
        self.assertEqual(cfg["total"], lc.TOTAL)
        self.assertEqual(snap["run"], self.run)

    def test_disabled_routes_and_install_once(self):
        b = self.plan["blocks"][0]
        groups = {tuple(g) for g in b["groups"]}
        self.ctrl.verify_session(self.plan["sha"])
        self.ctrl.authorize(self.plan["sha"], 0, b["upper"], T, self.plan["blockCap"], groups)
        self.ctrl.start("A", 0, 0, []); self.ctrl.stop(); self.ctrl.start("D", 0, 0, []); self.ctrl.stop()
        policy = json.loads((self.dir/"pilot.json").read_text())
        self.assertEqual(policy, json.loads((self.dir/"policy-0.json").read_text()))
        self.assertEqual(len(list(self.dir.glob("policy-*"))), 1)
        self.assertNotIn("grader", policy)  # role cannot call grader unnoticed
        self.ctrl.drain_and_reconcile()
        self.assertIn("reconcile", self.life.events)

    def test_voice_route_limit_is_local(self):
        snap = lc.snapshot(self.path, ledger)
        counts = dict.fromkeys(c.ROUTES, 0); counts["G"] = 1
        self.limits["G"]["requests"] = snap["counts"]["G"]
        with self.assertRaises(lc.RouteLimit) as e:
            lc.config(self.base, snap, counts, T, 7701227, self.limits)
        self.assertEqual(e.exception.route, "G")
        block = next(b for b in self.plan["blocks"] if b["upper"]["G"])
        groups = {tuple(g) for g in block["groups"]}
        ctrl = lc.LedgerController(self.dir, self.path, self.plan, self.base, self.limits, self.life)
        ctrl.verify_session(self.plan["sha"])
        with self.assertRaises(c.GroupBlocked) as e:
            ctrl.authorize(self.plan["sha"], block["index"], block["upper"], T,
                                self.plan["blockCap"], groups)
        self.assertTrue(all(g[-1] == "G" for g in e.exception.groups))

    def test_shared_and_global_limits_stop(self):
        snap = lc.snapshot(self.path, ledger)
        counts = dict.fromkeys(c.ROUTES, 0); counts["memory"] = 1
        self.limits["memory"]["requests"] = 1
        with self.assertRaises(c.GlobalStop): lc.config(self.base, snap, counts, T, 7701227, self.limits)
        self.limits["memory"]["requests"] = 100000
        with self.assertRaises(c.GlobalStop):
            lc.config(self.base, dict(snap, spent=lc.TOTAL), counts, T, 7701227, self.limits)
        with self.assertRaises(c.GlobalStop):
            lc.config(self.base, dict(snap, run="wrong"), counts, T, 7701227, self.limits)

    def test_pending_mixed_and_unreconciled(self):
        self.sql("UPDATE dispatch SET state='dispatched' WHERE route='memory'")
        with self.assertRaises(c.GlobalStop): lc.snapshot(self.path, ledger)
        self.sql("UPDATE dispatch SET state='unknown',run='other' WHERE route='memory'")
        with self.assertRaises(c.GlobalStop): lc.snapshot(self.path, ledger)
        self.sql("UPDATE dispatch SET run=? WHERE route='memory'", (self.run,))
        self.sql("UPDATE billing_window SET through_id=5")
        with self.assertRaises(c.GlobalStop): lc.snapshot(self.path, ledger)
        self.sql("UPDATE billing_window SET through_id=6,covered=5")
        with self.assertRaises(c.GlobalStop): lc.snapshot(self.path, ledger)

    def test_tariff_drift_and_cap_fail_closed(self):
        snap = lc.snapshot(self.path, ledger)
        counts = dict.fromkeys(c.ROUTES, 1)
        with self.assertRaises(c.GlobalStop): lc.config(self.base, snap, counts, T, 1, self.limits)
        self.base["profiles"]["X"]["maxBytes"] = 65536
        with self.assertRaises(c.GlobalStop):
            lc.config(self.base, snap, counts, T, 7701227, self.limits)
        with self.assertRaises(c.GlobalStop):
            self.ctrl.authorize("wrong", 0, counts, T, 7701227, set())
        with self.assertRaises(c.GlobalStop): self.ctrl.start("A", 0, 0, [])

    def test_no_silent_change_to_active_policy(self):
        b = self.plan["blocks"][0]
        self.ctrl.authorize(self.plan["sha"], 0, b["upper"], T, self.plan["blockCap"],
                            {tuple(g) for g in b["groups"]})
        self.ctrl.start("A", 0, 0, []); self.ctrl.stop()
        (self.dir/"pilot.json").write_text("{}")
        with self.assertRaises(c.GlobalStop): self.ctrl.start("D", 0, 0, [])


if __name__ == "__main__": unittest.main()
