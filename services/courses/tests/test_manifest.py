import json

from jsonschema import Draft202012Validator

from services.courses.catalog import CONTRACTS, SCHEMA, validate_schema


def test_edition_schema():
    Draft202012Validator.check_schema(SCHEMA)
    edition = json.loads((CONTRACTS / "manifest.a1.json").read_text())
    assert not validate_schema(edition)
    edition["lessons"][0]["activities"][0]["role"] = "test-forbidden"
    errors = validate_schema(edition)
    assert errors[0]["field"] == "$.lessons[0].activities[0]"
    assert "test-forbidden" not in str(errors)


def test_alternative_solution_leak():
    from services.courses.catalog import validate
    from services.courses.contracts import CONTRACTS

    m = json.loads((CONTRACTS / "manifest.a1.json").read_text())
    m["lessons"][0]["activities"][0]["explanation"] = (
        "Например, Could I get a cup of tea, please?"
    )
    assert any("explanation" in e["field"] for e in validate(m))
