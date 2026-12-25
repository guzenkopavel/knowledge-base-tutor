"""Use the same wire samples as the TypeScript consumer."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate

HERE = Path(__file__).parent
API = json.loads((HERE / "openapi.json").read_text())
EXAMPLES = json.loads((HERE / "examples.json").read_text())


def validator(name):
    return Draft202012Validator(
        {"components": API["components"], "$ref": f"#/components/schemas/{name}"},
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    )


def test_api():
    validate(API)
    assert API["security"] == [{"Bearer": []}]
    samples = {e["schema"] for e in EXAMPLES["valid"]}
    for path, methods in API["paths"].items():
        assert path.startswith("/v1/")
        for method, operation in methods.items():
            assert "security" not in operation
            assert operation["x-permission"].startswith("knowledge.")
            params = {p["$ref"].split("/")[-1] for p in operation["parameters"]}
            assert {"Tenant", "Subject"} <= params
            responses = operation["responses"]
            assert {"401", "403", "404", "422", "503"} <= responses.keys()
            for body in [*responses.values(), operation.get("requestBody")]:
                if body:
                    ref = body["content"]["application/json"]["schema"]["$ref"]
                    assert ref.split("/")[-1] in samples
            if method == "post" and operation["operationId"] not in (
                "search",
                "read",
                "resolve",
                "snapshot",
            ):
                assert "Key" in params and "409" in responses
    for param in ("Tenant", "Key", "Id", "After"):
        assert API["components"]["parameters"][param]["required"]


@pytest.mark.parametrize("sample", EXAMPLES["valid"], ids=lambda s: s["schema"])
def test_valid(sample):
    validator(sample["schema"]).validate(sample["value"])


@pytest.mark.parametrize("sample", EXAMPLES["invalid"], ids=lambda s: s["schema"])
def test_reject(sample):
    assert not validator(sample["schema"]).is_valid(sample["value"])


@pytest.mark.parametrize("example", ["physics", "appsec"])
def test_courses_placements(example):
    path = (
        HERE.parent / "courses-contracts" / "examples" / f"manifest.v2.{example}.json"
    )
    placements = json.loads(path.read_text())["placements"]
    assert placements
    for placement in placements.values():
        intent = {k: placement[k] for k in ("role", "format", "purpose")}
        validator("Read").validate({"ref": placement["resource"], **intent})
        validator("Ref").validate(placement["knowledge"])


def test_learner_delivery_rejects_grader_keys():
    for data in EXAMPLES["valid"]:
        if data["schema"] != "Delivery":
            continue
        value = data["value"]
        if value["kind"] == "evaluation":
            assert validator("Evaluation").is_valid(value)
            for name in ("Text", "LinkOnly", "Chunk"):
                assert not validator(name).is_valid(value)
        else:
            assert not validator("Delivery").is_valid({**value, "key": "secret"})
