import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

from services.courses.engine import Command, Result, Snapshot

CONTRACTS = Path(__file__).resolve().parents[3] / "packages/courses-contracts"


@pytest.mark.parametrize("model", [Command, Result, Snapshot])
def test_engine_contract(model):
    samples = json.loads((CONTRACTS / "engine.examples.json").read_text())
    schema = json.loads(
        (CONTRACTS / f"engine.{model.__name__.lower()}.json").read_text()
    )
    assert model.model_json_schema() == schema
    example = samples[model.__name__]
    jsonschema.validate(example, schema)
    current = model.model_validate(example)
    assert current == model.model_validate(dict(example, optionalAddition=True))
    with pytest.raises(ValidationError):
        model.model_validate(
            dict(
                example, **{("schemaVersion" if model is Snapshot else "version"): "2"}
            )
        )
    if model is Command:
        with pytest.raises(ValidationError):
            Command.model_validate(dict(example, action="arbitraryCall"))
        assert "attemptId" not in repr(current)


@pytest.mark.parametrize(
    ("stage", "paused"),
    [
        ("in_lesson", True),
        ("in_lesson", False),
        ("between_lessons", False),
        ("completed", False),
    ],
)
def test_lossless_snapshot(stage, paused):
    data = json.loads((CONTRACTS / "engine.examples.json").read_text())["Snapshot"]
    data.update(stage=stage, paused=paused)
    if stage != "in_lesson":
        data.update(
            current=None,
            nextActivityId="hotel.towels" if stage == "between_lessons" else None,
        )
    assert (
        Snapshot.model_validate_json(
            Snapshot.model_validate(data).model_dump_json()
        ).model_dump()
        == data
    )
