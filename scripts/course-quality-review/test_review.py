import json
import struct
import tempfile
import unittest
import wave
from pathlib import Path

import review


def fixture(root):
    """Synthetic PCM and anonymous rows only. No actual speech or services."""
    root = Path(root)
    samples = root / "samples"
    samples.mkdir(mode=0o700)
    rows = []
    for v, version in enumerate(("A", "D")):
        ids = []
        for i in range(2):
            ident = f"{1 + v * 2 + i:032x}"
            path = samples / (ident + ".wav")
            with wave.open(str(path), "wb") as out:
                out.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                out.writeframes(struct.pack("<h", 1000 + v * 50) * 1600)
            path.chmod(0o600)
            ids.append({"id": ident, "group": f"{100 + i:032x}"})
        rows.append({"version": version, "engine": "reference", "mode": "review", "profile": "G",
                     "lesson": "cafe", "kind": "voice", "check": "C7:A04_A11", "outcome": "open",
                     "acoustic": "measurement_unknown", "needsListening": True, "text": True,
                     "cursor": True, "meaning": True, "nextStep": True, "source": True, "samples": ids,
                     "studentText": "PRIVATE_SENTINEL"})
    (root / "rows.json").write_text(json.dumps({"rows": rows}))
    return rows, samples


def exports(mapping):
    return [{"session": session, "independent": True, "records": [
        {"code": code, "position": 10, "meaning": True, "intelligible": True,
         "natural": True, "note": ""}
        for code in aliases]} for session, aliases in mapping["sessions"].items()]


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.root.chmod(0o700)
        self.rows, self.samples = fixture(self.root)
        self.out = self.root / "sessions"
        review.prepare(self.rows, self.samples, self.out)
        self.mapping = json.loads((self.out / "map.json").read_bytes())

    def tearDown(self):
        self.temp.cleanup()

    def state(self, votes):
        result = review.report(self.rows, self.samples, self.mapping, votes)
        return next(r["voice"]["C7:A04_A11"] for r in result["matrix"]
                    if all(r[k] == v for k, v in {"version": "A", "engine": "reference",
                        "mode": "review", "profile": "G", "lesson": "cafe"}.items()))

    def first_a(self, export):
        ident = self.rows[0]["samples"][0]["id"]
        aliases = self.mapping["sessions"][export["session"]]
        return next(r for r in export["records"] if aliases[r["code"]] == ident)

    def test_independent_sessions_and_native_verdict(self):
        a, b = exports(self.mapping)
        self.assertEqual(self.state([]), "open")
        self.assertEqual(self.state([a]), "open")
        self.assertEqual(self.state([a, b]), "pass")
        self.first_a(b)["meaning"] = False
        self.assertEqual(self.state([a, b]), "open")
        self.first_a(b)["meaning"] = None
        self.assertEqual(self.state([a, b]), "open")
        b["independent"] = False
        self.assertEqual(self.state([a, b]), "open")
        with self.assertRaises(ValueError):
            self.state([a, a])

    def test_unanimous_negative_delegates_to_native_gate(self):
        a, b = exports(self.mapping)
        for vote in (a, b):
            for r in vote["records"]:
                r["intelligible"] = False
        self.assertEqual(self.state([a, b]), "fail")

    def test_boundaries_and_bad_exports(self):
        a, b = exports(self.mapping)
        self.first_a(b)["position"] = 100
        self.assertEqual(self.state([a, b]), "open")
        self.first_a(b)["position"] = 300
        with self.assertRaises(ValueError):
            self.state([a, b])
        a["records"].append(a["records"][0])
        with self.assertRaises(ValueError):
            self.state([a])

    def test_exact_cell_and_group_required(self):
        for field in ("engine", "mode", "profile", "lesson", "check"):
            rows = json.loads(json.dumps(self.rows))
            rows[1][field] = "invalid"
            self.assertEqual(review.pairs(rows), [])
        rows = json.loads(json.dumps(self.rows))
        rows[1]["samples"][0]["group"] = "f" * 32
        self.assertEqual(len(review.pairs(rows)), 2)
        rows[1]["samples"][0]["id"] = rows[0]["samples"][0]["id"]
        with self.assertRaises(ValueError):
            review.pairs(rows)
        rows = json.loads(json.dumps(self.rows))
        rows[1]["source"] = False
        self.assertEqual(review.pairs(rows), [])

    def test_source_and_permissions(self):
        a, b = exports(self.mapping)
        self.rows[0]["outcome"] = "fail"
        with self.assertRaises(ValueError):
            self.state([a, b])
        self.rows[0]["outcome"] = "open"
        wav = next(self.samples.glob("*.wav"))
        wav.write_bytes(wav.read_bytes() + b"changed")
        with self.assertRaises(ValueError):
            self.state([a, b])
        wav.chmod(0o644)
        with self.assertRaises(ValueError):
            self.state([a, b])

    def test_anonymous_pages_and_no_overwrite(self):
        for p in (self.out / "review-1.html", self.out / "review-2.html"):
            page = p.read_text()
            self.assertNotIn("PRIVATE_SENTINEL", page)
            self.assertNotIn(str(self.root), page)
            for row in self.rows:
                for sample in row["samples"]:
                    self.assertNotIn(sample["id"], page)
                    self.assertNotIn(sample["group"], page)
            self.assertEqual(p.stat().st_mode & 0o077, 0)
        self.assertEqual(self.out.stat().st_mode & 0o077, 0)
        with self.assertRaises(ValueError):
            review.prepare(self.rows, self.samples, self.out)

    def test_symlink_rejected(self):
        wav = next(self.samples.glob("*.wav"))
        target = self.root / "other.wav"
        wav.rename(target)
        wav.symlink_to(target)
        with self.assertRaises(ValueError):
            self.state([])


if __name__ == "__main__":
    unittest.main()
