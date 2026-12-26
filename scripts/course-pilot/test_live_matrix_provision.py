"""Offline provisioning integration tests using disposable SQLite and trees."""
from contextlib import ExitStack, closing
import json
from pathlib import Path
import sqlite3
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import latency_block as lb
import matrix_provision as p
import matrix_cli as cli
import matrix_lifecycle as life
from coordinator import GlobalStop, ROUTES, digest
from ledger_controller import write_private_once


def put(path, text, private=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if private:
        path.chmod(0o600)


def fixture_db(path, run):
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
          CREATE TABLE dispatch(run TEXT,slot TEXT,ordinal INTEGER,route TEXT,state TEXT,
                               reserve INTEGER,actual INTEGER);
          CREATE TABLE memory_receipt(run TEXT,slot TEXT,ordinal INTEGER,nano INTEGER);
          CREATE TABLE billing_window(seq INTEGER PRIMARY KEY,through_id INTEGER,
                                      router_micro INTEGER,xai_bound INTEGER,covered INTEGER);
        """)
        for i,k in enumerate(ROUTES):
            db.execute("INSERT INTO dispatch VALUES(?,?,0,?,'unknown',?,NULL)",(run,str(i),k,p.TARIFFS[k]))
        db.execute("INSERT INTO billing_window VALUES(1,6,179000,15360,6)")
        db.commit()


def synthetic_parent(ll, pilot, limits):
    """Read-only historical anchor for a disposable revision-2 fixture."""
    from ordered_coordinator import register_legacy_ordered
    from latency_matrix import actions
    anchor=Path(ll)/"matrix1"
    anchor.mkdir(mode=0o700)
    plan=register_legacy_ordered(str(uuid4()),p.TARIFFS,p.BLOCK_CAP)
    rows=list(actions(plan["run"]))
    manifest=dict(schema=1,planSha=plan["sha"],slotsSha=digest(rows),
                  limits=limits,baseSha=digest(pilot),tariffs=p.TARIFFS)
    for name,value in (("plan.json",plan),("matrix-slots.json",rows),("matrix-manifest.json",manifest)):
        put(anchor/name,json.dumps(value),True)
    return digest(manifest)


class ProvisionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        top=Path(self.tmp.name).resolve()
        self.root,self.ll,self.old=(top/x for x in ("root","ll","old"))
        for folder in (self.root,self.ll,self.old):
            folder.mkdir(mode=0o700)
        self.run=str(uuid4())
        fixture_db(self.old/"cost.sqlite",self.run)
        put(self.old/"start-usage","opening",True)
        self.pilot=dict(run=self.run,total=10_000_000,googleRoute="google-vertex/global",
                        fishVoice="carina",profiles={})
        routes={}
        for k in ROUTES:
            policy=dict(perRequest=p.TARIFFS[k],maxBytes=1024,tariff="dec24-xai-15" if k=="X" else "test-"+k)
            routes[k]=policy
            if k in ("G","X","F"):
                self.pilot["profiles"][k]=dict(policy)
            else:
                self.pilot[k]=dict(policy)
        self.evidence=dict(tariffs=p.TARIFFS,freeApproved=True,googleRoute="google-vertex/global",
                           fishVoice="carina",routes=routes)
        self.limits={k:dict(requests=100000,microUsd=10000000000) for k in ROUTES}
        self.op_sha=digest("fixture operator")
        self.prov=p.Provisioner(self.root,self.ll,self.old,lb.ledger,lb.tree_hash,lambda:self.op_sha,lambda:None,lambda:dict(deepTutor=digest("source"),deepRuntime=digest("runtime")))
        self.s=self.prov.inspect()["sha"]
        self.parent_sha=synthetic_parent(self.ll,self.pilot,self.limits)
        self.reg=self.prov.prepare(pilot=self.pilot,evidence=self.evidence,limits=self.limits,
                                   expected_snapshot=self.s,parent_sha=self.parent_sha,
                                   run="00000000-0000-4000-8000-000000000001")
        self.base=self.prov.base
        parity=self.ll/"baseline-parity"
        for root in (self.root,parity):
            for name in p.FOLDERS:
                path=root/name
                if name in ("package-lock.json",life.WORKLET_SOURCE):
                    put(path,"{}")
                else:
                    path.mkdir(parents=True,exist_ok=True)
                    put(path/"fixture.py","pass\n")
            for name in p.EXTRA:
                put(root/name,"fixture\n")
            for name in life.OPERATOR_FILES:
                put(root/"scripts/course-pilot"/name,"fixture\n")
            put(root/"scripts/course-pilot/matrix_provision.py","fixture\n")
            put(root/"services/voice-api/src/providers/course-speech.ts",
                "google/gemini-3.8-flash-lite-tts grok-voice-tts fish-audio/s3-pro:free 'Sulafat' 'carina'")
            put(root/"services/voice-api/src/providers/course-pilot.ts","fishVoice: z.literal('carina')")
            put(root/"services/voice-api/src/providers/openrouter.ts","only: ['fish-audio']")
            put(root/"packages/courses-contracts/manifest.a1.json",json.dumps(dict(course="english-foundations",edition="1")))
        put(parity/"apps/courses-web/dist/index.html","parity")
        put(parity/"apps/courses-web/dist/assets/a.js","parity")
        put(parity/"apps/courses-web/dist/assets/capture-worklet-fixture.js","parity worklet")
        self.prov.prepare_runtime(self.reg,build=self.fake_runtime)
        self.router=top/"router-fixture"
        put(self.router,"not-a-credential",True)
        self.asr=self.ll/"lexical-study/model-attestation.json"
        put(self.asr,"{}",True)

    @staticmethod
    def fake_runtime(root,base):
        for name in ("memory","review","credentials","results","web-on","web-off"):
            (base/name).mkdir(mode=0o700,exist_ok=True)
        canonical=json.loads((root/"packages/courses-contracts/manifest.a1.json").read_text())
        put(base/"manifest-ui.json",json.dumps(canonical),True)
        put(base/"manifest-setup.json",json.dumps(dict(canonical,edition="2")),True)
        for name in ("hindsight-status-A","hindsight-status-D","trace-salt","memory/proxy","memory/password","native-pg/credentials.json",
                     "native-A/local.env","native-D/local.env"):
            put(base/name,"synthetic",True)
        for home in ("native-pg","native-A","native-D"):
            (base/home/"data").mkdir(parents=True,exist_ok=True)
            (base/home).chmod(0o700)
        for web in ("web-on","web-off"):
            put(base/web/"index.html","web")
            put(base/web/"assets/capture-worklet-fixture.js","web worklet")

    def seal(self,index=0,**changes):
        args=dict(index=index,registration_sha=self.reg,snapshot_sha=self.prov.inspect()["sha"],
                  router=self.router,router_sha=life.sha(self.router),asr_attestation=self.asr)
        args.update(changes)
        return self.prov.seal(**args)

    def test_real_approval_verifier_and_drift(self):
        approval=self.seal()
        self.assertFalse(list(self.base.glob("*.start")))
        with ExitStack() as stack:
            for obj,name,value in ((life,"ROOT",self.root),(life,"LL",self.ll),(life,"OLD",self.old),
                                   (life,"BASE",self.base),(life,"operator_hash",lambda:self.op_sha),
                                   (cli,"BASE",self.base),(cli,"OLD",self.old)):
                stack.enter_context(patch.object(obj,name,value))
            stack.enter_context(patch("subprocess.run",side_effect=AssertionError("no services")))
            stack.enter_context(patch.object(p,"deep_fingerprint",return_value=self.prov.deep_verify()))
            plan,ctrl,life_obj=cli.load_approved(approval,0)
            ctrl.verify_session(plan["sha"])
            self.assertTrue(life_obj.verified)
            put(self.root/"apps/courses-web/src/fixture.py","changed")
            with self.assertRaises(GlobalStop): ctrl.verify_session(plan["sha"])

    def test_worklet_is_sealed_in_both_sources_and_builds(self):
        parity=self.ll/"baseline-parity"
        life.verify_worklet_assets(self.base,parity)
        for root in (self.root,parity):
            before=lb.tree_hash(root,p.FOLDERS)
            source=root/life.WORKLET_SOURCE
            original=source.read_text()
            source.write_text(original+"changed")
            self.assertNotEqual(before,lb.tree_hash(root,p.FOLDERS))
            source.write_text(original)
        for root,assets in ((self.base,"web-on/assets"),(self.base,"web-off/assets"),
                            (parity,"apps/courses-web/dist/assets")):
            before=lb.tree_hash(root,(assets,))
            worklet=next((root/assets).glob("capture-worklet-*.js"))
            original=worklet.read_text()
            worklet.write_text(original+"changed")
            self.assertNotEqual(before,lb.tree_hash(root,(assets,)))
            worklet.unlink()
            with self.assertRaises(GlobalStop): life.verify_worklet_assets(self.base,parity)
            worklet.write_text(original)

    def test_sha_permissions_and_no_reseal(self):
        for changes in (dict(registration_sha="0"*64),dict(snapshot_sha="bad"),dict(router_sha="0"*64)):
            with self.assertRaises(GlobalStop): self.seal(**changes)
        self.router.chmod(0o644)
        with self.assertRaises(GlobalStop): self.seal()
        self.router.chmod(0o600)
        self.seal()
        with self.assertRaises(GlobalStop): self.seal()
        with self.assertRaises(FileExistsError):
            self.prov.prepare(pilot=self.pilot,evidence=self.evidence,limits=self.limits,expected_snapshot=self.s,parent_sha=self.parent_sha)

    def test_registration_and_runtime_tampering(self):
        path=self.base/"pilot-base.json"
        original=path.read_text()
        path.write_text(original.replace("carina","other"))
        with self.assertRaises(GlobalStop): self.seal()
        path.write_text(original)
        path=self.base/"manifest-setup.json"
        original=path.read_text()
        path.write_text(json.dumps(dict(course="other",edition="2")))
        with self.assertRaises(GlobalStop): self.seal()
        path.write_text(original)
        put(self.base/"trace-salt","changed",True)
        with self.assertRaises(GlobalStop): self.seal()

    def test_ledger_change_refused(self):
        with closing(sqlite3.connect(self.old/"cost.sqlite")) as db:
            db.execute("UPDATE billing_window SET router_micro=180000"); db.commit()
        with self.assertRaises(GlobalStop): self.seal()

    def test_block_boundary_and_source_freeze(self):
        self.seal()
        _,plan,_=self.prov.registration(self.reg)
        with self.assertRaises((GlobalStop,FileNotFoundError)): self.seal(1)
        b=plan["blocks"][0]
        slots=[s for stage in b["stages"] for s in stage["slots"]]
        write_private_once(self.base/"block-0.start",dict(sha=plan["sha"],slots=slots,upper=b["upper"]))
        with self.assertRaises(GlobalStop): self.seal(0)
        with self.assertRaises((GlobalStop,FileNotFoundError)): self.seal(1)
        write_private_once(self.base/"block-0.done",dict(sha=plan["sha"],status="reconciled"))
        put(self.root/"apps/courses-web/src/fixture.py","changed")
        with self.assertRaises(GlobalStop): self.seal(1)
        put(self.root/"apps/courses-web/src/fixture.py","pass\n")
        self.assertEqual(len(self.seal(1)),64)
        self.assertFalse((self.base/"block-1.start").exists())

    def test_deep_runtime_drift_refused(self):
        self.seal()
        _,plan,_=self.prov.registration(self.reg)
        b=plan["blocks"][0]
        slots=[s for stage in b["stages"] for s in stage["slots"]]
        write_private_once(self.base/"block-0.start",dict(sha=plan["sha"],slots=slots,upper=b["upper"]))
        write_private_once(self.base/"block-0.done",dict(sha=plan["sha"],status="reconciled"))
        self.prov.deep_verify=lambda:dict(deepTutor=digest("source"),deepRuntime=digest("changed"))
        with self.assertRaises(GlobalStop): self.seal(1)

    def test_slot_and_exclusion_refused(self):
        _,plan,_=self.prov.registration(self.reg)
        slot=plan["blocks"][0]["stages"][0]["slots"][0]
        put(self.base/"results"/(slot+".start"),"started",True)
        with self.assertRaises(GlobalStop): self.seal()

    def test_failed_runtime_quarantined(self):
        other=p.Provisioner(self.root,self.ll/"other",self.old,lb.ledger,lb.tree_hash,lambda:self.op_sha,lambda:None,lambda:dict(deepTutor=digest("source"),deepRuntime=digest("runtime")))
        other.ll.mkdir(mode=0o700)
        shutil.copytree(self.ll/"matrix1",other.ll/"matrix1")
        reg=other.prepare(pilot=self.pilot,evidence=self.evidence,limits=self.limits,expected_snapshot=self.s,parent_sha=self.parent_sha)
        def fail(root,base): raise RuntimeError("fixture")
        with self.assertRaises(RuntimeError): other.prepare_runtime(reg,build=fail)
        self.assertTrue((other.base/"runtime-preparing.json").exists())
        self.assertFalse((other.base/"runtime-ready.json").exists())
        with self.assertRaises(GlobalStop): other.prepare_runtime(reg,build=self.fake_runtime)

    def test_policy_fail_closed(self):
        for mutate in ("free","x","voice","boolean"):
            pilot=json.loads(json.dumps(self.pilot)); evidence=json.loads(json.dumps(self.evidence))
            limits=json.loads(json.dumps(self.limits))
            if mutate=="free": evidence["freeApproved"]=False
            if mutate=="x": pilot["profiles"]["X"]["maxBytes"]=65536
            if mutate=="voice": pilot["googleRoute"]="google-ai-studio"
            if mutate=="boolean": limits["G"]["requests"]=True
            with self.subTest(mutate=mutate), self.assertRaises(GlobalStop):
                p.validate_policy(pilot,evidence,limits)
        with self.assertRaises(GlobalStop):
            p.config(self.pilot,self.prov.inspect()["snapshot"],dict.fromkeys(ROUTES,1),
                     p.TARIFFS,1,self.limits)

    def test_deep_fingerprint_uses_pinned_installation(self):
        import latency_voice_ops as voice
        import latency_quality_ops as quality
        root=self.ll/"deep-fixture"
        put(root/"src/main.py","pass\n")
        put(root/"setup.py","pass\n")
        put(root/"venv/bin/python","fixture")
        with patch.object(voice,"deep_root",return_value=root), \
             patch.object(quality,"runtime_hash",return_value=digest("runtime")):
            value=p.deep_fingerprint()
        self.assertEqual(value,dict(deepTutor=lb.tree_hash(root,("src","setup.py")),
                                    deepRuntime=digest("runtime")))

    def test_stock_runtime_orchestration_without_services(self):
        import latency_diag as diag
        import latency_native_memory as native
        base=self.ll/"build-fixture"
        base.mkdir(mode=0o700)
        events=[]
        def native_prepare():
            events.append("native")
            put(native.HOME/"credentials.json","{}",True)
            (native.HOME/"data").mkdir()
            native.HOME.chmod(0o700)
        def cluster(home,port,start):
            events.append(("cluster",port,start))
        def courses(home,port):
            events.append(("courses",port))
            put(home/"local.env","fixture",True)
            (home/"data").mkdir()
            home.chmod(0o700)
        def run(argv,**kwargs):
            self.assertNotIn("--start",argv)
            self.assertNotIn("--allow-paid",argv)
            self.assertNotIn("COURSES_ROUTER_ENV",kwargs["env"])
            if "--outDir" in argv:
                out=Path(argv[argv.index("--outDir")+1])
                out.mkdir(mode=0o700)
                put(out/"index.html","web")
                put(out/"assets/a.js","web")
                events.append(("web",kwargs["env"]["VITE_COURSES_LIVE_PREPARE"]))
            else:
                events.append("memory-prepare")
            return MagicMock(returncode=0)
        with patch("socket.socket",return_value=MagicMock()), \
             patch.object(native,"prepare",side_effect=native_prepare), \
             patch.object(diag,"cluster",side_effect=cluster), \
             patch.object(diag,"provision_courses",side_effect=courses), \
             patch("subprocess.run",side_effect=run):
            p.build_runtime(self.root,base)
        self.assertEqual(events,["native",("cluster",20449,False),("courses",19749),
                                 ("courses",19949),"memory-prepare",("web","1"),("web","0")])
        self.assertEqual(set(p.runtime_hashes(self.root,base)),set(p.RUNTIME_FILES))


if __name__=="__main__":
    unittest.main()
