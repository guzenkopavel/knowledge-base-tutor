"""Shared examples are input data, also read by the TypeScript package."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator
from openapi_spec_validator import validate

ROOT = Path(__file__).resolve().parents[3] / "packages/courses-contracts"


def test_contract():
    api = json.loads((ROOT / "openapi.json").read_text())
    validate(api)
    # These Learning examples are checked against their own contracts separately.
    learning_examples = {"learning.v2.json", "manifest.v2.physics.json", "manifest.v2.appsec.json"}
    examples = [
        path for path in (ROOT / "examples").glob("*.json")
        if path.name not in learning_examples
    ]
    assert examples
    for path in examples:
        data = json.loads(path.read_text())
        assert isinstance(data, dict)
        from services.courses.contracts import check

        check(
            {"confirmed": "Operation", "unknown": "Operation"}.get(
                path.stem, path.stem.title()
            ),
            data,
        )
        assert (
            not {"nativeId", "generation", "subject", "tenant", "credential"}
            & data.keys()
        )
    for schema in api["components"]["schemas"].values():
        Draft202012Validator.check_schema(schema)
