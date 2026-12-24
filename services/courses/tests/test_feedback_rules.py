import json

import pytest

from services.courses.contracts import CONTRACTS
from services.courses.rules import evaluate, request_intent, reveals_fragment
from services.courses.rules.feedback import render_feedback

manifest = json.loads((CONTRACTS / "manifest.a1.json").read_text())
fixture = next(
    (CONTRACTS.parents[1] / "KnowledgeBase/SDD").rglob(
        "*persea-courses-memory-voice/inputs/a1-v1.json"
    )
)
cases = {c["id"]: c for c in json.loads(fixture.read_text())["cases"]}
tasks = {t["id"]: t for lesson in manifest["lessons"] for t in lesson["activities"]}


def attempt(name):
    c = cases[name]
    helped = c.get("shownExample", False)
    skip = c.get("action") == "skip"
    result = (
        {"criteria": {}, "credit": []}
        if skip
        else evaluate(tasks[c["activity"]], c["answer"], helped)
    )
    assert result["criteria"] == c["criteria"] and result["credit"] == c["credit"]
    result["assistance"] = "example" if helped else "none"
    return {
        "result": result,
        "activity": c["activity"],
        "state": "skipped" if skip else "confirmed",
    }


@pytest.mark.parametrize(
    "name,expected",
    list(
        zip(
            cases,
            [
                "Напиток назван",
                "самостоятельно",
                "Сверь напиток",
                "С образцом",
                "самостоятельно",
                "Просьба вежливая. Сверь количество",
                "количество верны",
                "без оценки",
                "количество верны",
                "Количество верное. Как",
                "самостоятельно",
            ],
            strict=True,
        )
    ),
)
def test_verdict(name, expected):
    for lang in ["ru", "en"]:
        current = attempt(name)
        parts = render_feedback(manifest, current, [], "next", lang)
        text = " ".join(p["text"] for p in parts)
        assert text.count("?") <= 1 and text.count(".") + text.count("?") <= 2
        assert all(
            p["lang"] == lang and text[p["start"] : p["end"]] == p["text"]
            for p in parts
        )
        assert not any(reveals_fragment(t, text) for t in tasks.values())
        if lang == "ru":
            assert expected in text
        assert current == attempt(name)
        if name == "A08":
            assert [p["kind"] for p in parts] == ["completion"]


def test_retry_and_scope():
    for n in ("A01", "A03", "A06", "A10"):
        a = attempt(n)
        first = render_feedback(manifest, a, [], None, "ru")
        second = render_feedback(manifest, a, [a], None, "ru")
        assert first != second
        if n == "A06":
            assert [p["lang"] for p in second] == ["ru", "ru", "en"]
            assert second[-1]["text"] == "How many?"
    assert request_intent("T") == "clarify"
    assert all(
        p["kind"] != "next"
        for p in render_feedback(manifest, attempt("A04"), [], None, "ru")
    )
    assert render_feedback(
        dict(manifest, course="renamed", edition="2"), attempt("A02"), [], None, "ru"
    ) == render_feedback(manifest, attempt("A02"), [], None, "ru")
    with pytest.raises(ValueError):
        render_feedback(
            manifest, dict(attempt("A02"), state="submitted"), [], None, "ru"
        )
