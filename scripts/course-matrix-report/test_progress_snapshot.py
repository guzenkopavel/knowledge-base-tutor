"""Offline synthetic tests for closed-prefix evidence and billing."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
import progress_snapshot as p
import ordered_report as ordered
from ordered_coordinator import register_ordered

RUN = "12345678-1234-4234-8234-123456789abc"
TARIFFS = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)


class SnapshotTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = register_ordered(RUN, TARIFFS, 6500000)
        cls.actions = list(ordered.actions(RUN))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def write(self, name, value):
        (self.base/name).write_text(json.dumps(value))

    def test_spans_only_matching_aliases_and_ignore_partial_tail(self):
        trace, call, turn = "a"*32, "b"*32, "c"*32
        events = [
            dict(service="courses",trace=trace,stage="semantic_ready",ok=True,duration_us=0),
            dict(service="courses",trace=trace,stage="completion_http",ok=True,duration_us=1500),
            dict(call=call,turn=turn,stage="dispatch",offset=10,duration=0),
            dict(call=call,turn=turn,stage="provider_pcm",offset=30,duration=0),
            dict(call=call,turn="d"*32,stage="permission",offset=0,duration=100),
        ]
        (self.base/"spans").write_bytes(b"".join((json.dumps(e)+"\n").encode() for e in events)+b'{"partial"')
        c,v,s = p.spans_for(self.base/"spans",{trace},{(call,turn)})
        self.assertEqual(s[trace],"ready")
        self.assertEqual(c[trace],[("completion_http",1.5,True)])
        self.assertEqual(len(v[(call,turn)]),2)

    def test_only_closed_prefix_and_tamper(self):
        reg = dict(schema=1,planSha=self.plan["sha"],slotsSha=p.digest(self.actions),initial={"run":RUN})
        self.write("matrix-manifest.json",reg)
        self.write("plan.json",self.plan)
        self.write("matrix-slots.json",self.actions)
        block=self.plan["blocks"][0]
        order=[s for st in block["stages"] for s in st["slots"]]
        self.write("block-0.start",dict(sha=self.plan["sha"],slots=order,upper=block["upper"]))
        self.write("block-0.done",dict(sha=self.plan["sha"],status="reconciled"))
        (self.base/"results").mkdir()
        by_slot={a["slot"]:a["metadata"] for a in self.actions}
        for i,slot in enumerate(order):
            m=by_slot[slot]
            trace=dict(message=f"{i+1:032x}",call=f"{i+3:032x}",turn=f"{i+5:032x}")
            raw=dict(version={"A":"base","D":"candidate"}[m["version"]],engine=m["engine"],
                mode=m["mode"],kind=m["kind"],run=m["run"],scenario=m["scenario"],start=m["start"],
                outcome="lost",binding=dict(profile=m["profile"],slot=slot),trace=trace)
            env=dict(slot=slot,stdout=json.dumps(raw),semanticState="unknown",bindingVerified=True)
            folder="results/"+slot
            (self.base/(folder+".start")).write_text("started\n")
            self.write(folder+".json",env)
            self.write(folder+".classification.json",dict(safety="clear",browserOutcome="lost",
                                                         evidence="dialogue_unproven"))
        (self.base/"spans.jsonl").write_text("")
        (self.base/"block-1.start").write_text("in progress, ignored")
        with patch.object(p,"billing",return_value=[dict(fromWindow=1,toWindow=2,
                routerAccountDeltaMicroUsd=1,xaiBoundDeltaMicroUsd=0,sharedBoundDeltaMicroUsd=1)]):
            result=p.snapshot(self.base,p.digest(reg),1)
            self.assertEqual(result["observedSlots"],2)
            self.assertEqual(result["plannedSlots"],2016)
            self.assertEqual(len(result["pairedComparisons"]),1)
            self.assertNotIn(RUN,json.dumps(result))
            classification=self.base/"results"/(order[0]+".classification.json")
            saved=classification.read_text()
            classification.write_text('{"safety":"clear","browserOutcome":"ok","evidence":"dialogue_measured"}')
            with self.assertRaises(ValueError):
                p.snapshot(self.base,p.digest(reg),1)
            classification.write_text(saved)
            (self.base/"block-0.done").unlink()
            with self.assertRaises(ValueError):
                p.snapshot(self.base,p.digest(reg),1)

    def test_feedback_metrics_require_valid_completed_cursor(self):
        row=dict(kind="feedback",mode="review",outcome="ok",fullCursor=True,
                 marks=dict(speechEnd=0,review=10,submit=20,receipt=30,verdict=40,
                            screen=45,content=60,end=80))
        self.assertEqual(p.feedback_metrics(row),dict(C1=10,C2=20,C3=10))
        self.assertIsNone(p.feedback_metrics(dict(row,fullCursor=False)))
        self.assertIsNone(p.feedback_metrics(dict(row,outcome="unknown")))
        bad=dict(row,marks=dict(row["marks"],content=39))
        self.assertIsNone(p.feedback_metrics(bad))

    def test_full_snapshot_interrupt_speech_button_and_unproven(self):
        reg=dict(schema=1,planSha=self.plan["sha"],slotsSha=p.digest(self.actions),initial={"run":RUN})
        self.write("matrix-manifest.json",reg)
        self.write("plan.json",self.plan)
        self.write("matrix-slots.json",self.actions)
        by_slot={a["slot"]:a for a in self.actions}
        blocks=self.plan["blocks"]
        first={}
        for i,b in enumerate(blocks):
            for st in b["stages"]:
                for slot in st["slots"]:
                    m=by_slot[slot]["metadata"]
                    if m["kind"]=="interrupt":
                        first.setdefault(m["action"],i)
            if set(first)=={"speech","button"}:
                break
        self.assertEqual(set(first),{"speech","button"})
        count=max(first.values())+1
        (self.base/"results").mkdir()
        (self.base/"spans.jsonl").write_text("")
        interrupt_count=0
        bad_slot=None
        for b in blocks[:count]:
            order=[slot for st in b["stages"] for slot in st["slots"]]
            i=b["index"]
            self.write(f"block-{i}.start",dict(sha=self.plan["sha"],slots=order,upper=b["upper"]))
            self.write(f"block-{i}.done",dict(sha=self.plan["sha"],status="reconciled"))
            for slot in order:
                action=by_slot[slot]
                m=action["metadata"]
                raw=dict(version={"A":"base","D":"candidate"}[m["version"]],engine=m["engine"],
                         mode=m["mode"],kind=m["kind"],run=m["run"],scenario=m["scenario"],
                         outcome="lost",binding=dict(profile=m["profile"],slot=slot))
                for k in ("phase","start"):
                    if m.get(k):
                        raw[k]=m[k]
                if m["kind"]=="interrupt":
                    interrupt_count+=1
                    raw["outcome"]="ok"
                    raw["marks"]=dict(sound=10,interruptStart=100,detected=130,
                                      stopCall=140,stopped=170,listen=180)
                    if bad_slot is None and m["action"]=="speech":
                        bad_slot=slot
                        del raw["marks"]["stopped"]
                stdout=json.dumps(raw)
                decoded=p.decode_action(action,stdout,"unknown")
                stem="results/"+slot
                (self.base/(stem+".start")).write_text("started\n")
                self.write(stem+".json",dict(slot=slot,stdout=stdout,semanticState="unknown",bindingVerified=True))
                self.write(stem+".classification.json",dict(safety="clear",browserOutcome=raw["outcome"],
                                                            evidence=p.expected_classification(decoded)))
        bills=[dict(fromWindow=i,toWindow=i+1,routerAccountDeltaMicroUsd=0,
                    xaiBoundDeltaMicroUsd=0,sharedBoundDeltaMicroUsd=0) for i in range(count)]
        with patch.object(p,"billing",return_value=bills):
            result=p.snapshot(self.base,p.digest(reg),count)
            stops=[r for r in result["rows"] if r["kind"]=="interrupt"]
            self.assertEqual(len(stops),interrupt_count)
            self.assertEqual({r["action"] for r in stops},{"speech","button"})
            self.assertEqual(sum(r["stop"] is None for r in stops),1)
            self.assertTrue(all(r["stop"]["C5"]==40 for r in stops if r["stop"] is not None))
            totals=result["interruptions"]["totals"]
            self.assertEqual(sum(g["valid"] for g in totals),interrupt_count-1)
            self.assertEqual(sum(g["unproven"] for g in totals),1)
            lesson_cells=[g for g in result["interruptions"]["cells"] if g["valid"]]
            self.assertTrue(lesson_cells)
            self.assertTrue(all(g["quantiles"]["C5"]["n"] < 10 for g in lesson_cells))
            self.assertTrue(all(g["timingStatus"] != "pass" for g in lesson_cells))
            # A foreign binding cannot become a valid interruption.
            path=self.base/"results"/(bad_slot+".json")
            env=json.loads(path.read_text())
            raw=json.loads(env["stdout"])
            raw["binding"]["slot"]="foreign"
            env["stdout"]=json.dumps(raw)
            path.write_text(json.dumps(env))
            with self.assertRaises(ValueError):
                p.snapshot(self.base,p.digest(reg),count)

    def test_stop_boundaries_and_button_are_proven(self):
        row=dict(outcome="ok",marks=dict(sound=10,interruptStart=100,detected=180,
                                          stopCall=120,stopped=150,listen=200))
        result=p.stop_metrics(row,"speech")
        self.assertEqual(result["C5"],0)
        self.assertEqual(result["signedStopDelta"],-30)
        self.assertEqual(result["startToStop"],50)
        self.assertIsNone(p.stop_metrics(row,"button"))
        button=dict(row,marks=dict(row["marks"],detected=110,stopCall=120,stopped=150))
        self.assertEqual(p.stop_metrics(button,"button")["C5"],40)
        for key in ("sound","interruptStart","detected","stopCall","stopped","listen"):
            m=dict(button["marks"])
            del m[key]
            self.assertIsNone(p.stop_metrics(dict(button,marks=m),"button"))
        self.assertIsNone(p.stop_metrics(dict(button,outcome="unknown"),"button"))
        self.assertIsNone(p.stop_metrics(dict(button,marks=dict(button["marks"],stopped=119)),"button"))

    def test_continuity_strict_threshold_and_unknown(self):
        good=dict(outcome="ok",fullCursor=True,marks=dict(sound=10,end=1000),gaps=[250])
        bad=dict(good,gaps=[251,300])
        unknown=dict(good,fullCursor=False)
        stopped=dict(good,outcome="cancelled")
        result=p.continuity_metrics([good]*19+[bad,unknown,stopped])
        self.assertEqual((result["started"],result["observed"],result["unknown"],
                          result["intentionalStops"]),(21,20,1,1))
        self.assertEqual((result["gapCount"],result["gapMaxMs"],result["gapSumMs"]),(2,300,551))
        self.assertIsNone(result["rate"])
        self.assertIsNone(result["passesObserved"])
        self.assertFalse(p.continuity_metrics([good]*19+[bad])["passesObserved"])
        self.assertTrue(p.continuity_metrics([good]*20+[bad])["passesObserved"])
        self.assertEqual(p.continuity_metrics([dict(good,gaps=None)])["unknown"],1)
        self.assertEqual(p.continuity_metrics([dict(good,marks=dict(sound=10))])["unknown"],1)
        self.assertEqual(p.continuity_metrics([dict(good,gaps=[True])])["unknown"],1)

    def test_cursor_evidence_is_independent_of_word_outcome(self):
        lost=dict(outcome="unknown", browserOutcome="lost", cursorBindingVerified=True,
                  fullCursor=True, marks=dict(sound=10,end=1000), gaps=[250,251,300])
        conservative=p.continuity_metrics([lost])
        self.assertEqual((conservative["observed"],conservative["unknown"]),(0,1))
        cursor=p.continuity_metrics([lost],cursor_only=True)
        self.assertEqual((cursor["started"],cursor["observed"],cursor["unknown"],
                          cursor["affected"],cursor["gapCount"],cursor["gapSumMs"]),(1,1,0,1,2,551))
        self.assertIsNone(cursor["passesObserved"])
        self.assertEqual(lost["browserOutcome"],"lost")
        for invalid in (dict(lost,cursorBindingVerified=False),dict(lost,fullCursor=False),
                        dict(lost,marks=dict(sound=10)),dict(lost,marks=dict(sound=10,end=9)),
                        dict(lost,gaps=[True]),dict(lost,gaps=None)):
            self.assertEqual(p.continuity_metrics([invalid],cursor_only=True)["unknown"],1)
        self.assertEqual(p.continuity_metrics([dict(lost,outcome="cancelled")],
                                              cursor_only=True)["intentionalStops"],1)

    def test_markdown_table_widths_and_permission_values(self):
        row=dict(number=1,block=0,arm="D",profile="G",kind="role",browserOutcome="ok",
                 semantic="ready",submitReplyMs=1,replySpeakMs=2,speakBrowserPcmMs=3,
                 submitSoundMs=4,providerDispatchPcmMs=5,c4Ms=6,permissionMs=[11,99],
                 dispatchPermissionMs=[22],courseAuthorizeMs=[33],completionHttpMs=[44],
                 gapsMs=[10,250,251,600])
        data=dict(closedBlocks=1,plannedBlocks=2,observedSlots=1,plannedSlots=2,outsidePrefix=1,
                  c4UsablePairs=0,rows=[row],pairedComparisons=[
                    dict(pairNumber=1,profile="G",kind="role",
                         candidateMinusControlMs=dict(submitSoundMs=-12,c4Ms=34))],billing=[
                    dict(block=0,fromWindow=45,toWindow=47,routerAccountDeltaMicroUsd=611,
                         xaiBoundDeltaMicroUsd=0,sharedBoundDeltaMicroUsd=611)],
                  billingTotal=dict(fromWindow=45,toWindow=47,routerAccountDeltaMicroUsd=611,
                                    xaiBoundDeltaMicroUsd=0,sharedBoundDeltaMicroUsd=611),
                  interruptions=dict(phases=[dict(arm="D",profile="G",action="speech",phase="early",
                    planned=10,observed=1,valid=1,unproven=0,outsidePrefix=9,
                    outcomes={"ok":1},quantiles={"C5":None},timingStatus="incomplete",noResumeObserved=1)]),
                  continuity=[dict(arm="D",profile="G",kind="role",mode="review",planned=36,
                    observedRows=1,started=1,affected=0,unknown=1,intentionalStops=0,
                    gapCount=0,gapMaxMs=None,gapSumMs=0,rate=None,rateLower=0,rateUpper=1,status="incomplete")],
                  notes=[],limitations=[],externalEvidence=None)
        groups=[]
        for line in p.markdown(data).splitlines():
            if line.startswith("|"):
                cells=[v.strip() for v in line.strip("|").split("|")]
                if not groups or len(groups[-1])==0:
                    groups.append([])
                groups[-1].append(cells)
            elif groups and groups[-1]:
                groups.append([])
        groups=[g for g in groups if g]
        self.assertEqual(len(groups),7)
        for group in groups:
            for cells in group:
                self.assertEqual(len(cells),len(group[0]))
        self.assertEqual(groups[2][0],["№","Первое permission","Макс. permission",
            "dispatch permission","course authorize","completion HTTP","Число пауз >250","Макс. пауза >250"])
        self.assertEqual(groups[2][2],["1","11","99","22","33","44","2","600"])
        self.assertEqual(groups[0][2],["1","0","D","G","role","ok","ready","1","2","3","4","5","6"])
        self.assertEqual(groups[1][2],["1","G","role","-12","34"])
        self.assertEqual(groups[3][2],["speech","early","10","1","1","0","9"])
        self.assertEqual(groups[4][2][:9],["D","G","speech","early","10","1","1","0","9"])
        self.assertEqual(groups[5][2],["D","G","role","review","36","1","0","1","0",
                                      "0","—","0","—","0–100%","incomplete"])
        self.assertEqual(groups[6][2],["0","45→47","611","0","611"])
        self.assertEqual(groups[6][3],["Всего","45→47","611","0","611"])

    def test_billing_closed_boundaries_and_pending(self):
        for suffix,t in (("start",100),("done",200)):
            f=self.base/("block-0."+suffix)
            f.touch()
            os.utime(f,(t,t))
        dbpath=self.base/"cost.sqlite"
        with closing(sqlite3.connect(dbpath)) as db, db:
            db.executescript("""
                CREATE TABLE billing_window(seq,through_id,opening,closing,router_micro,
                    xai_bound,key_tag,covered,checked,run);
                CREATE TABLE dispatch(run,state);
            """)
            db.executemany("INSERT INTO billing_window VALUES(?,?,?,?,?,?,?,?,?,?)",[
                (45,0,10,10,1,2,"key",0,90000,RUN),
                (47,1,10,21,12,2,"key",1,190000,RUN),
                (48,2,10,40,31,2,"key",2,210000,RUN)])
            db.execute("INSERT INTO dispatch VALUES(?,?)",(RUN,"unknown"))
        out=p.billing(self.base,{"initial":{"run":RUN}},1)
        self.assertEqual(out[0]["toWindow"],47)
        self.assertEqual(out[0]["routerAccountDeltaMicroUsd"],11)
        with closing(sqlite3.connect(dbpath)) as db, db:
            db.execute("UPDATE dispatch SET state='dispatched'")
        with self.assertRaises(ValueError):
            p.billing(self.base,{"initial":{"run":RUN}},1)


class RevisionSnapshotTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from coordinator import ROUTES
        cls.old_plan = register_ordered(RUN, TARIFFS, 6500000)
        cls.old_rows = list(ordered.actions(RUN))
        cls.pilot=dict(run=RUN,total=10000000,googleRoute="google-vertex/global",profiles={})
        for route in ROUTES:
            policy=dict(perRequest=TARIFFS[route],maxBytes=1024,
                        tariff="dec24-xai-15" if route=="X" else "test-"+route)
            if route in ("G","X","F"):
                cls.pilot["profiles"][route]=policy
            else:
                cls.pilot[route]=policy
        cls.limits={k:dict(requests=100000,microUsd=10000000000) for k in ROUTES}
        cls.initial=dict(counts={k:int(k=="G") for k in ROUTES},
            routeSpent={k:120000 if k=="G" else 0 for k in ROUTES},
            spent=120000,through=1,last=1,run=RUN)
        cls.old_reg = dict(schema=1, planSha=cls.old_plan["sha"], slotsSha=p.digest(cls.old_rows),
                           baseSha=p.digest(cls.pilot), limits=cls.limits, tariffs=TARIFFS,
                           initial=cls.initial)
        parent = dict(run=RUN, planSha=cls.old_plan["sha"], slotsSha=p.digest(cls.old_rows),
                      registrationSha=p.digest(cls.old_reg))
        cls.new_run = "22345678-1234-4234-8234-123456789abc"
        cls.plan = register_ordered(cls.new_run, TARIFFS, 6500000, parent=parent)
        cls.rows = list(ordered.actions(cls.new_run))
        cls.reg = dict(cls.old_reg, schema=2, parent=parent, planSha=cls.plan["sha"],
                       slotsSha=p.digest(cls.rows))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.old, self.base = root/"matrix1", root/"matrix2"
        self.old.mkdir()
        self.base.mkdir()
        for folder, plan, rows, reg in ((self.old,self.old_plan,self.old_rows,self.old_reg),
                                        (self.base,self.plan,self.rows,self.reg)):
            for name, value in (("plan.json",plan),("matrix-slots.json",rows),
                                ("matrix-manifest.json",reg)):
                (folder/name).write_text(json.dumps(value))
        (self.base/"results").mkdir()
        (self.base/"pilot-base.json").write_text(json.dumps(self.pilot))
        approval=dict(campaign="matrix2",parent=self.reg["parent"],block=0,
            planSha=self.plan["sha"],baseSha=self.reg["baseSha"],limits=self.limits,
            tariffs=TARIFFS,baseline=self.initial)
        (self.base/"approval-0.json").write_text(json.dumps(approval))
        from ledger_controller import config
        cfg=config(self.pilot,self.initial,self.plan["blocks"][0]["upper"],
                   TARIFFS,self.plan["blockCap"],self.limits)
        (self.base/"policy-0.json").write_text(json.dumps(cfg))
        block = self.plan["blocks"][0]
        self.slots = [s for stage in block["stages"] for s in stage["slots"]]
        (self.base/"block-0.start").write_text(json.dumps(dict(
            sha=self.plan["sha"], slots=self.slots, upper=block["upper"])))
        (self.base/"block-0.done").write_text(json.dumps(dict(
            sha=self.plan["sha"],status="reconciled")))
        for name,t in (("block-0.start",100),("block-0.done",200)):
            os.utime(self.base/name,(t,t))
        by_slot={a["slot"]:a["metadata"] for a in self.rows}
        for slot in self.slots:
            m=by_slot[slot]
            raw=dict(version={"A":"base","D":"candidate"}[m["version"]],engine=m["engine"],
                     mode=m["mode"],kind=m["kind"],run=m["run"],scenario=m["scenario"],
                     outcome="lost",binding=dict(profile=m["profile"],slot=slot))
            for key in ("phase","start"):
                if m.get(key):
                    raw[key]=m[key]
            stdout=json.dumps(raw)
            decoded=p.decode_action(dict(slot=slot,metadata=m),stdout,"unknown")
            stem=self.base/"results"/slot
            Path(str(stem)+".start").write_text("started\n")
            Path(str(stem)+".json").write_text(json.dumps(dict(
                slot=slot,stdout=stdout,semanticState="unknown",bindingVerified=True,
                hindsight=dict(state="unknown",counts={},classes={}),load=None)))
            counts=dict(G=1,memory=1)
            Path(str(stem)+".accounting.json").write_text(json.dumps(dict(
                counts=counts,spent=142000,through=1,last=2)))
            Path(str(stem)+".classification.json").write_text(json.dumps(dict(
                safety="clear",browserOutcome="lost",evidence=p.expected_classification(decoded))))
        (self.base/"spans.jsonl").write_text("")
        with closing(sqlite3.connect(self.old/"cost.sqlite")) as db, db:
            db.executescript("""
                CREATE TABLE billing_window(seq,through_id,opening,closing,router_micro,
                    xai_bound,key_tag,covered,checked,run);
                CREATE TABLE dispatch(run,slot,ordinal,route,state,reserve,actual);
                CREATE TABLE memory_receipt(run,slot,ordinal,nano);
            """)
            db.execute("INSERT INTO dispatch VALUES(?,?,0,'G','unknown',120000,NULL)",(RUN,"old"))
            db.execute("INSERT INTO dispatch VALUES(?,?,0,'memory','unknown',22000,NULL)",(RUN,"independent"))
            db.executemany("INSERT INTO billing_window VALUES(?,?,?,?,?,?,?,?,?,?)",[
                (1,1,0,120000,120000,0,"key",1,90000,RUN),
                (2,2,0,142000,142000,0,"key",2,190000,RUN)])
        (self.base/"cost.sqlite").symlink_to(self.old/"cost.sqlite")

    def test_revision_snapshot_and_report_are_separate_and_redacted(self):
        sha=p.digest(self.reg)
        result=p.snapshot(self.base,sha,1)
        self.assertEqual(result["campaign"],"matrix2")
        self.assertEqual(result["observedSlots"],len(self.slots))
        self.assertEqual(result["plannedSlots"],2016)
        self.assertEqual(result["billingTotal"]["toWindow"],2)
        self.assertIn("matrix2-progress.json",p.markdown(result))
        public=ordered.public_report(self.base,sha)
        self.assertEqual(public["planned"],2016)
        for secret in (RUN,self.new_run,*self.slots):
            self.assertNotIn(secret,json.dumps(result))
            self.assertNotIn(secret,json.dumps(public))

    def test_rejects_mixed_parent_slot_and_window(self):
        sha=p.digest(self.reg)
        with self.assertRaises(ValueError):
            p.snapshot(self.base,p.digest(self.old_reg),1)
        old_path=self.old/"matrix-manifest.json"
        original=old_path.read_text()
        old_path.write_text(json.dumps(dict(self.old_reg,baseSha="c"*64)))
        with self.assertRaises(ValueError):
            p.snapshot(self.base,sha,1)
        old_path.write_text(original)
        orphan=self.base/"results"/"foreign.json"
        orphan.write_text("{}")
        with self.assertRaises(ValueError):
            p.snapshot(self.base,sha,1)
        orphan.unlink()
        with closing(sqlite3.connect(self.base/"cost.sqlite")) as db, db:
            db.execute("UPDATE billing_window SET run=? WHERE seq=2", (self.new_run,))
        # The registered shared ledger remains bound to the historical pilot run.
        with self.assertRaises(ValueError):
            p.snapshot(self.base,sha,1)

    def test_billing_rejects_shifted_time_extra_window_and_policy_drift(self):
        sha=p.digest(self.reg)
        done=self.base/"block-0.done"
        os.utime(done,(180,180))
        with self.assertRaises(ValueError):
            p.snapshot(self.base,sha,1)
        os.utime(done,(200,200))
        with closing(sqlite3.connect(self.base/"cost.sqlite")) as db, db:
            db.execute("INSERT INTO billing_window VALUES(3,2,0,142000,142000,0,'key',2,195000,?)",(RUN,))
        with self.assertRaises(ValueError):
            p.snapshot(self.base,sha,1)
        with closing(sqlite3.connect(self.base/"cost.sqlite")) as db, db:
            db.execute("DELETE FROM billing_window WHERE seq=3")
        (self.base/"policy-0.json").write_text("{}")
        with self.assertRaises(ValueError):
            p.snapshot(self.base,sha,1)

    def test_two_block_boundaries_reject_intervening_window(self):
        from ledger_controller import config
        from coordinator import ROUTES
        baseline=dict(counts={k:int(k in ("G","memory")) for k in ROUTES},
            routeSpent={k:120000 if k=="G" else 22000 if k=="memory" else 0 for k in ROUTES},
            spent=142000,through=2,last=2,run=RUN)
        approval=json.loads((self.base/"approval-0.json").read_text())
        approval.update(block=1,baseline=baseline)
        (self.base/"approval-1.json").write_text(json.dumps(approval))
        block=self.plan["blocks"][1]
        slots=[s for st in block["stages"] for s in st["slots"]]
        cfg=config(self.pilot,baseline,block["upper"],TARIFFS,self.plan["blockCap"],self.limits)
        (self.base/"policy-1.json").write_text(json.dumps(cfg))
        for name,value,t in (
            ("block-1.start",dict(sha=self.plan["sha"],slots=slots,upper=block["upper"]),300),
            ("block-1.done",dict(sha=self.plan["sha"],status="reconciled"),400)):
            path=self.base/name
            path.write_text(json.dumps(value))
            os.utime(path,(t,t))
        # A previous action can have completed its background work after its
        # own accounting file. The prefix ceiling still covers it.
        for slot in slots:
            (self.base/"results"/(slot+".accounting.json")).write_text(json.dumps(
                dict(counts=dict(G=1,memory=1),spent=142000,through=2,last=2)))
        with closing(sqlite3.connect(self.base/"cost.sqlite")) as db, db:
            db.execute("INSERT INTO dispatch VALUES(?,?,0,'memory','unknown',22000,NULL)",(RUN,"other"))
            db.execute("INSERT INTO billing_window VALUES(3,3,0,164000,164000,0,'key',3,390000,?)",(RUN,))
        result=p.revision_billing(self.base,self.reg,self.plan,2)
        self.assertEqual([(x["fromWindow"],x["toWindow"]) for x in result],[(1,2),(2,3)])
        with closing(sqlite3.connect(self.base/"cost.sqlite")) as db, db:
            db.execute("INSERT INTO billing_window VALUES(4,2,0,142000,142000,0,'key',2,250000,?)",(RUN,))
        with self.assertRaises(ValueError):
            p.revision_billing(self.base,self.reg,self.plan,2)


if __name__ == "__main__":
    unittest.main()
