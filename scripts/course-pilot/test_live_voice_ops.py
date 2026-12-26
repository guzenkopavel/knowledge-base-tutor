"""Offline tests. No services, credentials, or provider calls."""
import json
from pathlib import Path
import unittest
from uuid import uuid4
import latency_voice_ops as ops
import latency_voice_windows as windows
import voice_memory_runner as protocol

T=dict(G=120000,X=15360,F=0,tutor=22000,grader=22000,memory=22000)
N={k:10 for k in T}
def old():
    return dict(total=10_000_000,run=str(uuid4()),requests=60,
                profiles={r:dict(perRequest=T[r],requests=10,microUsd=10*T[r],tariff=("dec24-xai-15" if r=="X" else "test"),maxBytes=1000)
                          for r in "GXF"},
                **{r:dict(perRequest=T[r],requests=10,microUsd=10*T[r],tariff="test",maxBytes=1000)
                   for r in ("tutor","grader","memory")})

def policy(cfg,snapshot,upper):
    return ops.policy(cfg,snapshot,upper,{r:snapshot["counts"].get(r,0)*T[r] for r in ops.ROUTES})

class DB:
    def __init__(self,row):self.row=row
    def execute(self,*args):return self
    def fetchone(self):return self.row

class OpsTests(unittest.TestCase):
    def test_policy_cumulative_and_cap(self):
        snap=dict(counts=N,spent=1000,last=60,through=60)
        upper=dict(G=6,X=6,F=6,tutor=76,grader=4,memory=256)
        cfg,tariffs=policy(old(),snap,upper)
        self.assertEqual(cfg["total"],10_000_000)
        self.assertEqual(cfg["profiles"]["G"]["requests"],16)
        self.assertEqual(cfg["memory"]["requests"],266)
        self.assertEqual(tariffs,T)
        with self.assertRaises(ValueError):
            cfg,t=policy(old(),dict(snap,spent=9_999_999),upper)
            ops.admit_arm(dict(snap,spent=9_999_999),cfg,t,{k:v//2 for k,v in upper.items()}, {})
        with self.assertRaises(ValueError):policy(old(),dict(snap,counts={}),upper)
        bad=old();bad["tutor"]["perRequest"]=1
        with self.assertRaises(ValueError):policy(bad,snap,upper)
    def test_nominal_history_not_count_times_new_tariff(self):
        import sqlite3, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"cost.sqlite"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE dispatch(route TEXT,state TEXT,actual INTEGER,reserve INTEGER)")
                db.executemany("INSERT INTO dispatch VALUES(?,?,?,?)",
                    [("grader","unknown",None,45000),("grader","settled",512,45000),
                     ("grader","unsent",None,999999)])
            counts={"grader":2}
            snap=dict(counts=counts,spent=123,last=3,through=3)
            nominal=ops.nominal_snapshot(path,snap)
            self.assertEqual(nominal["grader"],45512)
            cfg,_=ops.policy(old(),dict(snap,counts={r:counts.get(r,0) for r in ops.ROUTES}),
                {r:int(r=="grader") for r in ops.ROUTES},nominal)
            self.assertEqual(cfg["grader"]["microUsd"],67512)
            with self.assertRaises(ValueError): ops.nominal_snapshot(path,dict(snap,counts={"grader":3}))

    def test_dispatch_binding_and_pending(self):
        upper=dict(G=6,X=6,F=6,tutor=76,grader=4,memory=256)
        rows=[(1,"billing","slot",0,"G","unknown",123)]
        self.assertEqual(ops.delta(rows,"billing",upper,{"slot":"G"}),{"G":1})
        for bad in (rows+rows,[(1,"other","slot",0,"G","unknown",123)],
                    [(1,"billing","slot",0,"G","reserved",123)],
                    [(1,"billing","foreign",0,"G","unknown",123)],
                    [(1,"billing","slot",0,"X","unknown",123)],
                    [(1,"billing","foreign-arm-slot",0,"G","unknown",123)],
                    [(1,"billing","slot",3,"G","unknown",123)],
                    [(1,"billing","slot",0,"unexpected","unknown",123)]):
            with self.assertRaises(ValueError):ops.delta(bad,"billing",upper,{"slot":"G"})
    def test_voice_slot_groups_are_disjoint(self):
        slots=[str(uuid4()) for _ in range(24)]
        routes=ops.voice_routes(slots)
        self.assertEqual([routes[s] for s in slots],list("G"*6+"X"*6+"F"*6+"L"*6))
        with self.assertRaises(ValueError):ops.voice_routes(slots[:-1]+[slots[0]])
    def test_voice_route_requires_vertex(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            folder=root/"services/voice-api/src/providers";folder.mkdir(parents=True)
            (folder/"course-speech.ts").write_text("google/gemini-3.8-flash-lite-tts grok-voice-tts fish-audio/s3-pro:free 'Sulafat' 'carina'")
            (folder/"course-pilot.ts").write_text("fishVoice: z.literal('abc123')")
            (folder/"openrouter.ts").write_text("only: ['fish-audio']")
            ops.verify_speech(root,dict(fishVoice="abc123",googleRoute="google-vertex/global"))
            with self.assertRaises(ValueError):
                ops.verify_speech(root,dict(fishVoice="abc123",googleRoute="google-ai-studio"))
    def test_browser_env_allowlist(self):
        row=dict(arm="D",subject=str(uuid4()))
        env=ops.browser_environment(Path("/private/test"),row,dict(ROOT="/root",PATH="/bin",UNTRUSTED="no"),
          "fake",{"memory":"fake","user-profile":"fake"},"fake","fake",{},[])
        self.assertEqual(env["COURSES_ENGINE"],"deeptutor")
        self.assertEqual(env["COURSES_CONTEXT_TIMEOUT"],"15")
        self.assertEqual(env["COURSES_ROUTES"],"deeptutor")
        self.assertNotIn("UNTRUSTED",env)
        self.assertEqual(env["LIVE_VERSION"],"candidate")
    def test_real_window_contract_without_database(self):
        calls=[]
        def wait(m,p,**kw):
            calls.append(kw)
            return {"confirmedWindows":1,"profileClaims":1}
        data=dict(subject="learner",enrollment="enrollment",teacher="tutor",kind="correction",
            sources=[dict(message="m1",value="альт"),dict(message="m2",value="гитар")])
        # Different receipts must be bound to their specific source.
        class Sources:
            def execute(self,q,params):
                return DB((dict(id=params[-1],rev=1),"tutor",None,"committed"))
        from unittest.mock import patch
        resolve=lambda *a: ["window-one"]
        values=lambda *a: {("альт","active"),("гитара","active")}
        with patch.dict("os.environ",{"COURSE_PILOT_TRACE_SALT":"a"*32},clear=True):
            proof=windows.confirm(data,Sources(),object(),object(),wait,resolve,values)
            self.assertEqual(proof["confirmedSources"],2)
            self.assertEqual(len(proof["windowIds"]),1)
            self.assertEqual(len(proof["proof"]),64)
            self.assertEqual([x["value"] for x in calls],["альт","гитар"])
            with self.assertRaises(ValueError):
                windows.confirm(data,DB((dict(id="x",rev=1),"mentor",None,"committed")),None,None,wait,resolve,values)
            with self.assertRaises(ValueError):
                windows.confirm(data,DB((dict(id="x",rev=1),"tutor",None,"revoked")),None,None,wait,resolve,values)
            with self.assertRaises(ValueError):
                windows.confirm(data,DB((dict(id="x",rev=2),"tutor",None,"committed")),None,None,wait,resolve,values)
            with self.assertRaises(ValueError):
                windows.confirm(data,Sources(),None,None,lambda *a,**k:{},resolve,values)
            withdrawal=dict(data,kind="withdrawal",sources=[dict(message="m3",value="гитар")],
                previousSources=["m1","m2"],previousWindows=proof["windowIds"])
            with self.assertRaises(ValueError):
                windows.confirm(withdrawal,Sources(),None,None,wait,resolve,lambda *a:{("гитара","active")})
            with self.assertRaises(ValueError):
                windows.confirm(withdrawal,Sources(),None,None,wait,lambda *a:["window-two"],values)
            ok=windows.confirm(withdrawal,Sources(),None,None,wait,lambda *a:["window-two"],
                               lambda *a:{("гитара","active")})
            self.assertEqual(ok["confirmedSources"],1)
            with self.assertRaises(ValueError):
                windows.confirm(dict(withdrawal,sources=[dict(message="m2",value="гитар")]),
                                Sources(),None,None,wait,lambda *a:["window-two"],lambda *a:{("гитара","active")})
    def test_resource_ownership(self):
        from types import SimpleNamespace
        owner=str(uuid4());calls=[]
        def fake(argv,**kw):
            calls.append(argv)
            if argv[1]=="info":return SimpleNamespace(returncode=0,stdout="daemon",stderr="")
            if "inspect" in argv:
                return SimpleNamespace(returncode=0,stdout=("false" if "{{.State.Running}}" in argv else owner),stderr="")
            return SimpleNamespace(returncode=0,stdout="",stderr="")
        ops.check_resource_ownership(owner,"A",fake)
        ops.cleanup_owned(owner,"A",fake)
        self.assertEqual(len([x for x in calls if x[1]=="stop"]),2)
        calls.clear()
        def foreign(argv,**kw):
            calls.append(argv)
            return SimpleNamespace(returncode=0,stdout="foreign",stderr="")
        with self.assertRaises(ValueError):ops.check_resource_ownership(owner,"A",foreign)
        with self.assertRaises(ValueError):ops.cleanup_owned(owner,"A",foreign)
        self.assertFalse(any(x[1]=="stop" for x in calls))
        with self.assertRaises(ValueError):
            ops.absent(SimpleNamespace(returncode=1,stderr="daemon unavailable"))
        self.assertTrue(ops.absent(SimpleNamespace(returncode=1,stderr="No such container")))
    def test_split_budget(self):
        snap=dict(counts=N,spent=2_312_984,last=60,through=60)
        upper=dict(G=6,X=6,F=6,tutor=76,grader=4,memory=256)
        cfg,t=policy(old(),snap,upper)
        half={k:v//2 for k,v in upper.items()}
        self.assertEqual(ops.admit_arm(snap,cfg,t,half,{}),4_102_080)
        # A consumes its entire upper bound. The next arm still needs a fresh settled snapshot.
        after=dict(counts={k:N[k]+half[k] for k in N},spent=5_000_000,last=100,through=100)
        self.assertEqual(ops.admit_arm(after,cfg,t,half,half),4_102_080)
        with self.assertRaises(ValueError):
            ops.admit_arm(dict(after,spent=5_897_921),cfg,t,half,half)
        bad=old();bad["profiles"]["F"]["perRequest"]=1
        with self.assertRaises(ValueError):policy(bad,snap,upper)
        bad=old();bad["profiles"]["X"]["maxBytes"]=1025
        with self.assertRaises(ValueError):policy(bad,snap,upper)
    def test_progress(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);path=base/"progress-A.jsonl"
            path.write_text(json.dumps(dict(kind="window",name="correction",proof="a"*64))+"\n")
            path.chmod(0o600)
            self.assertEqual(len(ops.read_progress(base,"A")),1)
            with path.open("a") as f:f.write(json.dumps(dict(kind="stage",name="mentor",proof=None))+"\n")
            with self.assertRaises(ValueError):ops.read_progress(base,"A")
    def test_partial_startup_cleanup(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        import latency_diag as diag
        import latency_block as block
        snap=dict(counts=N,spent=1000,last=60,through=60)
        upper=dict(G=6,X=6,F=6,tutor=76,grader=4,memory=256)
        cfg,t=policy(old(),snap,upper)
        plan=protocol.register(str(uuid4()),t,snap)
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/"voice-memory1"
            base.mkdir(mode=0o700)
            arm_dir=base.parent/"voice-memory1-A"
            arm_dir.mkdir(mode=0o700)
            for name in ("native-pg","memory","credentials","review"):(arm_dir/name).mkdir(mode=0o700)
            (arm_dir/"native-pg/credentials.json").write_text(json.dumps({"memory":"fake","user-profile":"fake"}))
            (arm_dir/"memory/client.json").write_text(json.dumps({"a":{}}))
            (arm_dir/"memory/password").write_text("fake")
            (arm_dir/"trace-salt").write_text("fake")
            (arm_dir/"plan.json").write_text("fixture")
            (base/"plan.json").write_text("fixture")
            (base/"seal.json").write_text("fixture")
            obj=ops.Ops(base,plan,base/"fake",base,{"PATH":"/bin"},"fake","A")
            obj.assert_arm_directory=lambda: None
            obj.cfg=cfg;obj.snapshot=lambda:snap
            events=[]
            def launch(*args):
                events.append("launch")
                if events.count("launch")==2:raise RuntimeError("fake startup")
                proc=object();obj.processes.append(proc);return proc
            obj._launch=launch
            with patch.object(ops,"nominal_snapshot",return_value={r:10*T[r] for r in ops.ROUTES}), \
                 patch.object(ops,"check_resource_ownership"),patch.object(ops,"cleanup_owned") as clean, \
                 patch.object(diag,"cluster",side_effect=lambda h,p,s:events.append(("cluster",s))), \
                 patch.object(block,"wait_http"),patch.object(block,"stop",side_effect=lambda p:events.append("stop")):
                with self.assertRaises(RuntimeError):obj.start("A",cfg)
                with self.assertRaises(ValueError):obj.drain_all()
                obj.stop()
                self.assertFalse(obj.processes);self.assertFalse(obj.clusters)
                self.assertEqual(events.count("stop"),1)
                self.assertEqual(events.count(("cluster",False)),2)
                clean.assert_called_once_with(plan["run"],"A",campaign="voice-memory1")
    def test_continuation_requires_exact_reviewed_evidence(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            for name in ("seal.json","A.result.json","A.accounting.json","run.start"):
                (p/name).write_text("fixture")
            (p/"A.accounting.json").write_text(json.dumps({"counts":N}))
            snapshot=dict(counts=N,spent=1000,last=60,through=60)
            ready=dict(planSha="plan",sealSha=ops.sha(p/"seal.json"),
                resultSha=ops.sha(p/"A.result.json"),accountingSha=ops.sha(p/"A.accounting.json"),snapshot=snapshot)
            (p/"D.ready.json").write_text(json.dumps(ready))
            approval=ops.sha(p/"D.ready.json")
            self.assertEqual(ops.continuation_state(p,approval,"plan",snapshot),(snapshot,N))
            for a,plan,snap in ((None,"plan",snapshot),("bad","plan",snapshot),
                               (approval,"other",snapshot),(approval,"plan",dict(snapshot,last=61))):
                with self.assertRaises(ValueError):ops.continuation_state(p,a,plan,snap)
            (p/"A.result.json").write_text("changed")
            with self.assertRaises(ValueError):ops.continuation_state(p,approval,"plan",snapshot)
            (p/"A.result.json").write_text("fixture")
            (p/"D.approved.start").touch()
            with self.assertRaises(ValueError):ops.continuation_state(p,approval,"plan",snapshot)
    def test_registration(self):
        plan=protocol.register(str(uuid4()),T,dict(counts=N,spent=1000,last=60,through=60))
        self.assertEqual(plan["upper"]["tutor"],76)
        protocol.verify(plan)
        plan["upper"]["tutor"]=1000
        with self.assertRaises(ValueError):protocol.verify(plan)

if __name__=="__main__": unittest.main()

class MetricsTests(unittest.TestCase):
    def test_metrics_are_ordered_bounded_and_fail_closed(self):
        import latency_voice_ops as ops
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import json
        with TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            path=base/"metrics-A.jsonl"
            def write(rows):
                path.write_text("".join(json.dumps(r)+"\n" for r in rows))
                path.chmod(0o600)
            rows=[]
            for name,scope in ops.METRIC_STEPS:
                rows.append(dict(event="start",name=name,scope=scope))
                metric={k:None for k in ops.METRIC_FIELDS}
                if scope not in ("window","assessment"): metric.update(journal=True,provenance=True,lesson="cafe")
                if scope=="assessment": metric.update(graded=True,lesson="cafe",activeExercise=False)
                if name in ("correction","guitar","withdrawal","fact_check"): metric.update(semantic="confirmed")
                expected={"promise":0,"partial":1,"repeat":1,"other":2,"personal":2,
                          "withdrawal":2,"fact_check":2,"padding_after":2}.get(name)
                metric.update(expectedCommitments=expected,observedCommitments=expected)
                if name in ops.AUDIO_STAGES:
                    metric.update(firstPcmMs=30,soundObservedMs=50,cursorSamples=24000,
                                  queuedSamples=100 if name=="partial" else 0,sampleRate=24000,
                                  frames=2,ended=name!="partial",stoppedPartial=name=="partial",
                                  asr=True if name=="partial" else None)
                rows.append(dict(event="finish",name=name,scope=scope,status="complete",elapsedMs=100,**metric))
            write(rows)
            self.assertEqual(len(ops.read_metrics(base,"A",complete=True)),len(ops.METRIC_STEPS))
            write(rows[:-1])
            self.assertEqual(len(ops.read_metrics(base,"A")),len(ops.METRIC_STEPS)-1)
            with self.assertRaises(ValueError): ops.read_metrics(base,"A",complete=True)
            for field,value in (("privateText","secret"),("cursorSamples",True),("journal",False)):
                bad=[dict(r) for r in rows];bad[1][field]=value;write(bad)
                self.assertEqual(ops.partial_metrics(base,"A")["status"],"invalid")
            i=next(i for i,r in enumerate(rows) if r.get("name")=="partial" and r["event"]=="finish")
            for field,value in (("asr",False),("queuedSamples",0),("stoppedPartial",False)):
                bad=[dict(r) for r in rows];bad[i][field]=value;write(bad)
                with self.assertRaises(ValueError): ops.read_metrics(base,"A",complete=True)
            write(rows);path.chmod(0o644)
            with self.assertRaises(ValueError): ops.read_metrics(base,"A")
