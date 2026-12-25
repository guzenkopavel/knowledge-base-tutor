import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from scripts.learning_lab.fixtures import seed
from services.courses.learning.catalog.profiles import (
    ENGLAND,
    MAPPINGS,
    PROFILES,
    PROGRAMMES,
    Ref,
)
from services.courses.learning.curriculum import (
    bindings,
    compare_profiles,
    presentation,
    profile,
    school_options,
    validate_bindings,
)

CONTRACTS = Path(__file__).resolve().parents[3] / "packages/courses-contracts"


@pytest.mark.parametrize(
    ("year", "stage"),
    [
        ("Reception", "EYFS"),
        ("Year 6", "KS2"),
        ("Year 7", "KS3"),
        ("Year 9", "KS3"),
        ("Year 10", "KS4"),
        ("Year 11", "KS4"),
        ("Year 12", "Sixth Form"),
        ("Year 13", "Sixth Form"),
    ],
)
def test_local_stages(year, stage):
    assert ENGLAND.stage(year) == stage
    if stage == "Sixth Form":
        assert school_options("England", year, "Science")["options"] == []


def test_introductory_sixth_grade_is_not_aligned_to_ru_basic():
    result = school_options("RU", "6", "Физика")
    assert result["options"] == []
    assert result["general"] == Ref("physics-intro", 2).wire()
    assert "curriculum" not in bindings("physics-intro")
    with pytest.raises(ValueError):
        bindings("physics-intro", curriculum=Ref("ru-basic"))
    [ninth] = school_options("RU", "9", "Физика")["options"]
    assert ninth["status"] == "demonstration"
    assert ninth["profile"] == Ref("physics-9").wire()
    assert ninth["curriculum"] == bindings("physics-9")["curriculum"]
    assert ninth["years"] == ["9"]


def test_science_year_and_stage_are_different():
    with pytest.raises(ValueError):
        school_options("England", "6", "Science")
    year_six = school_options(
        "England", "Year 6", "Science", programme=Ref("eng-science")
    )
    [item] = year_six["options"]
    assert item["years"] == ["Year 6"]
    assert "тень" in profile(item["profile"]["id"]).assignment
    ninth = school_options("England", "Year 9", "Science")
    assert ninth["needsChoice"]
    national, local = ninth["options"]
    assert national["stage"] == "KS3" and national["years"] == []
    assert national["recommended"] is None
    assert local["years"] == ["Year 7", "Year 8", "Year 9"]
    assert local["recommended"] == "Year 8" and local["due"] == "KS3"
    assert local["source"] != national["source"]
    assert school_options("UK", "Year 9", "Science")["options"] == []
    with pytest.raises(ValueError, match="choose"):
        bindings("science-ks3")
    with pytest.raises(ValueError):
        bindings("science-ks3", curriculum=Ref("ru-basic"))
    chosen = bindings("science-ks3", curriculum=Ref("eng-science"))
    assert "curriculum" not in bindings("mobile-appsec")
    # Language preferences are owned by the learner, not school placement.
    assert "language" not in chosen
    assert chosen["profile"] == national["profile"]
    assert "ru" not in chosen["curriculum"]["id"]
    assert chosen["curriculum"] == national["curriculum"]


def test_path_projection_preserves_original_and_shows_only_requested_axis():
    f1 = seed()["motion"]["F1"]
    assert presentation(f1, "distance-graph") == {
        "view": "distance-graph",
        "time": "t, с",
        "axis": "s, м",
        "interpolation": "linear",
        "points": [[0, 0], [2, 6], [4, 6], [6, 10]],
    }
    original = presentation(f1, "graph")
    assert original["axis"] == "x, м"
    assert original["points"] == [[0, 0], [2, 6], [4, 6], [6, 2]]
    assert f1 == seed()["motion"]["F1"]


@pytest.mark.parametrize(
    "points",
    [
        {"t": [0, 0], "x": [0, 2]},
        {"t": [1, 2], "x": [0]},
        {"t": [1, 2], "x": [0, float("inf")]},
    ],
)
def test_refuse_invalid_motion(points):
    with pytest.raises(ValueError):
        presentation(points, "graph")


def test_reviewed_mapping_is_directed_and_only_a_candidate():
    before = bindings("physics-9")
    rows = compare_profiles("science-ks3", "physics-9")["rows"]
    candidates = [r for r in rows if r["next"] == "check-evidence"]
    assert [r["criterion"]["id"] for r in candidates] == ["mean-speed"]
    assert candidates[0]["candidates"] == [
        {
            "criterion": Ref("mean-speed").wire(),
            "requirement": Ref("motion-mean").wire(),
        }
    ]
    assert {"velocity", "displacement", "justification"} <= {
        r["criterion"]["id"] for r in rows if r["next"] == "probe"
    }
    assert all(
        not r["candidates"]
        for r in compare_profiles("physics-9", "science-ks3")["rows"]
    )
    rows = compare_profiles("physics-intro", "physics-9")["rows"]
    assert [r["criterion"]["id"] for r in rows if r["candidates"]] == ["distance"]
    stop = next(r for r in rows if r["criterion"]["id"] == "stop")
    assert stop["reasons"] and not stop["candidates"]
    assert bindings("physics-9") == before


def test_grade_and_provenance_are_per_source():
    appsec = profile("mobile-appsec")
    assert appsec.specialization == "Mobile AppSec"
    assert appsec.role and appsec.kind == "professional"
    tasks = seed()["tasks"]
    for _, goal in appsec.goals:
        versions = [t for t in tasks if Ref(t["source"], t["revision"]) == goal.source]
        assert len([t for t in versions if "translation_of" not in t]) == 1
        assert {t["grade"] for t in versions} == {goal.grade}
        assert goal.depth and goal.skill
    goals = dict(appsec.goals)
    assert goals["retain"].grade is None
    assert goals["dispatch"].grade == "Middle"
    assert "grade" not in bindings("mobile-appsec")["goals"]["dispatch"]


def test_two_evidence_policies_on_the_same_two_actions():
    one, many = bindings("mobile-appsec"), bindings("mobile-appsec", 2)
    old, new = one["goals"]["dispatch"], many["goals"]["dispatch"]
    assert old["criteria"] == new["criteria"] == ["authorship", "justification"]
    assert old["requirement"] != new["requirement"]
    assert one["criteria"] == many["criteria"]
    for key in old["criteria"]:
        c = one["criteria"][key]
        assert (
            c["mandatory"] and c["independence"] == "unassisted" and c["validDays"] > 0
        )
    assert old["evidence"] == "single-work" and new["evidence"] == "combined"
    one["goals"]["dispatch"] = new
    with pytest.raises(ValueError, match="goals"):
        validate_bindings(one)
    with pytest.raises(ValueError):
        bindings("mobile-appsec", 3)


@pytest.mark.parametrize(
    ("subject", "target"),
    [
        ("physics", "physics-intro"),
        ("physics", "physics-9"),
        ("appsec", "mobile-appsec"),
    ],
)
def test_manifest_binding_schema(subject, target):
    schema = json.loads((CONTRACTS / "manifest.v2.schema.json").read_text())
    manifest = json.loads(
        (CONTRACTS / f"examples/manifest.v2.{subject}.json").read_text()
    )
    fields = bindings(target)
    if manifest["profile"] == fields["profile"]:
        for name in ("goals", "criteria"):
            for key, value in manifest[name].items():
                assert fields[name][key] == value
    # Validate the shape of the catalog fields alone, not a compiled lesson.
    for key, value in fields.items():
        Draft202012Validator(
            {"$defs": schema["$defs"], **schema["properties"][key]}
        ).validate(value)
    validate_bindings(fields)
    fields["criteria"].clear()
    with pytest.raises(ValueError):
        validate_bindings(fields)


def test_catalog_references_resolve_without_collisions():
    assert len({p.ref for p in PROFILES}) == len(PROFILES)
    assert len({p.ref for p in PROGRAMMES}) == len(PROGRAMMES)
    endpoints = set()
    requirements, criteria = {}, {}
    for p in PROFILES:
        goals = dict(p.goals)
        assert len(goals) == len(p.goals)
        for goal in goals.values():
            assert requirements.setdefault(goal.ref, goal) == goal
            assert set(goal.prerequisites + goal.recommended) <= goals.keys()
            for c in goal.criteria:
                assert criteria.setdefault(c.ref, c) == c
                endpoints.add((p.ref, goal.ref, c.ref))
    for mapping in MAPPINGS:
        assert (
            mapping.source_profile,
            mapping.source_requirement,
            mapping.source_criterion,
        ) in endpoints
        assert (
            mapping.target_profile,
            mapping.target_requirement,
            mapping.target_criterion,
        ) in endpoints
