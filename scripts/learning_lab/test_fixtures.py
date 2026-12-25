import json
import unittest
from datetime import datetime, timedelta
from fractions import Fraction
from uuid import UUID

from scripts.learning_lab.fixtures import ManualClock, prompt, seed
from scripts.learning_lab.fixtures.oracles import (
    CASE_ANSWERS,
    WORKSHEET,
    motion_reference,
)


class LabFixtures(unittest.TestCase):
    def test_isolated_principals_and_reset(self):
        lab = seed()
        baseline = json.dumps(lab, sort_keys=True)
        actors = lab["actors"]
        self.assertEqual(
            len(
                {
                    (a["app_id"], a["tenant_id"], UUID(a["subject_id"]))
                    for a in actors.values()
                }
            ),
            6,
        )
        for name in ("foreign", "other_tenant"):
            self.assertEqual(
                actors["learner"]["subject_id"], actors[name]["subject_id"]
            )
        self.assertNotEqual(
            actors["learner"]["tenant_id"], actors["other_tenant"]["tenant_id"]
        )
        self.assertNotEqual(actors["learner"]["app_id"], actors["foreign"]["app_id"])
        lab["cohort"]["members"].clear()
        lab["motion"]["F1"]["t"].clear()
        self.assertEqual(baseline, json.dumps(seed(), sort_keys=True))

    def test_expected_physics(self):
        # Hand calculations from AC-02–04, AC-10, AC-20 and AC-31.
        expected = {
            "F1": ([(2, 4)], [3, 0, -2], [0, 6, 6, 10], 2, Fraction(5, 3)),
            "F2": ([(1, 3)], [-3, 0, 2], [0, 3, 3, 7], 1, Fraction(7, 5)),
            "F3": ([(1, 3)], [3, 0, -1.5], [0, 3, 3, 6], 0, Fraction(6, 5)),
            "F4": ([(2, 3)], [-2, 0, 3.5], [0, 4, 4, 11], 3, Fraction(11, 5)),
            "return": ([], [2, -2], [0, 2, 4], 0, 2),
        }
        for name, points in seed()["motion"].items():
            stops, velocities, path, displacement, mean = expected[name]
            self.assertEqual(
                motion_reference(points),
                {
                    "stops": stops,
                    "velocities": velocities,
                    "path": path,
                    "distance": path[-1],
                    "displacement": displacement,
                    "mean_speed": mean,
                },
                name,
            )

    def test_independent_prompts(self):
        lab = seed()
        for key, variant in lab["variants"].items():
            result = prompt(key)
            fields = {"id", "language", "text", "view"}
            if variant["view"] != "text":
                fields.add("points")
                self.assertEqual(set(result["points"]), {"x", "t"})
            self.assertEqual(set(result), fields)
            public = json.dumps(result, ensure_ascii=False)
            for answer in (
                WORKSHEET["hint"],
                *WORKSHEET["rows"],
                "10 м",
                "1,67",
                "превью",
                "заголовок",
                "preview",
                "title",
            ):
                self.assertNotIn(answer, public)
            for case in CASE_ANSWERS.values():
                for text in (
                    case["retention"],
                    case["visibility"],
                    *case["authorship"],
                ):
                    self.assertNotIn(text, public)
        with self.assertRaises(KeyError):
            prompt("oracles")
        self.assertEqual(
            lab["variants"]["A-17"]["family"], lab["variants"]["A-17-en"]["family"]
        )
        for branch in lab["branches"].values():
            self.assertNotIn(lab["variants"][branch["probe"]]["family"], branch["seen"])

    def test_sources_and_rights(self):
        lab = seed()
        ru, en, graded = lab["tasks"]
        self.assertEqual(ru["id"], en["translation_of"])
        self.assertEqual(ru["source"], en["source"])
        self.assertIsNone(ru["grade"])
        self.assertIsNone(en["grade"])
        self.assertNotEqual(graded["source"], ru["source"])
        self.assertEqual(graded["grade"], "Middle")
        sections = lab["external"]["sections"]
        self.assertEqual([s["id"] for s in sections], ["observe", "graph", "check"])
        self.assertEqual(
            [s["id"] for s in sections if "copy" in s["rights"]], ["observe"]
        )
        self.assertEqual([s["id"] for s in sections if "text" in s], ["observe"])

    def test_clock_and_deadline(self):
        lab = seed()
        clock = ManualClock()
        self.assertEqual(clock.now().isoformat(), lab["now"])
        short, long = lab["schedule"]["windows"]
        review, homework = lab["schedule"]["items"]
        self.assertEqual(short["minutes"] + long["minutes"], 60)
        self.assertEqual(review["minutes"] + homework["minutes"], 55)
        self.assertNotIn(homework["mode"], short["modes"])
        self.assertIn(homework["mode"], long["modes"])
        start = datetime.fromisoformat(long["start"])
        due = datetime.fromisoformat(homework["external_due"])
        self.assertLess(start + timedelta(minutes=homework["minutes"]), due)
        self.assertGreater(clock.advance(days=2), due)
        self.assertLess(ManualClock().now(), start)

    def test_isolated_cohort(self):
        lab = seed()
        members = lab["cohort"]["members"]
        subjects = {m["subject_id"] for m in members if m["gap"]}
        self.assertEqual(len(subjects), 20)
        self.assertTrue(
            subjects.isdisjoint(a["subject_id"] for a in lab["actors"].values())
        )
        rows = [
            row for m in members for row in m["observations"] for _ in row["courses"]
        ]
        self.assertEqual(len(rows), 25)
        attempts = {row["attempt_id"]: row for row in rows}
        self.assertEqual(len(attempts), 24)
        for stage, count, passed in (("initial", 16, 12), ("review", 8, 6)):
            group = [row for row in attempts.values() if row["stage"] == stage]
            self.assertEqual(len(group), count)
            self.assertEqual(sum(row["passed"] for row in group), passed)
        for m in members:
            if len(m["observations"]) > 1:
                self.assertTrue(m["observations"][0]["passed"])
