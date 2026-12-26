"""Hermetic registration and guard integration. No services or providers."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import latency_block as block
import latency_diag as diag
import latency_diag_client as client
import latency_native_memory as native
import latency_voice_ops as ops
import latency_voice_prepare as prep
import latency_dialogues as dialogues
import latency_runner as runner
from test_live_voice_ops import old


def put(path, text, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(text)
    path.chmod(mode)


class Lifecycle(unittest.TestCase):
    def test_prepare_seal_approval_and_guard(self):
        self.exercise_lifecycle("voice-memory1")

    def test_second_campaign_lifecycle(self):
        self.exercise_lifecycle("voice-memory2")

    def exercise_lifecycle(self,campaign):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp, ExitStack() as stack:
            home=Path(tmp).resolve()
            root=home/"repo"; root.mkdir()
            ll=home/".local/share/persea-tts-pilot/ll5"; ll.mkdir(parents=True)
            olddir=ll.parent
            baseline=ll/"baseline-parity"; baseline.mkdir()
            (ll/"baseline-observed").mkdir()
            for source in (root,baseline):
                put(source/"services/voice-api/src/providers/course-speech.ts",
                    "google/gemini-3.8-flash-lite-tts grok-voice-tts fish-audio/s3-pro:free 'Sulafat' 'carina'")
                put(source/"services/voice-api/src/providers/course-pilot.ts", "fishVoice: z.literal('fixture')")
                put(source/"services/voice-api/src/providers/openrouter.ts", "only: ['fish-audio']")
                put(source/"services/voice-api/src/providers/pilot-ledger.ts","fixture")
                put(source/"services/courses/engine/deeptutor/runtime.py","same = True")
            put(root/"packages/courses-contracts/manifest.a1.json","{}")
            put(home/".local/share/persea-deeptutor/venv/bin/python","fixture")
            (home/".local/share/persea-deeptutor/src").mkdir()
            cfg=old()
            cfg["fishVoice"]="fixture"; cfg["googleRoute"]="google-vertex/global"
            put(olddir/"pilot.json",json.dumps(cfg))
            put(olddir/"start-usage","fixture")
            ledgerpath=olddir/"cost.sqlite"
            with sqlite3.connect(ledgerpath) as db:
                db.execute("CREATE TABLE billing_window(seq INTEGER, through_id INTEGER)")
                db.execute("INSERT INTO billing_window VALUES(1,60)")
            snap=dict(counts={k:10 for k in ops.ROUTES},spent=1000,last=60,through=60)
            stack.enter_context(patch.dict(os.environ, {"HOME":str(home)},clear=False))
            for obj,attr,value in ((block,"ROOT",root),(block,"LL",ll),(block,"OLD",olddir),
                                   (diag,"ROOT",root),(diag,"LL",ll),(runner,"LL",ll)):
                stack.enter_context(patch.object(obj,attr,value))
            stack.enter_context(patch.object(block,"ledger",return_value=snap))
            stack.enter_context(patch.object(ops,"nominal_snapshot",
                return_value={r:10*22000 for r in ops.ROUTES}))
            stack.enter_context(patch.object(diag,"validate_billing_run"))
            stack.enter_context(patch.object(ops,"verify_voice_python",return_value={"fixture":True}))
            def provision(path,port):
                path.mkdir(mode=0o700)
            stack.enter_context(patch.object(diag,"provision_courses",side_effect=provision))
            stack.enter_context(patch.object(native,"prepare",side_effect=lambda: native.HOME.mkdir(mode=0o700)))
            stack.enter_context(patch.object(diag,"cluster"))
            def build(args,**kw):
                self.assertEqual(args[1],"build")
                out=Path(args[args.index("--outDir")+1]);out.mkdir()
                put(out/"index.html","fixture")
            stack.enter_context(patch.object(prep.subprocess,"run",side_effect=build))
            if campaign=="voice-memory2":
                import latency_voice2 as v2
                from voice_memory_runner import register
                previous=ll/"voice-memory1"
                previous.mkdir(mode=0o700)
                put(previous/"plan.json",json.dumps(register(str(uuid4()),{r:22000 for r in ops.ROUTES},snap)))
                stack.enter_context(patch.object(v2,"previous_evidence",return_value=v2.PREVIOUS))
            base=prep.prepare(campaign=campaign)
            self.assertEqual((base/"cost.sqlite").resolve(),ledgerpath)
            plan=json.loads((base/"plan.json").read_text())
            for arm in "AD":
                folder=ll/(campaign+"-"+arm)
                self.assertEqual((folder/"cost.sqlite").resolve(),ledgerpath)
                self.assertEqual(json.loads((folder/"plan.json").read_text()),plan)
            digest=prep.seal(campaign=campaign)
            router=home/"router";put(router,"fixture")
            a=ops.Ops(base,plan,router,root,{},digest,"A")
            a.verify_approval(plan)
            with self.assertRaises((ValueError,FileNotFoundError)):
                ops.Ops(base,plan,router,root,{},digest,"D").verify_approval(plan)
            block.private_json(base/"run.start",{})
            block.private_json(base/"A.accounting.json",dict(counts={}))
            a.finish_arm(plan["sha"],dict(arm="A"))
            d=ops.Ops(base,plan,router,root,{},digest,"D",ops.sha(base/"D.ready.json"))
            d.verify_approval(plan)
            for arm in "AD":
                folder=ll/(campaign+"-"+arm)
                check=ops.Ops(base,plan,router,root,{},digest,arm)
                check.arm_dir=folder
                check.assert_arm_directory()
                manifest=folder/"manifest-setup.json"
                original=manifest.read_text()
                manifest.write_text('{"changed":true}')
                with self.assertRaises(ValueError): check.assert_arm_directory()
                manifest.write_text(original)
                link=folder/"web-on";link.unlink();link.symlink_to(base/"web-off",target_is_directory=True)
                with self.assertRaises(ValueError): check.assert_arm_directory()
                link.unlink();link.symlink_to(base/"web-on",target_is_directory=True)
                row=next(r for r in plan["slots"] if r["arm"]==arm)
                pdir=folder/"native-pg"; data=pdir/"data";data.mkdir(mode=0o700)
                put(data/"postmaster.pid",f"12345\n{data}\n123\n20449\n")
                block.private_json(pdir/".provisioned",dict(data=str(data),port=20449,version=17,pid=12345))
                credentials=dict(memory="postgresql://companion_memory:fixture@127.0.0.1:20449/companion_memory",
                    **{"user-profile":"postgresql://companion_user_profile:fixture@127.0.0.1:20449/companion_user_profile"})
                block.private_json(pdir/"credentials.json",credentials)
                # Mirror the runtime seals without starting any service.
                runtime,_=ops.policy(cfg,snap,plan["armUpper"])
                block.private_json(folder/"pilot.json",runtime)
                block.private_json(folder/"seal.json",dict(config={"plan.json":ops.sha(folder/"plan.json")},
                    parentSeal=ops.sha(base/"seal.json"),pilotSha=ops.sha(folder/"pilot.json")))
                prefix="197" if arm=="A" else "199"
                companion=dict(tenant="demo",memory="http://127.0.0.1:"+("19742" if arm=="A" else "19942"),
                    agent="http://127.0.0.1:19944",operator="http://127.0.0.1:19945")
                block.private_json(folder/"memory"/("client-A.json" if arm=="A" else "client.json"),{"a":companion})
                token=folder/"credentials"/(row["subject"]+".token");put(token,"fixture")
                env=ops.browser_environment(folder,row,{"ROOT":str(root)},
                    f"postgresql://companion_courses:fixture@127.0.0.1:{prefix}49/companion_courses",
                    credentials,"fixture","a"*32,plan["voiceCaps"][arm],plan["voices"][arm]["slots"],campaign=campaign)
                with socket.socket(socket.AF_UNIX) as sock:
                    sock.bind(str(folder/"control.sock"))
                    dialogues.guard(env,purpose="voice")
                    with self.assertRaises(ValueError):
                        dialogues.guard(dict(env,COURSES_ENGINE="reference"),purpose="voice")
                    with self.assertRaises(ValueError):
                        dialogues.guard(dict(env,COURSES_CONFIRMED_PREDECESSOR_DISPATCH="0" if arm=="D" else "1"),purpose="voice")
            with self.assertRaises(ValueError): prep.seal()

    def test_voice_registration_does_not_send_setup_messages(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            ll=Path(tmp).resolve(); folder=ll/"voice-memory1-A";folder.mkdir(mode=0o700)
            (folder/"credentials").mkdir(mode=0o700)
            plan=ops.protocol.register(str(uuid4()),{r:1 for r in ops.ROUTES},{"last":0})
            row=plan["slots"][0]
            put(folder/"plan.json",json.dumps(plan))
            home=folder/"native-A";home.mkdir()
            with patch.object(client,"LL",ll),patch.object(client,"load_env",return_value={"COURSES_DSN":"fixture"}), \
                 patch("psycopg.connect",return_value=MagicMock()),patch.object(client.httpx,"Client",side_effect=AssertionError("HTTP forbidden")):
                self.assertEqual(client.run(folder,"http://127.0.0.1:19750","fixture",row["subject"],"A",row["slot"]),[])

    def test_early_browser_failure_retains_original_error(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            base=Path(tmp).resolve(); folder=base/"arm";folder.mkdir(mode=0o700)
            put(folder/"trace-salt","a"*32)
            (base/"voice-memory1").mkdir()
            obj=ops.Ops(base/"voice-memory1",{"baseline":{"last":0}},base,base,{},"x","A")
            row=dict(arm="A",subject=str(uuid4()))
            obj.arm_dir=folder;obj.current=row;obj.dsn="fixture";obj.credentials={"memory":"fixture","user-profile":"fixture"};obj.secret="fixture"
            with patch.object(ops,"run_browser",side_effect=TimeoutError("original")):
                with self.assertRaisesRegex(TimeoutError,"original"):obj.browser("A",row,[],{})
            failure=json.loads((base/"voice-memory1/A.browser-failure.json").read_text())
            self.assertEqual(failure["errorType"],"TimeoutError")
            self.assertEqual(failure["metrics"],dict(status="read",steps=[]))

    def test_diagnostic_failure_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve(); folder=base/"arm"; folder.mkdir(mode=0o700)
            put(folder/"trace-salt","a"*32)
            obj=ops.Ops(base/"voice-memory2",{"baseline":{"last":0}},base,base,{},"x","A")
            row=dict(arm="A",subject=str(uuid4()))
            obj.arm_dir=folder;obj.current=row;obj.dsn="fixture";obj.credentials={"memory":"fixture","user-profile":"fixture"};obj.secret="fixture"
            with patch.object(ops,"run_browser",side_effect=TimeoutError("original")):
                with self.assertRaisesRegex(TimeoutError,"original") as failure: obj.browser("A",row,[],{})
            self.assertIn("Browser failure diagnostics could not be saved",failure.exception.__notes__)

    def test_browser_stage_whitelist(self):
        self.assertEqual(ops.browser_failure(b"private text\nVOICE_STAGE lesson_prepare timeout\n").stage,"lesson_prepare")
        for raw in (b"unexpected",b"VOICE_STAGE secret timeout\n",
                    b"VOICE_STAGE guard error\nVOICE_STAGE voice timeout\n"):
            failure=ops.browser_failure(raw)
            self.assertEqual((failure.stage,failure.kind),("unknown","unknown"))


if __name__=="__main__":unittest.main()
