"""Offline lifecycle and ledger tests; no provider or service is contacted."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import nullcontext
from unittest.mock import patch
from uuid import uuid4

import course_load as c
import protocol as p
from latency_voice_ops import policy


class CourseLoadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.old = root / "old"
        self.old.mkdir(mode=0o700)
        self.base = root / "load1"
        self.router = root / "router"
        self.router.write_text("fixture only")
        self.router.chmod(0o600)
        self.run_id = str(uuid4())
        self.counts = dict.fromkeys(p.ROUTES, 1)
        self.tariffs = dict(G=120000, F=0, X=15360, tutor=22000, grader=22000, memory=22000)
        def tariff(r):
            return dict(tariff="dec24-xai-15" if r == "X" else r, requests=10,
                        microUsd=10000000, perRequest=self.tariffs[r], maxBytes=1024)
        cfg = dict(run=self.run_id, total=10000000, requests=100, googleRoute="google-vertex/global",
                   fishVoice="c35aeeb5f9c145199fbffdbc2ef8ed95",
                   profiles={r:tariff(r) for r in ("G","F","X")},
                   **{r:tariff(r) for r in ("tutor","grader","memory")})
        (self.old / "pilot.json").write_text(json.dumps(cfg))
        (self.old / "pilot.json").chmod(0o600)
        (self.old / "start-usage").write_text("fixture")
        with sqlite3.connect(self.old / "cost.sqlite") as db:
            db.executescript("""CREATE TABLE dispatch(run,slot,ordinal,route,state,reserve,actual,status,tariff,bytes);
              CREATE TABLE billing_window(seq,through_id,covered,router_micro,xai_bound);
              CREATE TABLE memory_receipt(run,slot,ordinal,nano);""")
            for r in p.ROUTES:
                db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (self.run_id, str(uuid4()), 0, r, "unknown", self.tariffs[r], None, 200,
                            tariff(r)["tariff"], 10))
            db.execute("INSERT INTO billing_window VALUES(1,6,6,500000,10000)")
        nominal = {r:self.tariffs[r] for r in p.ROUTES}
        self.stack = []
        for ctx in (patch.object(c,"OLD",self.old), patch.object(c,"BASE",self.base),
                    patch.object(c,"operator_lock",side_effect=nullcontext),
                    patch.object(c,"fingerprint",return_value={"fixture":"stable"}),
                    patch.object(c,"policy",side_effect=lambda old,snap,upper: policy(old,snap,upper,nominal))):
            self.stack.append(ctx)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_plan_and_tamper(self):
        run = str(uuid4())
        rows = p.validate(run, p.schedule(run))
        self.assertEqual(len(rows), 22)
        self.assertEqual(sum(len(r["slots"]) for r in rows), 50)
        self.assertEqual([r["arm"] for r in rows[:4]], ["A","D","D","A"])
        rows[0]["slots"][0] = str(uuid4())
        with self.assertRaises(ValueError):
            p.validate(run, rows)
        with self.assertRaises(ValueError):
            p.group_bound(rows[0], dict(self.tariffs, G=1))

    def test_prepare_and_approval_binding(self):
        c.prepare()
        c.prepare_group(0, self.router)
        group = self.base / "group-0"
        approval = c.sha(group / "manifest.json")
        c.verify_group(0, approval)
        with self.assertRaises(ValueError):
            c.verify_group(0, "0"*64)
        cfg = c.read(group / "pilot.json")
        cfg["profiles"]["G"]["perRequest"] = 1
        (group / "pilot.json").write_text(json.dumps(cfg))
        with self.assertRaises(ValueError):
            c.verify_group(0, approval)
        with self.assertRaises(ValueError):
            c.prepare_group(1, self.router)

    def test_ledger_exact_slots_and_no_extra_dispatch(self):
        c.prepare()
        c.prepare_group(0, self.router)
        group = self.base / "group-0"
        m = c.read(group / "manifest.json")
        row = m["row"]
        with sqlite3.connect(self.old / "cost.sqlite") as db:
            db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (self.run_id,row["slots"][0],0,"G","unknown",120000,None,200,"G",10))
        c.verify_delta(group,m)
        with sqlite3.connect(self.old / "cost.sqlite") as db:
            db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (self.run_id,str(uuid4()),0,"F","unknown",0,None,200,"F",10))
        with self.assertRaises(ValueError):
            c.verify_delta(group,m)

    def test_cancel_requires_no_dispatch_for_queued_slot(self):
        c.prepare()
        c.prepare_group(0, self.router)
        group = self.base / "group-0"
        cfg = c.read(self.old / "pilot.json")
        (group / "pilot.json").write_text(json.dumps(cfg))
        row = next(r for r in p.schedule(str(uuid4())) if r["cancel"] and r["profiles"] == ["G","F"])
        m = dict(row=row, before=c.boundary()[0], bound=p.group_bound(row, self.tariffs))
        with sqlite3.connect(self.old / "cost.sqlite") as db:
            for i in (0, 2):
                route = row["attempts"][i]
                db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?,?,?)",
                           (self.run_id,row["slots"][i],0,route,"unknown",self.tariffs[route],
                            None,200,route,10))
            db.execute("INSERT INTO dispatch VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (self.run_id,row["slots"][1],0,"F","unsent",0,0,None,"F",10))
        self.assertEqual(c.verify_delta(group,m)["G"], 1)
        with sqlite3.connect(self.old / "cost.sqlite") as db:
            db.execute("UPDATE dispatch SET state='unknown',actual=NULL,status=200 WHERE slot=?",
                       (row["slots"][1],))
        with self.assertRaises(ValueError):
            c.verify_delta(group,m)

    def test_changed_router_and_failed_child_quarantine(self):
        c.prepare()
        c.prepare_group(0,self.router)
        group = self.base / "group-0"
        approval = c.sha(group / "manifest.json")
        self.router.write_text("changed")
        with self.assertRaises(ValueError):
            c.run(0,approval,self.router)
        self.assertFalse((group/"started").exists())
        self.router.write_text("fixture only")
        class Failed:
            returncode=1
            def communicate(self,timeout): return b"", None
            def poll(self): return 1
        with patch.object(c.subprocess,"Popen",return_value=Failed()):
            with self.assertRaises(ValueError):
                c.run(0,approval,self.router)
        self.assertTrue((group/"started").exists())
        self.assertTrue((self.base/"quarantine").exists())
        with self.assertRaises(ValueError):
            c.run(0,approval,self.router)

    def test_result_rejects_unproven_and_foreign(self):
        row = p.schedule(str(uuid4()))[0]
        m=dict(admitted=1,denied=0,waiting=0,released=1,firstMs=20,waitMs=0,
               audioPackets=1,dispatched=1,complete=True,stopped=False,late=0,foreign=0)
        result=dict(index=0,arm="A",status="pass",metrics=[m],overlap=None)
        p.validate_result(row,result)
        for change in (dict(foreign=1),dict(released=0),dict(admitted=0),dict(firstMs=None)):
            with self.assertRaises(ValueError):
                p.validate_result(row,dict(result,metrics=[dict(m,**change)]))


if __name__ == "__main__":
    unittest.main()
