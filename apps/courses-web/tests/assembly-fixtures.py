"""Produce public projections with the real catalog compiler for browser tests."""
import json
from dataclasses import replace
from pathlib import Path

from services.courses.learning import tool_catalog as catalog
from services.courses.storage import digest

fixture = json.loads(Path("KnowledgeBase/SDD/changes/persea-learning-core/inputs/lesson-tools.v1.json").read_text())
context = catalog.Context(owner=("synthetic", "learner"), enrollment="fixture", generation=1,
    edition="fixture", task="fixture", criterion="fixture", mode="training", accepted_training=True,
    capabilities=frozenset({"motion.time", "motion.ruler", "motion.plot", "input.interval", "input.event",
                            "case.view", "input.text"}), allowed_tools=frozenset(catalog.TOOLS))
results = {}
for example in fixture["examples"]:
    spec = {k: example[k] for k in ("id", "source", "mode", "tools", "links", "submission")}
    if "requires" in example:
        spec["requires"] = example["requires"]
    variants = {spec["source"]: fixture["sources"][spec["source"]]}
    candidate = example["generatedExample"]
    if candidate["kind"] == "motion.candidate":
        variants[candidate["id"]] = {"kind": "motion.linear", **{k: candidate[k] for k in ("units", "t", "x")}}
    for ident, source in variants.items():
        ref = {"id": ident, "revision": 1, "digest": digest(source)}
        result = catalog.compile(ref, source, {**spec, "source": ident}, context)
        results[example["id"] + "/" + ident] = result["public"]
        if example["id"] == "physics.compare@1" and ident == "F1@1":
            manual = replace(context, capabilities=(context.capabilities - {"motion.time"}) | {"manual-frames"})
            results["manual/F1"] = catalog.compile(ref, source, {**spec, "source": ident}, manual)["public"]
print(json.dumps(results, ensure_ascii=False))
