import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from scripts.learning_lab.fixtures import seed
from services.courses.learning.catalog.profiles import Ref
from services.courses.learning.methods import (
    MethodConflict,
    Support,
    compile_methods,
    find_methods,
    resolve_method,
)

CONTRACTS = Path(__file__).resolve().parents[3] / "packages/courses-contracts"
SCHEMA = Draft202012Validator(
    json.loads((CONTRACTS / "manifest.v2.schema.json").read_text())
)
FAMILIES = {key: v["family"] for key, v in seed()["variants"].items()}


def sample(subject="physics"):
    manifest = json.loads(
        (CONTRACTS / f"examples/manifest.v2.{subject}.json").read_text()
    )
    resources = {
        key: Support(frozenset([p["role"]]), assists=frozenset(p["assists"]))
        for key, p in manifest["placements"].items()
    }
    return manifest, resources


def compile_plan(manifest, resources, **kwargs):
    SCHEMA.validate(manifest)
    return compile_methods(manifest, resources=resources, families=FAMILIES, **kwargs)


def fade(subject):
    manifest, resources = sample(subject)
    if subject == "appsec":
        m = manifest["steps"]["proposal"]
        m["variant"] = Ref("report").wire()
        watch = deepcopy(m)
        watch.update(
            variant=Ref("A-17").wire(),
            mode="training",
            help="hint",
            placements=["scene"],
            minutes=10,
        )
        watch["transitions"]["success"] = "proposal"
        manifest["steps"]["watch"] = watch
        manifest["entry"] = "watch"
        scene = deepcopy(manifest["placements"]["task"])
        scene.update(
            resource={"collectionId": "mobile", "objectId": "template", "revision": 1},
            assists=["visibility"],
            purpose="teach",
        )
        manifest["placements"]["scene"] = scene
        manifest["placements"]["task"]["resource"]["objectId"] = "report"
    watch = manifest["steps"]["watch"]
    watch.update(method=Ref("M5").wire(), maxRepeats=0)
    watch["transitions"]["difficulty"] = "@pause"
    manifest["placements"]["scene"]["role"] = "practice"
    resources["scene"] = Support(
        frozenset(["practice"]), assists=frozenset(watch["criteria"])
    )
    return manifest, resources


def test_find_by_phase_and_observable_action():
    assert {m.ref.id for m in find_methods()} == {f"M{i}" for i in range(1, 7)}
    assert {m.ref.id for m in find_methods(phase="explore")} == {"M1", "M2"}
    [latest] = find_methods(action="complete", revoked={Ref("M5")})
    assert latest.ref == Ref("M5", 2)
    for m in find_methods():
        assert all(
            (
                m.entry,
                m.teacher,
                m.learner,
                m.success,
                m.difficulty,
                m.settings,
                m.resource_roles,
            )
        )


@pytest.mark.parametrize(
    ("method", "role", "help_limit"),
    [
        ("M1", "demonstrate", "hint"),
        ("M2", "example", "hint"),
        ("M3", "example", "solution"),
        ("M4", "practice", "hint"),
        ("M5", "practice", "hint"),
    ],
)
def test_training_methods_then_fresh_probe(method, role, help_limit):
    manifest, resources = sample()
    manifest["steps"]["watch"].update(method=Ref(method).wire(), help=help_limit)
    manifest["placements"]["scene"]["role"] = role
    resources["scene"] = Support(
        frozenset([role]),
        cases=frozenset(["F1", "return"]),
        assists=frozenset(["stop"]),
    )
    result = compile_plan(manifest, resources)
    assert result["watch"].method.ref == Ref(method)
    assert result["probe"].method.ref == Ref("M6")
    assert result["probe"].family == "F2"


def test_same_revision_different_subjects_and_revocation():
    physics, appsec = fade("physics"), fade("appsec")
    original = compile_plan(*physics)["watch"]
    app = compile_plan(*appsec, substitutes={"watch": (Ref("M5", 2),)})["watch"]
    assert original.method is app.method
    appsec[0]["steps"]["watch"]["method"]["revision"] = 2
    new = compile_plan(*appsec)["watch"]
    assert (new.method.repeat_limit, app.method.repeat_limit) == (0, 1)
    revoked = {Ref("M5")}
    assert resolve_method(original, revoked=revoked) is None
    assert resolve_method(app, revoked=revoked) == new.method
    assert resolve_method(app, revoked=revoked | {Ref("M5", 2)}) is None
    with pytest.raises(MethodConflict, match="method_unavailable"):
        compile_plan(*physics, revoked=revoked)
    with pytest.raises(MethodConflict, match="incompatible_substitute"):
        compile_plan(*physics, substitutes={"watch": (Ref("M4"),)})


@pytest.mark.parametrize(
    ("path", "value", "code"),
    [
        ("probe.transitions.success", "watch", "unbounded_cycle"),
        ("watch.maxRepeats", 0, "unbounded_cycle"),
        ("watch.maxRepeats", 3, "repeat_limit"),
        ("watch.transitions.success", "@pause", "dead_end"),
        ("watch.transitions.success", "@finish", "missing_probe"),
        ("watch.transitions.decline", "@finish", "finish_without_success"),
        ("watch.transitions.exhausted", "watch", "unbounded_cycle"),
        ("watch.transitions.difficulty", "unknown", "unknown_step"),
        ("probe.mode", "training", "incompatible_mode"),
        ("watch.method.revision", 9, "method_unavailable"),
        ("watch.criteria", ["absent"], "unknown_criterion"),
        ("probe.placements", ["trial", "scene"], "disclosure"),
        ("probe.variant.id", "F1-graph", "known_variant"),
        ("probe.variant.id", "unreviewed", "unreviewed_variant"),
    ],
)
def test_branch_conflicts(path, value, code):
    manifest, resources = sample()
    *names, field = path.split(".")
    obj = manifest["steps"]
    for name in names:
        obj = obj[name]
    obj[field] = value
    with pytest.raises(MethodConflict) as failure:
        compile_plan(manifest, resources)
    assert failure.value.code == code
    assert failure.value.step in manifest["steps"]
    assert failure.value.field


def test_inaccessible_and_equivalent_replacement():
    manifest, resources = sample()
    resources["scene"] = replace(resources["scene"], available=False)
    with pytest.raises(
        MethodConflict, match="watch.placements.scene: missing_resource"
    ):
        compile_plan(manifest, resources)
    p = manifest["placements"]
    p["alternate"] = deepcopy(p["scene"])
    p["alternate"]["resource"]["revision"] = 2
    p["scene"]["alternatives"] = ["alternate"]
    resources["alternate"] = Support(
        frozenset(["demonstrate"]), views=frozenset(["graph"])
    )
    with pytest.raises(MethodConflict, match="missing_resource"):
        compile_plan(manifest, resources)
    resources["alternate"] = replace(resources["alternate"], views=frozenset(["ruler"]))
    assert compile_plan(manifest, resources)["watch"].placements == (
        "alternate",
        "reading",
    )
    del resources["reading"]
    assert compile_plan(manifest, resources)["watch"].placements == ("alternate",)


def test_trusted_support_beats_manifest_labels():
    manifest, resources = fade("physics")
    manifest["placements"]["scene"]["assists"] = []
    with pytest.raises(MethodConflict, match="unmarked_help"):
        compile_plan(manifest, resources)
    resources["scene"] = replace(resources["scene"], assists=frozenset())
    with pytest.raises(MethodConflict, match="missing_support"):
        compile_plan(manifest, resources)
    manifest["steps"]["watch"]["method"] = Ref("M2").wire()
    manifest["placements"]["scene"]["role"] = "example"
    resources["scene"] = Support(frozenset(["example"]), cases=frozenset(["F1"]))
    with pytest.raises(MethodConflict, match="missing_contrast"):
        compile_plan(manifest, resources)


def test_derived_answer_and_language_alias_are_not_fresh():
    manifest, resources = fade("appsec")
    resources["task"] = replace(resources["task"], discloses=frozenset(["report"]))
    with pytest.raises(MethodConflict, match="disclosure"):
        compile_plan(manifest, resources)
    manifest, resources = fade("appsec")
    manifest["steps"]["proposal"]["variant"] = Ref("A-17-en").wire()
    with pytest.raises(MethodConflict, match="known_variant"):
        compile_plan(manifest, resources)
    with pytest.raises(MethodConflict, match="known_variant"):
        compile_plan(*sample(), seen=frozenset(["F2"]))


def test_branch_join_takes_exposure_union_and_guaranteed_probe_intersection():
    manifest, resources = sample()
    watch = manifest["steps"]["watch"]
    branch = deepcopy(watch)
    manifest["steps"]["optional"] = branch
    with pytest.raises(MethodConflict, match="unreachable"):
        compile_plan(manifest, resources)
    branch.update(maxRepeats=0, variant=Ref("F2-graph").wire(), view="graph")
    branch["transitions"]["difficulty"] = "@pause"
    watch["transitions"]["decline"] = "optional"
    with pytest.raises(MethodConflict, match="known_variant"):
        compile_plan(manifest, resources)
    # A difficulty path reached the exit without a successful independent trial.
    manifest, resources = sample()
    manifest["steps"]["probe"]["transitions"]["difficulty"] = "explain"
    explain = deepcopy(manifest["steps"]["watch"])
    explain["transitions"].update(success="@finish", difficulty="@pause")
    manifest["steps"]["explain"] = explain
    manifest["steps"]["probe"]["transitions"]["success"] = "explain"
    with pytest.raises(MethodConflict, match="missing_probe"):
        compile_plan(manifest, resources)


def test_repeat_budget_and_pause():
    from services.courses.learning.methods import transition

    manifest, resources = sample()
    compile_plan(manifest, resources)
    assert transition(manifest, "watch", "difficulty", 1) == ("watch", 0)
    assert transition(manifest, "watch", "pause", 0) == ("@pause", 0)
    assert transition(manifest, "watch", "difficulty", 0) == ("@pause", 0)
    assert transition(manifest, "watch", "success", 1) == ("probe", 0)
    assert transition(manifest, "probe", "success", 0) == ("@finish", 0)
    with pytest.raises(MethodConflict, match="invalid_budget"):
        transition(manifest, "watch", "difficulty", 2)
