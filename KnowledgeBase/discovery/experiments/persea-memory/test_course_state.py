"""Offline negative controls for the isolated course prototype."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from course_state import CourseState, extract
from reconcile_profile import approved


class StateTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.store = CourseState(self.path, "persea-test")
        self.addCleanup(self.store.db.close)
        self.item = {
            "scope": "test",
            "scene": "hotel",
            "turn": "live0",
            "user": "I'm a pilot",
            "reply": "Breakfast is at eight",
            "ref": {"id": "u"},
            "generated": {"id": "r"},
            "shown": {"id": "d"},
            "delivery": {
                "confirmed": "shown",
                "prefix_chars": 21,
                "target": {"id": "r"},
            },
        }
        self.proposal = {
            "actions": [
                {"key": "breakfast", "quote": "Breakfast is at eight"},
                {"key": "room", "quote": "Suite 900"},
            ],
            "facts": [{"field": "human.profession", "op": "set", "quote": "pilot"}],
        }

    def test_restart_and_scope(self):
        with patch("course_state.classify", return_value=self.proposal) as classify:
            self.store.record(self.item)
            self.store.record(self.item)
            classify.assert_called_once()
        reopened = CourseState(self.path, "persea-test")
        self.addCleanup(reopened.db.close)
        self.assertEqual(
            reopened.state("hotel"), ({}, {"breakfast": "Breakfast is at eight"})
        )
        for scene, user in [("hotel", "control"), ("cafe", "student"), ("", "student")]:
            self.assertEqual(reopened.state(scene, user), ({}, {}))

    def test_learner_identity_separate_from_scene(self):
        row = self.item | {"scene": "", "user": "I am Nina, a pilot."}
        with patch(
            "course_state.classify",
            return_value={
                "facts": [
                    {"field": "human.name", "op": "set", "quote": "Nina"},
                    {"field": "human.profession", "op": "set", "quote": "pilot"},
                ]
            },
        ):
            self.store.record(row)
        packet = {"rendered": "[]"}
        self.assertEqual(self.store.render(packet, "hotel", "student"), "[]")
        self.assertEqual(
            len(
                json.loads(self.store.render(packet, "", "student"))[
                    "current_user_fields"
                ]
            ),
            2,
        )

    def test_delivery(self):
        for invalid in [
            {"confirmed": "pending"},
            {"prefix_chars": 2},
            {"target": {"id": "other"}},
        ]:
            with self.assertRaises(ValueError):
                self.store.record(
                    self.item | {"delivery": self.item["delivery"] | invalid}
                )
        self.assertEqual(self.store.state("hotel"), ({}, {}))

    def test_retraction_requires_grounding(self):
        msg = "I also play piano"
        result = {"decision": "additional", "withdrawal": msg, "replacement": msg}
        self.assertFalse(approved(result, [msg], msg))
        self.assertFalse(
            approved(
                result | {"decision": "superseded", "withdrawal": "I stopped"},
                [msg],
                msg,
            )
        )
        self.assertTrue(
            approved(
                result | {"decision": "superseded", "withdrawal": "I stopped"},
                ["I stopped"],
                msg,
            )
        )

    def test_extra_value_cannot_overwrite(self):
        data = {
            "scene": "",
            "user": "I also play piano",
            "tutor": "Great",
            "current": {"music.instrument": {"op": "set", "quote": "viola"}},
        }
        facts, _ = extract(
            data,
            {
                "facts": [
                    {"field": "music.instrument", "op": "set", "quote": "piano"},
                    {"field": "human.name", "op": "set", "quote": "Jo"},
                ]
            },
        )
        self.assertFalse(facts)


if __name__ == "__main__":
    unittest.main()
