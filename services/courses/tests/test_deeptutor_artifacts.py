"""Strict imports of Book Engine structures. No provider or browser needed."""
import json
from pathlib import Path

import pytest

from services.courses.engine.deeptutor.artifacts import (
    ArtifactRejected,
    import_chart,
    import_quiz,
    import_timeline,
)

FIXTURE = Path(__file__).resolve().parents[3] / "KnowledgeBase/SDD/changes/persea-learning-core/inputs/lesson-tools.v1.json"


def test_timeline_requires_all_source_events_and_exact_identity():
    source = json.loads(FIXTURE.read_text())["sources"]["A-17@1"]
    events = [{"date": e["time"], "title": e["label"], "description": "Описание"} for e in source["events"]]
    imported, report = import_timeline({"events": events}, source)
    assert imported == source
    assert report["matchedIds"] == [e["id"] for e in source["events"]]
    assert all("description" not in e for e in imported["events"])
    for wrong in (events[:-1], events[::-1], [{**events[0], "title": "Другое событие"}, *events[1:]]):
        with pytest.raises(ArtifactRejected):
            import_timeline({"events": wrong}, source)
    extended = {**source, "events": [*source["events"], *[
        {"id": f"extra-{i}", "time": f"11:0{i}", "label": f"Событие {i}"} for i in range(4)]]}
    with pytest.raises(ArtifactRejected, match="incomplete_timeline"):
        import_timeline({"events": [*events, *[{"date": f"11:0{i}", "title": f"Событие {i}"} for i in range(3)]]}, extended)


def test_chart_verifies_quantity_units_and_independent_distance():
    source = json.loads(FIXTURE.read_text())["sources"]["F1@1"]
    chart = {"type": "line", "data": {"labels": source["t"], "datasets": [
        {"label": "Координата, м", "data": [0, 6, 6, 2]},
        {"label": "Пройденный путь, м", "data": [0, 6, 6, 10]}]}}
    imported, report = import_chart(chart, source)
    assert imported == source and report["quantities"] == ["position", "distance"]
    for label, data in (("Пройденный путь, м", [0, 6, 6, 2]), ("Координата, км", source["x"]),
                        ("Координата, м", [0, 6, 6, float("nan")])):
        with pytest.raises(ArtifactRejected):
            import_chart({"type": "line", "data": {"labels": source["t"],
                         "datasets": [{"label": label, "data": data}]}}, source)
    with pytest.raises(ArtifactRejected):
        import_chart(chart, {**source, "units": ["ms", "m"]})
    with pytest.raises(ArtifactRejected):
        import_chart("<html><script>bad()</script></html>", source)
    decimal_source = {"kind": "motion.linear", "units": ["s", "m"], "t": [0, 1, 2], "x": [0.1, 0.3, 0.1]}
    decimal_chart = {"type": "line", "data": {"labels": [0, 1, 2], "datasets": [
        {"label": "Пройденный путь, м", "data": [0, 0.2, 0.4]}]}}
    assert import_chart(decimal_chart, decimal_source)[0] == decimal_source


def test_quiz_separates_private_key_and_rejects_code_and_markup():
    item = {"question_type": "choice", "question": "Какой путь?", "options": {"A": "2 м", "B": "10 м"},
            "correct_answer": "B", "explanation": "6 + 4", "question_id": "native-id"}
    public, private = import_quiz(item)
    assert public == {"type": "choice", "question": "Какой путь?", "options": item["options"]}
    assert private == {"correct_answer": "B", "explanation": "6 + 4"}
    for patch in ({"question_type": "coding"}, {"question": "<script>bad()</script>"},
                  {"options": {"A": "`code`", "B": "10 м"}}, {"correct_answer": "C"}):
        with pytest.raises(ArtifactRejected):
            import_quiz({**item, **patch})
