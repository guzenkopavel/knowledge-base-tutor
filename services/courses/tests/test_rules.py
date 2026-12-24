import json

import pytest

from services.courses.catalog import CONTRACTS, validate
from services.courses.rules import evaluate, next_activity


@pytest.fixture
def edition():
    return json.loads((CONTRACTS / "manifest.a1.json").read_text())


def test_acceptance(edition):
    assert validate(edition) == []
    fixture = next(
        (CONTRACTS.parents[1] / "KnowledgeBase/SDD").rglob(
            "*/persea-courses-core/inputs/a1-v1.json"
        ),
        None,
    )
    if not fixture:
        fixture = next(
            (CONTRACTS.parents[1] / "KnowledgeBase/SDD").rglob(
                "*persea-courses-core/inputs/a1-v1.json"
            )
        )
    controls = json.loads(fixture.read_text())
    for l, src in zip(edition["lessons"], controls["lessons"], strict=True):
        for a, s in zip(l["activities"], src["activities"], strict=True):
            assert a.items() >= s.items()
    tasks = {a["id"]: a for l in edition["lessons"] for a in l["activities"]}
    for case in controls["cases"]:
        if case.get("action") == "skip":
            continue  # no evaluation; server handles skip
        result = evaluate(
            tasks[case["activity"]],
            case["answer"],
            case.get("shownExample", False),
            edition["criteria"],
        )
        for k in ("criteria", "credit"):
            assert result[k] == case[k], case["id"]


def test_variations(edition):
    lesson = edition["lessons"][1]
    a, b = lesson["activities"]
    for phrase in (
        "I'd like two extra towels, please.",
        "Could you please bring me 2 towels?",
        "Excuse me, may I get two towels?",
    ):
        assert evaluate(a, phrase)["credit"] == a["goals"]
    for phrase in (
        "No two towels",
        "I'd like two towels or three pillows.",
        "I don't know",
    ):
        assert set(evaluate(a, phrase)["criteria"].values()) == {"insufficient"}
    assert next_activity(lesson, a["id"], {a["id"]}) == b
    assert next_activity(lesson, b["id"], {a["id"], b["id"]}) is None


def test_integrity(edition):
    assert validate(edition, revoked={"menu"})[0]["field"] == "$.lessons[0].source.id"
    assert validate(edition, {"text"})[0]["field"] == "$.requiredCapabilities"
    lesson = edition["lessons"][1]
    lesson["next"] = "cafe"
    lesson["activities"][1]["goals"] = ["missing"]
    assert {e["field"] for e in validate(edition)} == {
        "$.lessons[1].next",
        "$.lessons[1].activities[1].goals",
    }


def test_preview(edition):
    lesson = edition["lessons"][0]
    lesson["activities"][0]["cue"] = lesson["activities"][0]["example"]
    assert validate(edition)[0]["field"].endswith(".cue")


@pytest.mark.parametrize(
    "text", ["Cancel, please.", "Pause please.", "Please stop", "Отмени, пожалуйста."]
)
def test_polite_controls_are_never_submissions(text):
    from services.courses.interaction.voice import classify

    assert classify(text, {"conversation": False}, "request.v1") == "ignore"
