"""Courses and Library consume the same pinned references; no DB or network."""
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

CONTRACTS = Path(__file__).parent


def load(name):
    return json.loads((CONTRACTS / name).read_text(encoding="utf-8"))


V2 = Draft202012Validator(load("manifest.v2.schema.json"))
V1 = Draft202012Validator(load("manifest.schema.json"))


@pytest.mark.parametrize("subject", ["physics", "appsec"])
def test_manifest_versions_and_library_resolution(subject):
    V2.check_schema(V2.schema)
    manifest = load(f"examples/manifest.v2.{subject}.json")
    V2.validate(manifest)
    assert not V1.is_valid(manifest)
    original = load("manifest.a1.json")
    V1.validate(original)
    assert not V2.is_valid(original)

    library = load("../knowledge-contracts/openapi.json")
    resolve = Draft202012Validator({
        "components": library["components"], "$ref": "#/components/schemas/Resolve"
    })
    for item in manifest["placements"].values():
        resolve.validate({
            "role": item["role"], "purpose": item["purpose"], "format": item["format"],
            "refs": [item["knowledge"], item["resource"]],
        })

    engine = load("engine.command.v2.json")
    modes = engine["$defs"]["Attempt"]["properties"]["mode"]["enum"]
    assert set(modes) == set(V2.schema["$defs"]["step"]["properties"]["mode"]["enum"])


@pytest.mark.parametrize(("path", "value"), [
    ("schemaVersion", "1"),
    ("profile.revision", 0),
    ("steps.watch.type", "request.v1"),
    ("steps.watch.type", "appsec.v1"),
    ("steps.probe.view", "table"),
    ("steps.probe.help", "solution"),
    ("steps.probe.mode", "unknown"),
    ("steps.probe.method.revision", "latest"),
    ("steps.probe.variant.revision", 0),
    ("steps.probe.maxRepeats", -1),
    ("steps.watch.transitions.pause", "@finish"),
    ("steps.watch.placements", ["scene", "scene"]),
    ("steps.probe.answer", "hidden"),
    ("criteria.stop.solution", "hidden"),
    ("placements.scene.resource.revision", 2**53),
    ("placements.scene.resource.fragmentId", ""),
    ("placements.scene.resource.url", "https://example.invalid/private"),
    ("placements.reading.purpose", "display"),
    ("placements.reading.text", "unauthorized copy"),
    ("placements.trial.purpose", "evaluate"),
    ("placements.trial.assists", ["stop", "stop"]),
    ("goals.observe.criteria", []),
])
def test_refuse_incompatible_publication_input(path, value):
    manifest = load("examples/manifest.v2.physics.json")
    target = manifest
    *parents, key = path.split(".")
    for name in parents:
        target = target[name]
    target[key] = value
    assert not V2.is_valid(manifest), path


@pytest.mark.parametrize("path", [
    "goals.observe.requirement.revision", "criteria.stop.criterion.revision",
    "placements.scene.knowledge.revision", "placements.scene.resource.revision",
    "steps.probe.transitions.difficulty", "steps.watch.maxRepeats",
])
def test_refuse_missing_versions_or_limits(path):
    manifest = load("examples/manifest.v2.physics.json")
    target = manifest
    *parents, key = path.split(".")
    for name in parents:
        target = target[name]
    del target[key]
    assert not V2.is_valid(manifest), path
