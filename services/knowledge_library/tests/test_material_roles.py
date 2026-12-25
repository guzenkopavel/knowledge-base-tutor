"""Offline checks of trusted material reviews at the Courses compilation boundary."""

from dataclasses import replace

import pytest

from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.fixtures.oracles import motion_reference
from scripts.learning_lab.programs import families, programs, supports
from services.courses.learning.methods import MethodConflict, compile_methods


def test_disclosing_audio_and_unavailable_graph():
    ninth = programs()["physics-9"]
    materials = ninth["placements"]
    graph = materials["probe-prompt"]
    approved = supports(ninth)
    original = approved["probe-prompt"]
    materials["audio"] = dict(
        graph,
        format="audio",
        resource={**graph["resource"], "objectId": "spoken-solution"},
    )
    graph["alternatives"] = ["audio"]
    approved["probe-prompt"] = replace(original, available=False)
    # The editorial observation takes precedence over the manifest's empty assists.
    approved["audio"] = replace(original, discloses=frozenset(["F3"]))
    with pytest.raises(MethodConflict, match="probe.placements.audio: disclosure"):
        compile_methods(ninth, resources=approved, families=families())
    for unsupported in ("text", "animation"):
        materials[unsupported] = dict(
            graph,
            format=unsupported,
            resource={**graph["resource"], "objectId": unsupported},
            alternatives=[],
        )
        graph["alternatives"] = [unsupported]
        approved[unsupported] = replace(original, views=frozenset([unsupported]))
        with pytest.raises(
            MethodConflict, match="probe.placements.probe-prompt: missing_resource"
        ):
            compile_methods(ninth, resources=approved, families=families())


def test_same_interval_distinct_measurements():
    points = seed()["motion"]
    f2, f3 = map(motion_reference, [points["F2"], points["F3"]])
    assert list(f2["stops"]) == list(f3["stops"]) == [(1, 3)]
    assert f2["distance"] == 7
    assert f3["displacement"] == 0 and f3["velocities"][-1] == -1.5
    ninth = programs()["physics-9"]
    assert ninth["steps"]["compare"]["transitions"]["decline"] == "example"
    assert ninth["steps"]["example"]["variant"]["id"] == "return-graph"
    assert ninth["steps"]["probe"]["variant"]["id"] == "F3-graph"
