"""Real matrix guard, temporary synthetic registration only."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from coordinator import digest, GlobalStop
from ordered_coordinator import register_ordered
from latency_matrix import actions
from latency_matrix_guard import read_scope, stage_scope, slot_scope

T=dict(G=120000,F=0,X=15360,tutor=22000,grader=22000,memory=22000)

class GuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan=register_ordered(str(uuid4()),T,6_500_000,
            parent=dict(run=str(uuid4()),planSha="1"*64,slotsSha="2"*64,registrationSha="3"*64))
        cls.rows=list(actions(cls.plan["run"]))
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name).resolve()
        self.base=self.home/".local/share/persea-tts-pilot/ll5/matrix2"
        self.base.mkdir(mode=0o700,parents=True)
        self.base.chmod(0o700)
        self.env=patch.dict(os.environ,{"HOME":str(self.home)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.write("plan.json",self.plan)
        self.write("matrix-slots.json",self.rows)
        self.write("matrix-manifest.json",dict(schema=2,parent=self.plan["parent"],limits={},baseSha="0"*64,
            planSha=self.plan["sha"],slotsSha=digest(self.rows)))
        self.write("approval-0.json",dict(planSha=self.plan["sha"],block=0))
        self.approval=digest(dict(planSha=self.plan["sha"],block=0))
        self.parent_check=patch("matrix_provision.verify_parent",return_value=[])
        self.parent_check.start()
        self.addCleanup(self.parent_check.stop)
        b=self.plan["blocks"][0]
        self.slots=[s for st in b["stages"] for s in st["slots"]]
        self.write("block-0.start",dict(sha=self.plan["sha"],slots=self.slots))
    def write(self,name,obj):
        f=self.base/name
        f.write_text(json.dumps(obj))
        f.chmod(0o600)
    def test_exact_stage(self):
        self.assertEqual(len(read_scope(self.base)[1]),2016)
        for i,stage in enumerate(self.plan["blocks"][0]["stages"]):
            got=stage_scope(self.base,0,i,stage["arm"],approval=self.approval)
            self.assertEqual([r["slot"] for r in got],stage["slots"])
            with self.assertRaises(ValueError):
                stage_scope(self.base,0,i,"D" if stage["arm"]=="A" else "A",approval=self.approval)
        with self.assertRaises(ValueError): stage_scope(self.base,-1,0,"A",approval=self.approval)
    def test_partial_claim_rejected(self):
        self.write("block-0.start",dict(sha=self.plan["sha"],slots=self.slots[:-1]))
        with self.assertRaises(ValueError): stage_scope(self.base,0,0,self.plan["blocks"][0]["stages"][0]["arm"],approval=self.approval)
    def test_slot_requires_active_exact_claim(self):
        by={r["slot"]:r for r in self.rows}
        row=by[self.slots[0]]
        arm=row["metadata"]["version"]
        home=self.base/("native-A" if arm=="A" else "native-D")
        home.mkdir()
        f=home/"local.env"; f.write_text("COURSES_DSN=test"); f.chmod(0o600)
        origin="http://127.0.0.1:"+("19750" if arm=="A" else "19950")
        with patch("latency_block.load_env",return_value={"COURSES_DSN":"test"}):
            self.assertEqual(slot_scope(self.base,row["slot"],row["subject"],arm,origin,"test",claim=(0,0,self.approval)),row)
            self.write("block-0.done",dict(sha=self.plan["sha"],status="reconciled"))
            with self.assertRaises(ValueError):
                slot_scope(self.base,row["slot"],row["subject"],arm,origin,"test",claim=(0,0,self.approval))
    def test_symlink_and_tampering_rejected(self):
        path=self.base/"matrix-manifest.json"
        path.unlink()
        path.symlink_to(self.base/"plan.json")
        with self.assertRaises(GlobalStop): read_scope(self.base)
        path.unlink()
        self.write("matrix-manifest.json",dict(planSha=self.plan["sha"],slotsSha="bad"))
        with self.assertRaises(ValueError): read_scope(self.base)

class DrainTests(unittest.TestCase):
    def test_cleanup_accepts_quiescent_below_threshold_without_claiming_window(self):
        from unittest.mock import MagicMock
        from matrix_lifecycle import Lifecycle
        life=Lifecycle({},"",0,"/",{})
        life.active=("D",0,0,{},[])
        life.attempted=[("synthetic-dsn","subject")]
        db=MagicMock()
        db.__enter__.return_value.execute.return_value.fetchone.return_value=(0,)
        with patch("latency_window_evidence.wait_quiescent",return_value={"quiescent":True}) as drain, \
             patch("latency_window_evidence.wait_background",side_effect=AssertionError("window required")), \
             patch("psycopg.connect",return_value=db), \
             patch.object(life,"_memory_dsn",return_value="synthetic-memory"), \
             patch.object(life,"_cleanup_owned"):
            life.after_action({"subject":"subject"})
            life.stop()
            self.assertEqual(drain.call_count,2)
            self.assertTrue(life.quiet)

class RuntimeSealTests(unittest.TestCase):
    def test_deep_seal_rejects_drift_and_missing_values(self):
        from matrix_lifecycle import verify_deep
        sealed = dict(deepTutor="a"*64, deepRuntime="b"*64)
        with patch("matrix_provision.deep_fingerprint", return_value=sealed) as fingerprint:
            verify_deep(sealed)
            fingerprint.assert_called_once()
            for changed in ({}, dict(sealed, deepTutor="c"*64), dict(sealed, deepRuntime="d"*64)):
                with self.assertRaises(GlobalStop):
                    verify_deep(changed)
        with patch("matrix_provision.deep_fingerprint", side_effect=AssertionError("must reject first")):
            with self.assertRaises(GlobalStop):
                verify_deep(dict(deepTutor="a"*64))

    def test_deep_hash_excludes_mutable_state(self):
        import latency_voice_ops as voice
        from matrix_provision import deep_fingerprint
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            def put(rel, data):
                path=root/rel
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(data)
            put("src/main.py",b"source")
            put("setup.py",b"setup")
            put("venv/bin/python",b"interpreter")
            meta="venv/lib/python3.13/site-packages/fixture.dist-info/"
            put(meta+"METADATA",b"metadata")
            put(meta+"RECORD",b"record")
            with patch.object(voice,"deep_root",return_value=root):
                initial=deep_fingerprint()
                put("data/state.sqlite",b"mutable database")
                put("logs/start.log",b"mutable log")
                self.assertEqual(deep_fingerprint(),initial)
                for rel in ("src/main.py","setup.py","venv/bin/python",meta+"METADATA",meta+"RECORD"):
                    original=(root/rel).read_bytes()
                    put(rel,original+b" changed")
                    self.assertNotEqual(deep_fingerprint(),initial,rel)
                    put(rel,original)
                self.assertEqual(deep_fingerprint(),initial)

    def test_manifest_and_runtime_seals(self):
        from matrix_lifecycle import verify_manifests, verify_runtime, sha
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(); base=root/"pilot"; base.mkdir()
            source=root/"packages/courses-contracts/manifest.a1.json"
            source.parent.mkdir(parents=True)
            source.write_text(json.dumps(dict(edition="1",course="test")))
            def write(path,value):
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(json.dumps(value)); path.chmod(0o600)
            write(base/"manifest-ui.json",dict(edition="1",course="test"))
            write(base/"manifest-setup.json",dict(edition="2",course="test"))
            hashes={name:sha(base/name) for name in ("manifest-ui.json","manifest-setup.json")}
            verify_manifests(base,root,hashes)
            write(base/"manifest-setup.json",dict(edition="2",course="changed"))
            with self.assertRaises(GlobalStop): verify_manifests(base,root,hashes)
            names={"manifest-ui.json","manifest-setup.json","trace-salt","memory/proxy","memory/password",
                   "native-pg/credentials.json","native-A/local.env","native-D/local.env"}
            for name in names: write(base/name,dict(test=name))
            write(base/"matrix-manifest.json",dict(planSha="test"))
            files={n:sha(base/n) for n in names}
            write(base/"runtime-ready.json",dict(files=files,registrationSha=digest(dict(planSha="test"))))
            ready=sha(base/"runtime-ready.json")
            verify_runtime(base,ready,files)
            write(base/"memory/password",dict(changed=True))
            with self.assertRaises(GlobalStop): verify_runtime(base,ready,files)
    def test_parent_symlink_is_rejected(self):
        from matrix_lifecycle import private_file
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            real=root/"real"; real.mkdir()
            f=real/"secret"; f.write_text("synthetic"); f.chmod(0o600)
            link=root/"link"; link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(GlobalStop): private_file(link/"secret")
    def test_docker_failure_is_not_absence(self):
        from types import SimpleNamespace
        from matrix_lifecycle import Lifecycle, docker_names, PREFIX
        fail=SimpleNamespace(returncode=1,stdout="",stderr="daemon unavailable")
        with patch("matrix_lifecycle.subprocess.run",return_value=fail):
            with self.assertRaises(GlobalStop): docker_names("container")
        life=Lifecycle({},"",0,"/",{})
        names=lambda k: {PREFIX+"-hs"} if k=="container" else set()
        with patch("matrix_lifecycle.docker_names",side_effect=names), \
             patch("owned_volume_cleanup.cleanup_pg"), \
             patch("owned_volume_cleanup.cleanup_other",side_effect=GlobalStop("foreign")) as clean:
            with self.assertRaises(GlobalStop): life._cleanup_owned()
            clean.assert_called_once_with("container",PREFIX+"-hs",life.owner)
        with patch("matrix_lifecycle.docker_names",side_effect=names), \
             patch("owned_volume_cleanup.cleanup_pg"), \
             patch("owned_volume_cleanup.cleanup_other") as clean:
            life._cleanup_owned()
            clean.assert_called_once_with("container",PREFIX+"-hs",life.owner)

if __name__=="__main__": unittest.main()
