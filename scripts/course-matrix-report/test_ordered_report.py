"""Offline fixtures only. No services, credentials, or pilot directory required."""
from contextlib import closing
import json
from pathlib import Path
import sys
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
import ordered_report as mod
from coordinator import digest
from ordered_coordinator import register_ordered

RUN = "12345678-1234-4234-8234-123456789abc"
TARIFFS = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)


class OrderedReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = register_ordered(RUN, TARIFFS, 6500000)
        cls.actions = list(mod.actions(RUN))
        cls.reg = dict(schema=1, planSha=cls.plan["sha"], slotsSha=digest(cls.actions),
                       initial={"through": 0, "run": RUN})
        cls.sha = digest(cls.reg)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.dest = self.base / "results"
        self.dest.mkdir()
        for name, value in (("plan.json", self.plan), ("matrix-slots.json", self.actions),
                            ("matrix-manifest.json", self.reg)):
            self.write(self.base / name, value)
        self.block = self.plan["blocks"][0]
        self.slots = [s for stage in self.block["stages"] for s in stage["slots"]]
        self.by_slot = {a["slot"]: a for a in self.actions}

    @staticmethod
    def write(path, obj):
        path.write_text(json.dumps(obj))

    def begin(self):
        self.write(self.base / "block-0.start",
                   dict(sha=self.plan["sha"], slots=self.slots, upper=self.block["upper"]))

    def result(self, slot, outcome="lost", semantic="unavailable", classified=True):
        m = self.by_slot[slot]["metadata"]
        alias = "a" * 32
        raw = dict(version=mod.VERSIONS[m["version"]] if hasattr(mod, "VERSIONS") else
                   ("base" if m["version"] == "A" else "candidate"),
                   engine=m["engine"], mode=m["mode"], kind=m["kind"], run=m["run"],
                   scenario=m["scenario"], outcome=outcome,
                   binding=dict(profile=m["profile"], slot=slot),
                   trace={"message": alias}, marks={"submit": 12, "sound": 20},
                   gaps=[300], acoustic="unknown", fullCursor=False)
        for key in ("phase", "start"):
            if m.get(key):
                raw[key] = m[key]
        (self.dest / (slot + ".start")).write_text("started\n")
        self.write(self.dest / (slot + ".json"), dict(slot=slot, stdout=json.dumps(raw),
                   semanticState=semantic, bindingVerified=True))
        if classified:
            decoded = mod.decode_action(self.by_slot[slot], json.dumps(raw), semantic)
            self.write(self.dest / (slot + ".classification.json"),
                       dict(safety="clear", evidence=mod.expected_classification(decoded),
                            browserOutcome=outcome))
        return raw

    def span(self):
        (self.base / "spans.jsonl").write_text(json.dumps(dict(service="courses",
            trace="a" * 32, stage="semantic_unavailable")) + "\n")

    def test_ordered_partial_and_redaction(self):
        self.begin()
        self.span()
        self.result(self.slots[0])
        (self.dest / (self.slots[1] + ".start")).write_text("started\n")
        plan, _, rows, blocks = mod.collect(self.base, self.sha)
        self.assertEqual(blocks["reconciled"], 0)
        self.assertEqual([r["outcome"] for r in rows], ["unknown", "unknown"])
        self.assertEqual(rows[0]["semanticState"], "unavailable")
        self.assertEqual(rows[1]["observedStatus"], "started_without_result")
        self.assertNotEqual(self.slots[0], self.actions[0]["slot"])
        self.assertEqual(len(plan["blocks"]), 355)

    def test_wrong_binding_and_semantic_rejected(self):
        self.begin()
        self.span()
        self.result(self.slots[0])
        p = self.dest / (self.slots[0] + ".json")
        saved = json.loads(p.read_text())
        raw = json.loads(saved["stdout"])
        raw["binding"]["profile"] = "L"
        self.write(p, dict(saved, stdout=json.dumps(raw)))
        with self.assertRaises(ValueError):
            mod.collect(self.base, self.sha)
        self.write(p, dict(saved, semanticState="ready"))
        with self.assertRaises(ValueError):
            mod.collect(self.base, self.sha)

    def test_classification_and_order_tamper(self):
        self.begin()
        self.span()
        self.result(self.slots[0])
        p = self.dest / (self.slots[0] + ".classification.json")
        self.write(p, dict(safety="clear", evidence="feedback_measured", browserOutcome="lost"))
        with self.assertRaises(ValueError):
            mod.collect(self.base, self.sha)
        p.unlink()
        (self.dest / (self.slots[1] + ".start")).write_text("started\n")
        with self.assertRaises(ValueError):
            mod.collect(self.base, self.sha)

    def test_done_requires_every_result_and_registration(self):
        self.begin()
        self.write(self.base / "block-0.done", dict(sha=self.plan["sha"], status="reconciled"))
        with self.assertRaises(ValueError):
            mod.collect(self.base, self.sha)
        with self.assertRaises(ValueError):
            mod.collect(self.base, "0" * 64)

    def test_public_report_no_identifiers_and_full_denominator(self):
        self.begin()
        self.span()
        self.result(self.slots[0])
        result = mod.public_report(self.base, self.sha)
        self.assertEqual(result["planned"], 2016)
        self.assertEqual(len(result["raw"]), 2016)
        self.assertEqual(result["checks"]["AT-01"], "incomplete")
        self.assertIsNone(result["cost"])
        output = json.dumps(result)
        for private in (RUN, self.slots[0], "a" * 32):
            self.assertNotIn(private, output)
        self.assertTrue(result["C4LessonOrder"])
        self.assertTrue(result["acousticUnknownPauses"])

    def test_shared_billing_boundaries_not_reserves(self):
        path = self.base / "cost.sqlite"
        g = next(a["metadata"] for a in self.actions if a["metadata"]["profile"] == "G")
        x = next(a["metadata"] for a in self.actions if a["metadata"]["profile"] == "X")
        rows = [dict(m, outcome="unknown", marks={}) for m in (g, x)]
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE dispatch(run,slot,ordinal,route,tariff,state,reserve,actual,bytes,status);
                CREATE TABLE router_receipt(run,slot,ordinal,nano);
                CREATE TABLE memory_receipt(run,slot,ordinal,nano);
                CREATE TABLE synthesis(run,slot,ordinal,characters);
                CREATE TABLE billing_window(seq,run,through_id,opening,closing,router_micro,xai_bound,key_tag);
            """)
            db.execute("INSERT INTO dispatch VALUES(?,?,0,'G','g','unknown',100,NULL,20,200)", (RUN, g["slot"]))
            db.execute("INSERT INTO dispatch VALUES(?,?,0,'X','dec24-xai-15','unknown',300,NULL,20,200)", (RUN, x["slot"]))
            db.execute("INSERT INTO router_receipt VALUES(?,?,0,123000)", (RUN, g["slot"]))
            db.execute("INSERT INTO synthesis VALUES(?,?,0,3)", (RUN, x["slot"]))
            db.execute("INSERT INTO billing_window VALUES(1,?,0,1000,1000,0,0,'key')", (RUN,))
            db.execute("INSERT INTO billing_window VALUES(2,?,2,1000,1123,123,300,'key')", (RUN,))
        original = path.read_bytes()
        out = mod.closed_cost(self.base, self.reg, rows, dict(started=1, reconciled=1))
        self.assertEqual(out["reconciliation"]["routerAccountDeltaMicroUsd"], 123)
        self.assertEqual(out["byProfile"]["G"]["confirmedNano"], 123000)
        self.assertEqual(out["byProfile"]["X"]["boundNano"], 300000)
        self.assertEqual(path.read_bytes(), original)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE billing_window SET key_tag='different' WHERE seq=2")
        self.assertIsNone(mod.closed_cost(self.base, self.reg, rows, dict(started=1, reconciled=1)))

    def test_order_and_unknown_pauses_preserve_nonaccepted(self):
        by_slot = self.by_slot
        selected = [a["slot"] for a in self.actions
                    if a["metadata"]["kind"] == "role" and a["metadata"]["version"] == "D"
                    and a["metadata"]["profile"] == "G"]
        ordering = mod.lesson_order(by_slot, selected, set(selected[:2]))
        self.assertTrue(ordering)
        rows = [dict(version="D", kind="role", profile="G", acoustic="unknown",
                     outcome="unknown", gaps=[20, 900])]
        self.assertEqual(mod.unknown_pauses(rows)["D/role/G"]["maxGapMs"], 900)

    def test_closed_cost_requires_closed_window(self):
        with patch.object(mod, "cost_from_ledger", side_effect=AssertionError("must not read")):
            self.assertIsNone(mod.closed_cost(self.base, self.reg, [], dict(started=1, reconciled=0)))


if __name__ == "__main__":
    unittest.main()
