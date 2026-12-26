import copy
import unittest
from coordinator import actions, digest, hold
from ordered_coordinator import register_ordered, validate_ordered

RUN="00000000-0000-4000-8000-000000000001"
TARIFFS=dict(G=120000,F=0,X=15360,tutor=22000,grader=22000,memory=22000)

class OrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=register_ordered(RUN,TARIFFS,6_500_000)
        cls.by=validate_ordered(cls.plan)
    def meta(self,i):
        return self.by[self.plan["blocks"][i]["stages"][0]["slots"][0]]["metadata"]
    def test_full_coverage_and_pairs(self):
        slots=[s for b in self.plan["blocks"] for st in b["stages"] for s in st["slots"]]
        self.assertEqual(len(slots),2016)
        self.assertEqual(len(set(slots)),2016)
        self.assertEqual(set(slots),set(self.by))
        original={}
        for a in actions(RUN):
            original.setdefault(a["metadata"]["pair"],[]).append(a["metadata"]["version"])
        actual={}
        for s in slots:
            m=self.by[s]["metadata"]
            actual.setdefault(m["pair"],[]).append(m["version"])
        self.assertEqual(original,actual)
        self.assertEqual(len(actual),1008)
    def test_priority(self):
        self.assertEqual([(self.meta(i)["profile"],self.meta(i)["kind"]) for i in range(6)],
                         [(v,k) for v in ("G","F","X") for k in ("role","personal")])
        self.assertEqual({(self.meta(i)["series"],self.meta(i)["mode"],self.meta(i)["case"]) for i in range(6,18)},
                         {(s,m,c) for s in (1,2) for m in ("review","auto") for c in ("success","error","help")})
        self.assertTrue(all(self.meta(i)["profile"] in ("G","F","X") for i in range(6,24)))
        self.assertEqual({(self.meta(i)["phase"],self.meta(i)["action"]) for i in range(18,24)},
                         {(p,a) for p in ("early","middle","late") for a in ("speech","button")})
        self.assertEqual({self.meta(i)["kind"] for i in range(24,28)},{"role","personal","feedback","interrupt"})
        self.assertTrue(all(self.meta(i)["profile"]=="L" for i in range(24,28)))
    def test_cap_and_digest(self):
        p=self.plan
        self.assertTrue(all(b["holdMicro"]<=p["blockCap"] and b["holdMicro"]==hold(b["upper"],TARIFFS) for b in p["blocks"]))
        q=copy.deepcopy(p)
        q.pop("sha")
        self.assertEqual(digest(q),p["sha"])
        self.assertEqual(register_ordered(RUN,TARIFFS,6_500_000)["sha"],p["sha"])
    def test_personal_continuation_reserves_full_memory_window(self):
        from coordinator import upper
        rows=list(actions(RUN))
        for row in rows:
            m=row["metadata"]
            expected=96 if m["kind"]=="personal" and m.get("start")=="continuation" else 16
            self.assertEqual(upper(m)["memory"],expected)
        m=next(r["metadata"] for r in rows if r["metadata"]["kind"]=="personal"
               and r["metadata"].get("start")=="continuation" and r["metadata"]["profile"]=="G")
        counts=upper(m)
        self.assertEqual((counts["memory"],counts["G"],counts["tutor"]),(96,8,8))
        self.assertEqual(2*hold({k:counts[k] for k in TARIFFS},TARIFFS),6_496_000)
        with self.assertRaisesRegex(ValueError,"Pair exceeds block ceiling"):
            register_ordered(RUN,TARIFFS,6_495_999)
    def test_reordering_rejected_even_with_new_hash(self):
        q=copy.deepcopy(self.plan)
        q["blocks"][0],q["blocks"][1]=q["blocks"][1],q["blocks"][0]
        for i,b in enumerate(q["blocks"]): b["index"]=i
        q.pop("sha"); q["sha"]=digest(q)
        with self.assertRaises(ValueError): validate_ordered(q)
    def test_missing_or_changed_slot_rejected(self):
        q=copy.deepcopy(self.plan)
        q["blocks"][0]["stages"][0]["slots"][0]=q["blocks"][1]["stages"][0]["slots"][0]
        q.pop("sha"); q["sha"]=digest(q)
        with self.assertRaises(ValueError): validate_ordered(q)
    def test_unstarted_report_preserves_denominator(self):
        from latency_pairs import matched
        from coordinator import decode_registered
        rows=matched(list(actions(RUN)),[])
        self.assertEqual(len(rows),2016)
        self.assertTrue(all(r["outcome"]=="not_started" for r in rows))
        report=decode_registered(self.plan,[])
        self.assertTrue(report)
        for result in report.values():
            if isinstance(result,dict) and "A" in result and "D" in result:
                for arm in ("A","D"):
                    self.assertEqual(result[arm]["started"],0)
    def test_cost_shortfall_stops_prefix(self):
        remaining=7668560
        admitted=[]
        for b in self.plan["blocks"]:
            if b["holdMicro"]>remaining: break
            remaining-=b["holdMicro"]; admitted.append(b["index"])
        self.assertEqual(admitted,[0])
        self.assertEqual(remaining,4956560)
        self.assertEqual(self.plan["blocks"][1]["holdMicro"],6496000)


from unittest.mock import patch
from coordinator import GlobalStop, GroupBlocked
from ordered_coordinator import execute_strict_block

class FakeOps:
    def __init__(self,fail=None):
        self.events=[]
        self.fail=fail
    def event(self,name):
        self.events.append(name)
        if name==self.fail: raise RuntimeError(name)
    def authorize(self,*args):
        self.event("authorize")
        if self.fail=="refuse": raise GroupBlocked({("test",)})
    def begin(self,*args): self.event("begin")
    def start(self,*args): self.event("start"); return {}
    def execute(self,action,env):
        self.event("execute")
        return dict(slot=action["slot"],stdout="",semanticState="ok")
    def classify(self,*args):
        self.event("classify")
        return "block" if self.fail=="block" else "continue"
    def stop(self): self.event("stop")
    def drain_and_reconcile(self): self.event("drain")
    def finish(self,*args): self.event("finish")

class StrictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=register_ordered(RUN,TARIFFS,6_500_000,max_pairs=1,
            parent=dict(run="00000000-0000-4000-8000-000000000002",
                        planSha="1"*64,slotsSha="2"*64,registrationSha="3"*64))
    def run_block(self,ops):
        with patch("coordinator.decode_action",return_value={"outcome":"ok"}):
            execute_strict_block(self.plan,0,ops)
    def test_success(self):
        op=FakeOps()
        self.run_block(op)
        self.assertEqual(op.events,["authorize","begin","start","execute","classify","stop",
                                    "start","execute","classify","stop","drain","finish"])
    def test_refusal_never_skips_or_begins(self):
        op=FakeOps("refuse")
        with self.assertRaises(GlobalStop): self.run_block(op)
        self.assertEqual(op.events,["authorize"])
    def test_block_never_skips_or_retries(self):
        op=FakeOps("block")
        with self.assertRaises(GlobalStop): self.run_block(op)
        self.assertEqual(op.events,["authorize","begin","start","execute","classify","stop","drain"])
    def test_failed_execute_stops_and_drains_without_finish(self):
        op=FakeOps("execute")
        with self.assertRaisesRegex(RuntimeError,"execute"): self.run_block(op)
        self.assertEqual(op.events,["authorize","begin","start","execute","stop","drain"])
    def test_failed_stop_never_reconciles(self):
        op=FakeOps("stop")
        with self.assertRaisesRegex(RuntimeError,"stop"): self.run_block(op)
        self.assertNotIn("drain",op.events)
        self.assertNotIn("finish",op.events)
    def test_failed_drain_never_finishes(self):
        op=FakeOps("drain")
        with self.assertRaisesRegex(RuntimeError,"drain"): self.run_block(op)
        self.assertNotIn("finish",op.events)

if __name__=="__main__":
    unittest.main()
