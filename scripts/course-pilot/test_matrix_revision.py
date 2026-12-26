"""Offline revision checks. No services, provider, credentials or real ledger."""
import copy
import errno
import json
import os
from collections import Counter, defaultdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from uuid import uuid4

from coordinator import GlobalStop, digest
from latency_matrix import actions
from matrix_provision import TARIFFS, BLOCK_CAP, disjoint, verify_parent
from ordered_coordinator import (register_ordered, validate_ordered, register_legacy_ordered,
                                 execute_strict_block)
import matrix_lifecycle as life
import latency_matrix_guard as guard
from ledger_controller import config

RUN = "00000000-0000-4000-8000-000000000001"
OLD = "00000000-0000-4000-8000-000000000002"
PARENT = dict(run=OLD, planSha="1"*64, slotsSha="2"*64, registrationSha="3"*64)

class RevisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = register_ordered(RUN, TARIFFS, BLOCK_CAP, parent=PARENT)
        cls.by = validate_ordered(cls.plan)
        cls.slots = [s for b in cls.plan["blocks"] for st in b["stages"] for s in st["slots"]]

    def test_complete_unique_and_strict_pair_order(self):
        self.assertEqual(len(self.slots), 2016)
        self.assertEqual(set(self.slots), set(self.by))
        self.assertEqual(len(set(self.slots)), 2016)
        pairs = defaultdict(list)
        for s in self.slots:
            m = self.by[s]["metadata"]
            pairs[m["pair"]].append(m["version"])
        for p in pairs.values():
            self.assertIn(p, (["A","D"],["D","A"]))
        self.assertEqual(len(pairs), 1008)
        self.assertTrue(all(b["holdMicro"] <= BLOCK_CAP for b in self.plan["blocks"]))

    def test_dialogue_lessons_start_and_order(self):
        groups, pair_seen = defaultdict(list), set()
        for s in self.slots:
            m = self.by[s]["metadata"]
            if m["kind"] not in ("role", "personal") or m["pair"] in pair_seen:
                continue
            pair_seen.add(m["pair"])
            groups[(m["profile"],m["kind"])].append(m)
        self.assertEqual(len(groups), 8)
        for group in groups.values():
            self.assertEqual(len(group),36)
            lessons = [m["lesson"] for m in group]
            self.assertTrue(all(a != b for a,b in zip(lessons,lessons[1:])))
            self.assertEqual(Counter(m["start"] for m in group), {"first":18,"continuation":18})
            self.assertEqual(Counter(m["version"] for m in group), {"A":18,"D":18})
            for lesson in ("cafe","hotel"):
                subset = [m for m in group if m["lesson"] == lesson]
                self.assertEqual(len(subset),18)
                for start in ("first","continuation"):
                    cell = [m for m in subset if m["start"] == start]
                    self.assertEqual(sorted(Counter(m["version"] for m in cell).values()), [4,5])

    def test_feedback_and_interrupt_coverage(self):
        feedback, cuts = defaultdict(list), defaultdict(list)
        seen=set()
        for s in self.slots:
            m=self.by[s]["metadata"]
            if m["pair"] in seen: continue
            seen.add(m["pair"])
            if m["kind"] == "feedback":
                feedback[(m["profile"],m["mode"],m["series"])].append(m)
            if m["kind"] == "interrupt":
                cuts[(m["profile"],m["phase"])].append(m)
        self.assertEqual(len(feedback),16)
        for g in feedback.values():
            self.assertEqual(len(g),36)
            self.assertEqual(Counter((m["lesson"],m["case"]) for m in g),
                {(l,c):6 for l in ("cafe","hotel") for c in ("success","error","help")})
        self.assertEqual(len(cuts),12)
        for g in cuts.values():
            self.assertEqual(Counter(m["action"] for m in g),{"speech":10,"button":2})
            self.assertEqual(Counter((m["lesson"],m["action"]) for m in g),
                {(l,a):n for l in ("cafe","hotel") for a,n in (("speech",5),("button",1))})

    def test_tamper_legacy_and_parent_rejected(self):
        p=copy.deepcopy(self.plan)
        p["blocks"][0]["stages"][0]["slots"][0] = p["blocks"][1]["stages"][0]["slots"][0]
        p.pop("sha"); p["sha"]=digest(p)
        with self.assertRaises(ValueError): validate_ordered(p)
        with self.assertRaises(ValueError): register_ordered(OLD,TARIFFS,BLOCK_CAP,parent=PARENT)
        with self.assertRaises(ValueError): register_ordered(RUN,TARIFFS,BLOCK_CAP+1,parent=PARENT)
        old=register_legacy_ordered(RUN,TARIFFS,BLOCK_CAP) if False else dict(schema=1)
        with self.assertRaises((ValueError,KeyError)): validate_ordered(old)
        rows=list(actions(RUN))
        disjoint(rows,list(actions(OLD)),RUN,OLD)
        with self.assertRaises(GlobalStop): disjoint(rows,rows,RUN,OLD)
        with self.assertRaises(GlobalStop): disjoint(rows,[],RUN,RUN)

    def test_ceiling_is_inherited_not_rebased(self):
        limits={"G":dict(requests=1,microUsd=1)}
        with patch("matrix_provision.historical_parent",return_value=(PARENT,
            dict(limits=limits,baseSha="4"*64,tariffs=TARIFFS), [])):
            self.assertEqual(verify_parent(Path("/synthetic"),PARENT,limits,"4"*64),[])
            with self.assertRaises(GlobalStop): verify_parent(Path("/synthetic"),PARENT,{},"4"*64)
            with self.assertRaises(GlobalStop): verify_parent(Path("/synthetic"),PARENT,limits,"5"*64)
        base=dict(run=OLD,total=10_000_000,googleRoute="google-vertex/global",profiles={})
        for k,rate in TARIFFS.items():
            entry=dict(perRequest=rate,maxBytes=1024,tariff="synthetic")
            if k in ("G","X","F"): base["profiles"][k]=entry
            else: base[k]=entry
        snap=dict(run=OLD,counts=dict.fromkeys(TARIFFS,0),
                  routeSpent=dict.fromkeys(TARIFFS,0),spent=9_999_999)
        cap={k:dict(requests=100,microUsd=100_000_000) for k in TARIFFS}
        counts=dict.fromkeys(TARIFFS,0); counts["memory"]=1
        with self.assertRaises(GlobalStop): config(base,snap,counts,TARIFFS,BLOCK_CAP,cap)

    def test_stage_claim_and_approval(self):
        p=self.plan; b=p["blocks"][0]; st=b["stages"][0]
        approval=dict(planSha=p["sha"],block=0)
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as td:
            d=Path(td)
            for name,obj in (("approval-0.json",approval),("block-0.start",
                dict(sha=p["sha"],slots=[s for stage in b["stages"] for s in stage["slots"]]))):
                (d/name).write_text(json.dumps(obj)); (d/name).chmod(0o600)
            with patch.object(guard,"read_scope",return_value=(p,list(self.by.values()))):
                rows=guard.stage_scope(d,0,0,st["arm"],approval=digest(approval))
                self.assertEqual([r["slot"] for r in rows],st["slots"])
                with self.assertRaises(ValueError): guard.stage_scope(d,0,0,st["arm"],approval="0"*64)
                with self.assertRaises(ValueError): guard.stage_scope(d,0,0,
                    "D" if st["arm"]=="A" else "A",approval=digest(approval))
                (d/"block-0.done").touch()
                with self.assertRaises(ValueError): guard.stage_scope(d,0,0,st["arm"],approval=digest(approval))

    def test_cleanup_retains_volume_if_unproven(self):
        l=object.__new__(life.Lifecycle)
        l.owner=str(uuid4()); l.quiet=False; l._volume_armed=True
        with patch.object(life,"docker_names",side_effect=[{life.PREFIX+"-pg"},set()]), \
             patch("owned_volume_cleanup.cleanup_pg",return_value=True) as pg:
            with self.assertRaisesRegex(GlobalStop,"volume retained"): l._cleanup_owned()
            self.assertTrue(pg.call_args.kwargs["preserve"])

    def test_cleanup_rejects_inherited_and_missing(self):
        l=object.__new__(life.Lifecycle)
        l.owner=str(uuid4()); l.quiet=True; l._volume_armed=True
        with patch.object(life,"docker_names",side_effect=[set(),set()]):
            with self.assertRaisesRegex(GlobalStop,"disappeared"): l._cleanup_owned()
        l._volume_armed=False
        with patch.object(life,"docker_names",side_effect=[{life.PREFIX+"-pg"},set()]), \
             patch("owned_volume_cleanup.cleanup_pg",side_effect=GlobalStop("unarmed")) as pg:
            with self.assertRaises(GlobalStop): l._cleanup_owned()
            self.assertFalse(pg.call_args.args[2])

    def test_settle_only_after_stop_and_only_bind_collision(self):
        l=object.__new__(life.Lifecycle)
        l.procs=[]; l.clusters=[]; l.active=None; l.quiet=True
        def collision(*a):
            try: raise OSError(errno.EADDRINUSE,"busy")
            except OSError as e: raise GlobalStop("occupied") from e
        with patch.object(life,"docker_names",return_value=set()), \
             patch.object(life.socket,"socket") as sock, patch.object(life.time,"sleep") as sleep:
            s=sock.return_value.__enter__.return_value
            s.bind.side_effect=collision
            l.post_stop=False
            with self.assertRaises(GlobalStop): l.assert_stopped()
            sleep.assert_not_called()
            l.post_stop=True
            calls=iter(range(1000))
            def bind_once(*args):
                if next(calls)==0: raise OSError(errno.EADDRINUSE,"busy")
            s.bind.side_effect=bind_once
            l.assert_stopped()
            self.assertEqual(sleep.call_count,1)
            self.assertFalse(l.post_stop)
        l.post_stop=True
        with patch.object(life,"docker_names",side_effect=GlobalStop("daemon unavailable")), \
             patch.object(life.time,"sleep") as sleep:
            with self.assertRaises(GlobalStop): l.assert_stopped()
            sleep.assert_not_called()


class ObserverTests(unittest.TestCase):
    def test_per_arm_exact_trace_and_unknown(self):
        from matrix_correlation import observation_offset, hindsight_evidence
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            for arm in ("A","D"):
                file=root/("hindsight-status-"+arm)
                file.touch(mode=0o600)
            a=root/"hindsight-status-A"
            a.write_text("1 404 " + "a"*32 + "\n")
            offset=observation_offset(root,"A")
            with a.open("a") as out:
                out.write("2 200 " + "b"*32 + "\n3 timeout " + "a"*32 + "\n4 503 " + "a"*32 + "\n")
            raw={"trace":{"message":"a"*32}}
            self.assertEqual(hindsight_evidence(root,"A",offset,raw),
                {"state":"observed","counts":{"503":1,"timeout":1},"classes":{"5xx":1,"timeout":1}})
            self.assertEqual(hindsight_evidence(root,"D",0,raw)["state"],"unknown")
            self.assertEqual(hindsight_evidence(root,"A",0,{})["state"],"unknown")
            self.assertEqual(hindsight_evidence(root,"A",offset,{"trace":{"message":"b"*32}})["counts"],{"200":1})
            with self.assertRaises(ValueError): hindsight_evidence(root,"A",10**9,raw)
            a.chmod(0o644)
            with self.assertRaises((ValueError,GlobalStop)): observation_offset(root,"A")

    def test_malformed_or_symlink_observation_fails_closed(self):
        from matrix_correlation import observation_offset, hindsight_evidence
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(); a=root/"hindsight-status-A"
            a.touch(mode=0o600); a.write_text("not-a-status\n")
            with self.assertRaises(ValueError):
                hindsight_evidence(root,"A",0,{"trace":{"message":"a"*32}})
            a.unlink(); a.symlink_to(root/"elsewhere")
            with self.assertRaises((OSError,GlobalStop)): observation_offset(root,"A")



class ActualObserverTests(unittest.TestCase):
    def test_same_observer_for_both_arms_no_payload(self):
        import runpy
        import sys
        import types
        from types import SimpleNamespace
        observer=Path(__file__).parent/"hindsight_observer/sitecustomize.py"
        tag="a"*32
        for arm in ("A","D"):
            with tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp).resolve()/("hindsight-status-"+arm)
                path.touch(mode=0o600)
                requests=types.ModuleType("requests")
                class Session:
                    def send(self,request,**kwargs):
                        if kwargs.get("timeout_test"): raise requests.Timeout()
                        return SimpleNamespace(status_code=404)
                requests.Timeout=type("Timeout",(Exception,),{})
                requests.ConnectionError=type("ConnectionError",(Exception,),{})
                requests.sessions=SimpleNamespace(Session=Session)
                timing=types.ModuleType("services.common.course_timing")
                timing.code=lambda: tag
                env=dict(COURSES_HINDSIGHT_OBSERVE_FILE=str(path),
                    COURSES_HINDSIGHT_OBSERVE_TRACE="1",COURSES_HINDSIGHT_OBSERVE_ERRORS="1")
                with patch.dict(sys.modules,{"requests":requests,"services.common.course_timing":timing}), \
                     patch.dict(os.environ,env,clear=True):
                    runpy.run_path(str(observer))
                    req=SimpleNamespace(method="POST",url="http://127.0.0.1:19941/v1/default/banks/private/memories/recall")
                    self.assertEqual(Session().send(req).status_code,404)
                    with self.assertRaises(requests.Timeout): Session().send(req,timeout_test=True)
                    Session().send(SimpleNamespace(method="POST",url="http://example.invalid/ignored"))
                lines=path.read_text().splitlines()
                self.assertEqual(len(lines),2)
                self.assertTrue(lines[0].endswith(" 404 "+tag))
                self.assertTrue(lines[1].endswith(" timeout "+tag))
                self.assertNotIn("private",path.read_text())
                self.assertNotIn("http",path.read_text())



class LoadTests(unittest.TestCase):
    def test_load_is_optional_and_does_not_select(self):
        from matrix_runner import load_sample
        with patch("matrix_runner.os.getloadavg",return_value=(1.23456,2.0,3.0)), \
             patch("matrix_runner.os.cpu_count",return_value=8):
            self.assertEqual(load_sample(),dict(load1=1.235,load5=2.0,load15=3.0,cpuCount=8))
        with patch("matrix_runner.os.getloadavg",side_effect=OSError), \
             patch("matrix_runner.os.cpu_count",return_value=None):
            self.assertEqual(load_sample(),dict(load1=None,load5=None,load15=None,cpuCount=None))
        with patch("matrix_runner.os.getloadavg",return_value=(float("nan"),1.0,2.0)):
            self.assertIsNone(load_sample()["load1"])



class AllocationTests(unittest.TestCase):
    def test_revision2_personal_setup_and_role_continuation(self):
        from coordinator import upper
        for a in actions(RUN):
            m=a["metadata"]
            old=upper(m)["memory"]
            new=upper(m,revision=2)["memory"]
            if m["kind"]=="personal":
                self.assertEqual(new,96)
                self.assertEqual(old,96 if m["start"]=="continuation" else 16)
            elif m["kind"]=="role" and m["start"]=="continuation":
                self.assertEqual((old,new),(16,32))
            else:
                self.assertEqual((old,new),(16,16))

    def test_legacy_report_valid_but_execution_denied(self):
        legacy=register_legacy_ordered(RUN,TARIFFS,BLOCK_CAP)
        from ordered_coordinator import validate_ordered
        self.assertEqual(len(validate_ordered(legacy)),2016)
        ops=MagicMock()
        with self.assertRaisesRegex(GlobalStop,"Legacy execution"):
            execute_strict_block(legacy,0,ops)
        self.assertFalse(ops.mock_calls)

    def test_early_coverage_and_alternation(self):
        plan=register_ordered(RUN,TARIFFS,BLOCK_CAP,parent=PARENT)
        by=validate_ordered(plan)
        first=[by[s]["metadata"] for b in plan["blocks"] if b["index"] < next(b["index"] for b in plan["blocks"] if b["stratum"][0]=="role" and b["stratum"][1]=="continuation") for st in b["stages"] for s in st["slots"]]
        dialogue={(m["profile"],m["kind"],m["lesson"]) for m in first if m["kind"] in ("role","personal")}
        self.assertEqual(dialogue,{(v,k,l) for v in "LGFX" for k in ("role","personal") for l in ("cafe","hotel")})
        cuts={(m["profile"],m["phase"],m["action"]) for m in first if m["kind"]=="interrupt"}
        self.assertEqual(cuts,{(v,p,a) for v in "LGFX" for p in ("early","middle","late") for a in ("speech","button")})
        self.assertTrue(all(b["holdMicro"]<=BLOCK_CAP for b in plan["blocks"]))



class HistoricalEvidenceTests(unittest.TestCase):
    def test_legacy_anchor_is_read_only_and_tamper_is_rejected(self):
        from matrix_provision import historical_parent, verify_parent
        legacy=register_legacy_ordered(OLD,TARIFFS,BLOCK_CAP)
        rows=list(actions(OLD))
        limits={"memory":{"requests":100,"microUsd":2200000}}
        reg=dict(schema=1,planSha=legacy["sha"],slotsSha=digest(rows),
                 limits=limits,baseSha="4"*64,tariffs=TARIFFS)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            old=root/"matrix1"; old.mkdir(mode=0o700)
            for name,value in (("plan.json",legacy),("matrix-slots.json",rows),("matrix-manifest.json",reg)):
                f=old/name; f.write_text(json.dumps(value)); f.chmod(0o600)
            before={p.name:p.read_bytes() for p in old.iterdir()}
            identity,_,actual=historical_parent(root,digest(reg))
            self.assertEqual(actual,rows)
            self.assertEqual(verify_parent(root,identity,limits,"4"*64),rows)
            self.assertEqual(before,{p.name:p.read_bytes() for p in old.iterdir()})
            with self.assertRaises(GlobalStop): historical_parent(root,"0"*64)
            with self.assertRaises(GlobalStop): verify_parent(root,identity,{},"4"*64)
            (old/"matrix-slots.json").write_text("[]")
            with self.assertRaises(GlobalStop): historical_parent(root,digest(reg))



class SourceSealTests(unittest.TestCase):
    def test_actual_source_paths_and_operator_hash(self):
        from matrix_provision import source_hashes, EXTRA
        from matrix_lifecycle import operator_hash, operator_paths, sha, ROOT
        root=Path(os.environ.get("MATRIX_SOURCE_TEST_ROOT",ROOT)).resolve(strict=True)
        paths=operator_paths()
        self.assertIn("scripts/course-matrix/owned_volume_cleanup.py",paths)
        self.assertNotIn("scripts/course-pilot/owned_volume_cleanup.py",paths)
        self.assertTrue(all((root/name).is_file() for name in paths | set(EXTRA)))
        expected={name:sha(root/name) for name in sorted(paths)}
        self.assertEqual(operator_hash(root),digest(expected))
        sources=source_hashes(root)
        self.assertTrue(paths <= sources.keys())
        self.assertTrue(all(sources[name]==value for name,value in expected.items()))
        self.assertTrue(all(sources[name]==sha(root/name) for name in EXTRA))

    def test_runtime_source_preflight_stops_before_any_services(self):
        from matrix_provision import build_runtime, source_hashes
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            with self.assertRaises(FileNotFoundError): source_hashes(root)
            with patch("matrix_provision.source_hashes",side_effect=GlobalStop("source missing")), \
                 patch("socket.socket",side_effect=AssertionError("must not probe ports")):
                with self.assertRaisesRegex(GlobalStop,"source missing"):
                    build_runtime(root,root)
            self.assertEqual(list(root.iterdir()),[])

if __name__=="__main__": unittest.main()
