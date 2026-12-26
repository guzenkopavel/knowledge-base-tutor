"""Offline selector, child environment and protocol checks for quality2."""
import json
import os
from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / "scripts/course-pilot"
sys.path.insert(0, str(PILOT))
from latency_campaign import campaign
from latency_quality_run import browser_env
from latency_quality_guard import verify_plan


def env(arm, tail=False):
    e = dict(COURSES_QUALITY_APPROVED="1", COURSES_DIALOGUE_MODE="1",
             COURSES_DIALOGUE_CAMPAIGN=("quality2" if tail else "quality1") + "-" + arm,
             COURSES_LATENCY_DIAG="1", COURSES_TTS_COMPARE="1",
             COURSES_DIAG_OWNER="00000000-0000-4000-8000-000000000001")
    if tail:
        e["COURSES_QUALITY_TAIL"] = "1"
    return e


class TailScopeTest(unittest.TestCase):
    def test_both_arms_and_versions(self):
        for arm in ("A", "D"):
            for tail in (False, True):
                e = env(arm, tail)
                self.assertEqual(campaign(e), ("quality2" if tail else "quality1") + "-" + arm)
                # Import only. No preparation or process startup.
                with patch.dict(os.environ, e, clear=True):
                    m = runpy.run_path(str(PILOT / "latency_memory.py"), run_name="offline_probe")
                self.assertEqual(m["BASE"].name, "quality2" if tail else "quality1")
                self.assertEqual(m["WORK"].name, "derived-" + campaign(e))
                self.assertIn(campaign(e), m["DIALOGUE_SUBNET"])
        self.assertNotEqual(m["DIALOGUE_SUBNET"]["quality2-A"], m["DIALOGUE_SUBNET"]["quality2-D"])

    def test_reject_mixed_or_unapproved_scope(self):
        cases = [
            dict(env("A"), COURSES_QUALITY_TAIL="1"),
            dict(env("A", True), COURSES_DIALOGUE_CAMPAIGN="quality1-A"),
            dict(env("D", True), COURSES_QUALITY_TAIL="0"),
            dict(env("D", True), COURSES_DIALOGUE_CAMPAIGN="quality2-X"),
            dict(env("A", True), COURSES_MATRIX_APPROVED="1"),
            dict(env("A", True), COURSES_VOICE_MEMORY_MODE="1"),
            dict(env("A", True), COURSES_DIALOGUE_MODE="0"),
            dict(env("D", True), COURSES_QUALITY_APPROVED="0"),
            {"COURSES_QUALITY_TAIL": "1"},
        ]
        for e in cases:
            with self.subTest(e=e), self.assertRaises(ValueError):
                campaign(e)

    def test_actual_browser_cap_types(self):
        a = dict(metadata=dict(action="draft", version="D", engine="deeptutor",
            mode="review", lesson="cafe", profile="G"), subjects=["subject"],
            voices=["voice"], upper=dict(tutor=3, grader=2, G=4, X=0, F=0))
        result = browser_env(a, {}, {})
        for name, expected in (("COURSES_QUALITY_MODEL_CAPS", {"tutor":3,"grader":2}),
                               ("COURSES_QUALITY_VOICE_CAPS", {"G":4,"X":0,"F":0})):
            parsed = json.loads(result[name])
            self.assertEqual(parsed, expected)
            self.assertTrue(all(type(n) is int and n >= 0 for n in parsed.values()))

    def test_tail_requires_verified_parent(self):
        parent_module = type(sys)("quality_parent")
        parent_module.verified_parent = Mock(return_value={"schema": 1})
        with patch.dict(sys.modules, quality_parent=parent_module), \
             patch("latency_quality_guard.protocol.verify") as verify:
            verify_plan({"run":"synthetic"}, {"source":"hash"}, env("A", True))
            parent_module.verified_parent.assert_called_once()
            verify.assert_called_once_with({"run":"synthetic"}, {"source":"hash"}, parent={"schema":1})
        with patch("latency_quality_guard.protocol.verify") as verify:
            verify_plan({"run":"synthetic"}, {"source":"hash"}, env("D"))
            verify.assert_called_once_with({"run":"synthetic"}, {"source":"hash"})


if __name__ == "__main__":
    unittest.main()
