"""The three SRC-30 examples and hostile declarations at the catalog boundary."""
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from services.courses.contracts import Failure
from services.courses.learning import tool_catalog as catalog
from services.courses.storage import digest

FIXTURE = Path(__file__).resolve().parents[3] / "KnowledgeBase/SDD/changes/persea-learning-core/inputs/lesson-tools.v1.json"


def context(**changes):
    base = catalog.Context(owner=("app", "tenant", "learner"), enrollment="enrollment", generation=1,
        edition="edition", task="task", criterion="criterion", mode="training",
        capabilities=frozenset({"motion.time", "motion.ruler", "motion.plot", "input.interval",
                                "input.event", "case.view", "input.text"}),
        allowed_tools=frozenset(catalog.TOOLS), accepted_training=True)
    return replace(base, **changes)


def examples():
    fixture = json.loads(FIXTURE.read_text())
    for spec in fixture["examples"]:
        source = fixture["sources"][spec["source"]]
        ref = {"id": spec["source"], "revision": 1, "digest": digest(source)}
        yield ref, source, {k: v for k, v in spec.items() if k != "generatedExample"}


def test_three_examples_and_independent_values():
    results = [catalog.compile(ref, src, spec, context()) for ref, src, spec in examples()]
    assert len(results) == 3
    assert results[0]["private"]["rule"] == "case.hand-off@1"
    assert results[1]["private"]["values"]["distance"] == {"numerator": 10, "denominator": 1}
    assert all("values" not in r["public"] and "verification" not in r["public"] for r in results)
    assert all(json.dumps(r) for r in results)


@pytest.mark.parametrize("index", range(3))
def test_missing_links_and_wrong_units_are_rejected(index):
    ref, source, spec = list(examples())[index]
    for i in range(len(spec["links"])):
        bad = deepcopy(spec)
        del bad["links"][i]
        with pytest.raises(Failure):
            catalog.compile(ref, source, bad, context())
    bad_source = deepcopy(source)
    if source["kind"] == "motion.linear":
        bad_source["units"] = ["s", "km"]
    else:
        bad_source["events"].pop()
    with pytest.raises(Failure):
        catalog.compile({**ref, "digest": digest(bad_source)}, bad_source, spec, context())


def test_malformed_and_cross_domain_inputs_fail_closed():
    ref, source, spec = list(examples())[1]
    for change in ({"mode": []}, {"submission": [{}]}, {"id": []}, {"tools": [{}]},
                   {"links": [{"from": [], "to": "cart.time", "type": "model.seconds"}]}):
        with pytest.raises(Failure):
            catalog.compile(ref, source, {**spec, **change}, context())
    bad = deepcopy(spec)
    bad["tools"][-1]["input"] = []
    with pytest.raises(Failure):
        catalog.compile(ref, source, bad, context())
    bad = deepcopy(spec)
    bad["tools"].append({"id": "unrelated", "tool": "timeline@1"})
    with pytest.raises(Failure):
        catalog.compile(ref, source, bad, context())
    caps = (context().capabilities - {"motion.time"}) | {"manual-frames"}
    result = catalog.compile(ref, source, spec, context(capabilities=frozenset(caps)))
    assert "play" not in result["public"]["capabilities"]["clock"]
    assert catalog.search("play", "motion.linear", context(capabilities=frozenset(caps))) == []
    assert catalog.search("select-interval", "motion.linear", context(capabilities=frozenset(caps)))


def test_assessment_requires_approval_and_new_semantics():
    ref, source, spec = list(examples())[1]
    assessed = {**spec, "mode": "assessment"}
    ctx = context(mode="assessment", approved_template=spec["id"], evaluation_ref="key")
    with pytest.raises(Failure):
        catalog.compile(ref, source, assessed, ctx)  # initial selection reveals a value
    assessed.pop("selection")
    with pytest.raises(Failure):
        catalog.compile(ref, source, assessed, replace(ctx, evaluation_ref=None))
    trained = catalog.compile(ref, source, spec, context())
    with pytest.raises(Failure):
        catalog.compile(ref, source, assessed, ctx, seen=[trained["semantic"]])
    accepted = catalog.compile(ref, source, assessed, ctx)
    assert accepted["private"]["evaluationRef"] == "key"
    shifted = {**source, "x": [v + 10 for v in source["x"]]}
    assert catalog.validate_source({**ref, "digest": digest(shifted)}, shifted)[1] == trained["semantic"]


@pytest.mark.parametrize("index", [1, 2], ids=["G6-ruler", "G9-compare"])
def test_generated_training_cannot_be_relabelled_as_fresh_assessment(index):
    fixture = json.loads(FIXTURE.read_text())["examples"][index]
    _, _, spec = list(examples())[index]
    ref, source = catalog.candidate(spec["id"], fixture["generatedExample"])
    training = {**spec, "source": ref["id"]}
    shown = catalog.compile(ref, source, training, context())
    assessment = {k: v for k, v in training.items() if k != "selection"}
    assessment["mode"] = "assessment"
    approved = context(mode="assessment", approved_template=spec["id"], evaluation_ref="key")
    with pytest.raises(Failure):
        catalog.compile(ref, source, assessment, replace(approved, approved_template=None))
    with pytest.raises(Failure):
        catalog.compile(ref, source, {**assessment, "id": spec["id"] + "-renamed"}, approved)
    with pytest.raises(Failure):
        catalog.compile(ref, source, assessment, approved, seen=[shown["semantic"]])
    assert catalog.compile(ref, source, assessment, approved)["private"]["evaluationRef"] == "key"


def test_bounded_variants_and_links():
    raw = {"kind": "motion.candidate", "id": "G6@1", "units": ["s", "m"],
           "t": [0, 1, 4, 6], "x": [1, 5, 5, 2]}
    ref, source = catalog.candidate("physics.ruler@1", raw)
    assert catalog.validate_source(ref, source)[0]["distance"].numerator == 7
    g9 = {**raw, "id": "G9@1", "t": [0, 2, 3, 7], "x": [2, 6, 6, -4]}
    ref, source = catalog.candidate("physics.compare@1", g9)
    values, _ = catalog.validate_source(ref, source)
    assert values["distance"] == 14 and values["mean-speed"] == 2
    assert values["velocity"][-1].numerator == -5 and values["velocity"][-1].denominator == 2
    for bad in ({**raw, "t": [0, 1, 1, 6]}, {**raw, "units": ["s", "km"]},
                {**raw, "code": "print(1)"}, {**raw, "x": [1, 5, 4, 2]}):
        with pytest.raises(Failure):
            catalog.candidate("physics.ruler@1", bad)


def test_action_search_and_unavailable_requests_never_start_generation():
    manual = context(capabilities=frozenset({"manual-frames", "static-plot", "input.interval"}))
    assert catalog.search("show-interval", "motion.linear", manual) == ["plot@1"]
    assert catalog.search("select-interval", "motion.linear", manual) == ["interval@1"]
    assert catalog.request_option("accelerated-motion", "motion.accelerated", manual)["status"] == "unavailable"
    denied = catalog.request_option("additional-video", "motion.linear", manual)
    assert denied["reason"] == "budget_exhausted" and not denied["paid"] and denied["alternatives"]


def test_editor_never_imports_personal_or_unreviewed_compositions():
    from scripts.learning_lab.publish_lesson_tool import issue
    from services.courses.learning import tool_release
    from services.courses.learning.tool_sources import reference

    library_ref = {"collectionId": "learning-demo", "objectId": "F1-ruler", "revision": 1}
    ref = reference(library_ref)
    spec = {**list(examples())[1][2], "source": ref["id"]}

    class NoWrites:
        def call(self, *_args, **_kwargs):
            pytest.fail("An invalid release reached Library")

    for bad in (spec, {**{k: v for k, v in spec.items() if k != "selection"},
                       "tools": [*spec["tools"], {"id": "extra", "tool": "response@1", "input": "speech-or-text"}]}):
        checksum = tool_release.checksum(tool_release.encode(tool_release.payload(ref, bad)))
        with pytest.raises(Failure):
            issue(NoWrites(), {"sourceLibraryRef": library_ref, "composition": bad,
                              "objectId": "lesson-test", "revision": 1}, checksum)
