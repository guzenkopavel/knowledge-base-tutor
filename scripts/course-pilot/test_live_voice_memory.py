from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import latency_voice_binding as binding
import latency_voice_check as check
import latency_voice_evidence as evidence
import voice_memory_runner as runner
from services.courses.storage import digest

T=dict(G=120000,X=15360,F=0,tutor=22000,grader=22000,memory=22000)


class FakeOps:
    def __init__(self): self.events=[]; self.fail=False
    def operator_lock(self): return nullcontext()
    def verify_approval(self,p): pass
    def assert_stopped(self): pass
    def assert_background_terminal(self): pass
    def snapshot(self): return {"last":1}
    def authorize_caps(self,*args): return {"fixture":True}
    def claim_run(self,*args): self.events.append("claim")
    def claim_arm(self,arm,slot): self.events.append("claim-"+arm)
    def start(self,arm,cfg): self.events.append("start-"+arm)
    def register_account(self,row): self.events.append("account-"+row["arm"])
    def browser(self,arm,*args):
        self.events.append("browser-"+arm)
        if self.fail: raise RuntimeError("fixture")
        return arm
    def verify_browser(self,raw): return {"verified":True}
    def wait_course_drain(self,s): pass
    def wait_background(self,s): return {"terminal":True}
    def drain_all(self): pass
    def stop(self): self.events.append("stop")
    def reconcile(self): self.events.append("reconcile")
    def assert_reconciled_and_within_caps(self,cfg): pass
    def finish_arm(self,*args): self.events.append("finish-"+args[1]["arm"])
    def quarantine(self,*args): self.events.append("quarantine")


class FakeDB:
    def __init__(self,rows,shown=True): self.rows=rows;self.shown=shown
    def execute(self,query,params):
        self.params=params
        if "shown_at" in query: return self
        return Rows(self.rows)
    def fetchone(self): return (self.shown,)
class Rows:
    def __init__(self,rows): self.rows=rows
    def fetchall(self): return self.rows


class Tests(unittest.TestCase):
    def setUp(self):
        self.plan=runner.register(str(uuid4()),T,{"last":1})
    def test_plan_and_guard(self):
        runner.verify(self.plan)
        self.assertNotEqual(self.plan["slots"][0]["subject"],self.plan["slots"][1]["subject"])
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve(); p=base/"voice-memory1-A"; p.mkdir(mode=0o700); (p/"credentials").mkdir(mode=0o700)
            parent=base/"voice-memory1"; parent.mkdir(mode=0o700)
            parent_seal=parent/"seal.json"; parent_seal.write_text("{}"); parent_seal.chmod(0o600)
            pilot=p/"pilot.json"; pilot.write_text("{}"); pilot.chmod(0o600)
            plan=p/"plan.json";plan.write_text(json.dumps(self.plan));plan.chmod(0o600)
            seal=p/"seal.json";seal.write_text(json.dumps({"config":{"plan.json":hashlib.sha256(plan.read_bytes()).hexdigest()},
                "parentSeal":hashlib.sha256(parent_seal.read_bytes()).hexdigest(), "pilotSha":hashlib.sha256(pilot.read_bytes()).hexdigest()}));seal.chmod(0o600)
            row=self.plan["slots"][0];token=p/"credentials"/(row["subject"]+".token")
            token.write_text("fixture");token.chmod(0o600)
            env=dict(LATENCY_ARM="A",PILOT_NEW_SUBJECT=row["subject"],COURSE_DIALOGUE_SUBJECT=row["subject"],
                COURSE_DIALOGUE_LOGIN_FILE=str(token),PILOT_DIALOGUE_SLOTS=json.dumps(self.plan["voices"]["A"]["slots"]),
                COURSES_DIALOGUE_VOICE_CAPS=json.dumps(self.plan["voiceCaps"]["A"]))
            self.assertEqual(binding.voice_binding(env,p),"fixture")
            for key,value in (("LATENCY_ARM","D"),("PILOT_DIALOGUE_SLOTS","[]"),
                              ("COURSES_DIALOGUE_VOICE_CAPS","{}"),("PILOT_NEW_SUBJECT","wrong")):
                with self.assertRaises(ValueError):binding.voice_binding(dict(env,**{key:value}),p)
    def test_order_and_quarantine(self):
        for arm in "AD":
            ops=FakeOps(); runner.execute(self.plan,ops,arm)
            self.assertEqual(ops.events,["claim","claim-"+arm,"start-"+arm,"account-"+arm,
                                        "browser-"+arm,"stop","reconcile","finish-"+arm])
        ops=FakeOps();ops.fail=True
        with self.assertRaises(RuntimeError):runner.execute(self.plan,ops,"A")
        self.assertNotIn("start-D",ops.events)
        self.assertEqual(ops.events[-3:],["stop","reconcile","quarantine"])
    def test_changed_ledger_and_drain_failure(self):
        ops=FakeOps()
        def changed(*args): raise ValueError("ledger changed")
        ops.authorize_caps=changed
        with self.assertRaises(ValueError):runner.execute(self.plan,ops,"A")
        self.assertEqual(ops.events,[])
        ops=FakeOps()
        def bad_drain(): raise TimeoutError("fixture")
        ops.drain_all=bad_drain
        with self.assertRaises(TimeoutError):runner.execute(self.plan,ops,"A")
        self.assertEqual(ops.events[-3:],["stop","reconcile","quarantine"])
        self.assertNotIn("start-D",ops.events)
    def test_journal_and_scope(self):
        msg="message"; user=digest([msg,"user"])
        rows=[(s,"committed","tutor",None,{"id":"x","rev":1},"cafe") for s in (user,msg)]
        self.assertTrue(evidence.journal(FakeDB(rows),subject="s",enrollment="e",message=msg,teacher="tutor",scene=None,lesson="cafe"))
        with patch.object(evidence.time,"sleep",lambda _: None):
            with self.assertRaises(TimeoutError):
                evidence.journal(FakeDB(rows,shown=False),subject="s",enrollment="e",message=msg,teacher="tutor",scene=None,lesson="cafe",timeout=.001)
        rows[0]=(user,"revoked","tutor",None,{},"cafe")
        with self.assertRaises(ValueError):
            evidence.journal(FakeDB(rows),subject="s",enrollment="e",message=msg,teacher="tutor",scene=None,lesson="cafe")
    def test_fact_semantics_are_not_substring_matches(self):
        self.assertIsNone(evidence.semantic_state("fact","Хорошо, буду объяснять по-русски."))
        for stage,text in (("correction","Ты играешь на альте, а не на скрипке."),
                           ("guitar","Ты играешь на альте и гитаре."),("withdrawal","Теперь ты играешь на гитаре, а не на альте."),
                           ("fact_check","Ты играешь на гитаре.")):
            self.assertEqual(evidence.semantic_state(stage,text),"confirmed")
        for stage,text in (("correction","Ты не играешь на альте."),("guitar","Ты играешь не на гитаре."),
                           ("withdrawal","Ты играешь на альте."),("fact_check","Не знаю, гитара?")):
            self.assertNotEqual(evidence.semantic_state(stage,text),"confirmed")
        self.assertEqual(evidence.semantic_state("fact_check","Ты играешь на гитаре и на альте."),"contradicted")
    def test_wrong_lesson_receipt(self):
        msg="message"; user=digest([msg,"user"])
        rows=[(s,"committed","tutor",None,{"id":"x","rev":1},"hotel") for s in (user,msg)]
        with self.assertRaises(TimeoutError):
            evidence.journal(FakeDB(rows),subject="s",enrollment="e",message=msg,teacher="tutor",scene=None,lesson="cafe",timeout=.001)
    def test_commitment_counts(self):
        promise="После задания дам два коротких английских примера о погоде."
        self.assertTrue(evidence.promise_ok(promise))
        self.assertTrue(evidence.promise_ok("After the lesson I will give two short English examples about weather."))
        for bad in ("Два примера о погоде?", "Не дам два примера о погоде после задания.",
                    "После задания дам один пример о погоде.", "После задания дам два примера о спорте."):
            self.assertFalse(evidence.promise_ok(bad))
        ref={"id":"personal","rev":1}
        for stage,n in (("promise",0),("partial",1),("repeat",1),("other",2),("personal",2)):
            own=dict(source=ref,promised=2,fulfilled=n,text=promise,evidence=[{}]*n)
            foreign=dict(source={"id":"other","rev":1},promised=1,fulfilled=0,text="other",evidence=[])
            self.assertTrue(evidence.commitments({"commitments":[foreign,own]},stage,promise,ref))
        with self.assertRaises(ValueError):
            evidence.commitments({"commitments":[dict(source=ref,promised=2,fulfilled=2,text=promise,evidence=[{},{}])]},"partial",promise,ref)
        with self.assertRaises(ValueError):
            evidence.commitments({"commitments":[dict(source=ref,promised=2,fulfilled=0,text="another",evidence=[])]},"partial",promise,ref)
        self.assertTrue(evidence.commitments({"commitments":[{"text":"mentor promise"}]},"mentor",""))
        with self.assertRaises(ValueError):
            evidence.commitments({"commitments":[{}]},"resume","")

    def test_result_requires_proofs_and_restored_scene(self):
        rows=[]
        for i,(stage,profile) in enumerate(zip(check.STAGES,["L","G","X","F"]+["L"]*4)):
            scene="scene1" if i in (0,6) else "scene2" if i==4 else "personal"
            proof="a"*32 if scene=="scene1" else "b"*32 if scene=="scene2" else "personal"
            row=dict(stage=stage,profile=profile,scene=scene,sceneProof=proof,teacher="mentor" if i==5 else "tutor",
                subject="c"*32,message=f"{i:032x}",delivery=f"{i+10:032x}",slot=f"{i+20:032x}",
                sound=True,ledger=True,journal=True,commitments=True,responseMatch=True,memoryState="ready",complete=i!=1)
            if i==1:row.update(partial=True,asr=True,partialProof="d"*64)
            if i==2:row["repeat"]=True
            rows.append(row)
        obj=dict(status="complete",sameSubject=True,windows=["correction","withdrawal"],
                 factProofs={k:"confirmed" for k in ("correction","guitar","withdrawal","fact_check")},
                windowProofs=["a"*64,"b"*64],stages=rows)
        self.assertTrue(check.validate_result(obj))
        for i,key,val in ((1,"partialProof",""),(1,"asr",False),(5,"teacher","tutor"),
                          (6,"sceneProof","e"*32),(7,"commitments",False),(3,"journal",False)):
            old=rows[i][key];rows[i][key]=val
            self.assertFalse(check.validate_result(obj));rows[i][key]=old

if __name__=="__main__":unittest.main()
