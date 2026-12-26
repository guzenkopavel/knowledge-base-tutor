"""Offline contracts for the new voice campaign; no service or ledger access."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import latency_voice3 as provenance
import voice_memory_runner as runner
from latency_voice2 import require_fresh, PREVIOUS

T = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)


class Voice3Tests(unittest.TestCase):
    def test_registration_requires_both_immutable_predecessors(self):
        previous = {"voice-memory1": PREVIOUS, "voice-memory2": provenance.SECOND}
        with self.assertRaises(ValueError):
            runner.register(str(uuid4()), T, {"last": 1}, campaign="voice-memory3",
                            nominal={r: 0 for r in T}, predecessor={})
        plan = runner.register(str(uuid4()), T, {"last": 1}, campaign="voice-memory3",
                               nominal={r: 0 for r in T}, predecessor=previous)
        runner.verify(plan)
        self.assertEqual(plan["armUpper"]["grader"], 6)
        require_fresh(plan, runner.register(str(uuid4()), T, {"last": 1}))
        with self.assertRaises(ValueError):
            require_fresh(plan, plan)
        plan["predecessor"] = {}
        with self.assertRaises(ValueError):
            runner.verify(plan)

    def test_archive_mutation_and_consumed_d_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "voice-memory2"
            base.mkdir()
            (base / "quarantine.start").touch()
            (base / "quarantine.json").write_text(json.dumps({"lastArm": "A", "status": "unproven"}))
            artifact = base / "artifact.json"
            artifact.write_text("{}")
            expected = {"artifact.json": hashlib.sha256(artifact.read_bytes()).hexdigest()}
            with patch.object(provenance, "SECOND", expected), patch.object(provenance, "first_evidence", return_value={"first": "hash"}):
                self.assertEqual(provenance.previous_evidence(tmp)["voice-memory2"], expected)
                artifact.write_text("changed")
                with self.assertRaises(ValueError):
                    provenance.previous_evidence(tmp)
                artifact.write_text("{}")
                (base / "D.started.json").touch()
                with self.assertRaises(ValueError):
                    provenance.previous_evidence(tmp)

    def test_symlink_archive_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "voice-memory2"
            base.mkdir()
            (base / "quarantine.start").touch()
            target = Path(tmp) / "target"
            target.write_text("{}")
            (base / "artifact").symlink_to(target)
            expected = {"artifact": hashlib.sha256(target.read_bytes()).hexdigest()}
            with patch.object(provenance, "SECOND", expected), patch.object(provenance, "first_evidence", return_value={}):
                with self.assertRaises(ValueError):
                    provenance.previous_evidence(tmp)

    def test_prepare_seal_and_browser_binding_in_isolation(self):
        self.prepare_case("voice-memory3")

    def test_fourth_prepare_seal_and_browser_binding_in_isolation(self):
        self.prepare_case("voice-memory4")

    def prepare_case(self,campaign):
        from contextlib import ExitStack, nullcontext
        import latency_block as block
        import latency_diag as diag
        import latency_native_memory as native
        import latency_voice_prepare as preparation
        import latency_voice_ops as ops
        import latency_voice_binding as binding
        import latency_campaign
        import latency_voice4
        from latency_voice2 import PREVIOUS
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp).resolve()
            ll, old, project, deep = (root / n for n in ("ll", "old", "project", "deep"))
            for p in (ll, old, project, deep):
                p.mkdir(mode=0o700)
            (old / "pilot.json").write_text(json.dumps({"run": str(uuid4())}))
            (old / "cost.sqlite").touch()
            (project / "packages/courses-contracts").mkdir(parents=True)
            (project / "packages/courses-contracts/manifest.a1.json").write_text("{}")
            (deep / "venv/bin").mkdir(parents=True)
            (deep / "venv/bin/python").touch()
            (deep / "src").mkdir()
            prior = runner.register(str(uuid4()), T, {"last": 0})
            prior2 = runner.register(str(uuid4()), T, {"last": 0})
            previous_plans = [("voice-memory1", prior), ("voice-memory2", prior2)]
            if campaign=="voice-memory4":
                previous_plans.append(("voice-memory3", runner.register(str(uuid4()), T, {"last": 0})))
            for name, plan in previous_plans:
                (ll / name).mkdir()
                (ll / name / "plan.json").write_text(json.dumps(plan))
            predecessor = {"voice-memory1": PREVIOUS, "voice-memory2": provenance.SECOND}
            if campaign=="voice-memory4":
                predecessor["voice-memory3"]=latency_voice4.THIRD
            snapshot = {"last": 0}
            def build(argv, **kw):
                out = Path(argv[-1])
                out.mkdir()
                (out / "index.html").touch()
            def fake_native():
                pass
            def fake_fingerprint(base, old):
                return {"config": {"plan.json": hashlib.sha256((base / "plan.json").read_bytes()).hexdigest()}}
            for target, name, value in (
                (block, "LL", ll), (block, "OLD", old), (block, "ROOT", project),
                (block, "ledger", lambda: snapshot),
                (diag, "validate_billing_run", lambda *a: None),
                (diag, "provision_courses", lambda *a: None),
                (diag, "cluster", lambda *a: None),
                (native, "prepare", fake_native),
                (preparation, "deep_root", lambda: deep),
                (preparation, "policy", lambda *a: ({}, T)),
                (ops, "nominal_snapshot", lambda *a: {r: 0 for r in T}),
                (provenance if campaign=="voice-memory3" else latency_voice4, "previous_evidence", lambda *a: predecessor),
                (preparation, "fingerprint", fake_fingerprint),
                (preparation, "sha", lambda p: hashlib.sha256(p.read_bytes()).hexdigest()),
                (preparation.subprocess, "run", build),
            ):
                stack.enter_context(patch.object(target, name, value))
            stack.enter_context(patch("latency_dialogue_run.require_reconciled", lambda *a: None))
            stack.enter_context(patch("latency_runner.operator_lock", lambda: nullcontext()))
            base = preparation.prepare(campaign=campaign)
            plan = json.loads((base / "plan.json").read_text())
            self.assertEqual(plan["upper"]["grader"], 12)
            if campaign=="voice-memory4":
                from latency_voice4 import scenario_contract
                self.assertEqual(plan["scenario"],scenario_contract())
                changed=dict(plan,scenario=dict(plan["scenario"],factPolicy="relaxed"))
                with self.assertRaises(ValueError): runner.verify(changed)
            self.assertEqual(plan["predecessor"], predecessor)
            self.assertFalse((base / "seal.json").exists())
            self.assertEqual(preparation.seal(campaign=campaign),
                             hashlib.sha256((base / "seal.json").read_bytes()).hexdigest())
            with self.assertRaises(ValueError):
                preparation.seal(campaign=campaign)
            for arm in "AD":
                row = next(r for r in plan["slots"] if r["arm"] == arm)
                arm_dir = ll / (campaign+"-"+arm)
                pilot = arm_dir / "pilot.json"
                pilot.write_text("{}")
                pilot.chmod(0o600)
                seal = {"config": {"plan.json": hashlib.sha256((arm_dir / "plan.json").read_bytes()).hexdigest()},
                        "pilotSha": hashlib.sha256(pilot.read_bytes()).hexdigest(),
                        "parentSeal": hashlib.sha256((base / "seal.json").read_bytes()).hexdigest()}
                (arm_dir / "seal.json").write_text(json.dumps(seal))
                (arm_dir / "seal.json").chmod(0o600)
                token = arm_dir / "credentials" / (row["subject"] + ".token")
                token.write_text("fixture")
                token.chmod(0o600)
                env = ops.browser_environment(arm_dir, row, {"ROOT": project}, "local",
                    {"memory": "local", "user-profile": "local"}, "synthetic", "salt",
                    plan["voiceCaps"][arm], plan["voices"][arm]["slots"], campaign=campaign)
                self.assertEqual(latency_campaign.campaign(env), campaign+"-"+arm)
                self.assertEqual(env["COURSES_DIALOGUE_MODE"], "1")
                self.assertEqual(binding.voice_binding(env, arm_dir), "fixture")
                with self.assertRaises(ValueError):
                    latency_campaign.campaign(dict(env, COURSES_VOICE_MEMORY_MODE="0"))
