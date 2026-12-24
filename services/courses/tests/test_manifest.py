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


def test_reject_partial_answer_in_material():
    from services.courses.catalog import validate

    for field in ("explanation", "cue", "prompt", "source"):
        m = json.loads((CONTRACTS / "manifest.a1.json").read_text())
        hotel = m["lessons"][1]
        if field == "source":
            hotel["source"]["text"] = "two towels"
        else:
            hotel["activities"][0][field] = "Скажи two towels"
        assert validate(m), field


def test_vocabulary_cannot_single_out_a_solution():
    from services.courses.catalog import validate

    m = json.loads((CONTRACTS / "manifest.a1.json").read_text())
    for wording in (
        "Say tea, not water or coffee.",
        "Tea: tea, water and coffee.",
        "Drinks: tea, tea, water, coffee.",
    ):
        m["lessons"][0]["source"]["text"] = wording
        assert any(e["field"].endswith(".source.text") for e in validate(m))


def test_request_policy_applies_to_new_edition_and_renamed_goals():
    from services.courses.catalog import validate
    from services.courses.rules import evaluate
    from services.courses.rules.feedback import render_feedback

    m = json.loads((CONTRACTS / "manifest.a1.json").read_text())
    m.update(course="other", edition="2")
    for group in ["criteria", "goals"]:
        m[group]["renamed"] = m[group].pop("polite-request")
    for lesson in m["lessons"]:
        for task in lesson["activities"]:
            task["goals"][task["goals"].index("polite-request")] = "renamed"
    assert not validate(m)
    a = m["lessons"][0]["activities"][0]
    verdict = evaluate(a, a["example"], False, m["criteria"])
    assert verdict["credit"] == ["renamed"]
    parts = render_feedback(
        m,
        {
            "state": "confirmed",
            "activity": a["id"],
            "result": dict(verdict, assistance="none"),
        },
        [],
        None,
        "ru",
    )
    assert parts[0]["kind"] == "achievement"
    for text in ("Use 'Could I get' here", "Use two"):
        m["lessons"][1]["activities"][0]["explanation"] = text
        assert validate(m)
