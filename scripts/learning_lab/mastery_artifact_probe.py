"""Run the import boundary against pinned, real Book Engine output functions.

Run with the DeepTutor venv and PYTHONPATH set to the workspace and pinned src.
No model, network or generated code is used.
"""
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from deeptutor.book.blocks import timeline
from deeptutor.book.blocks.quiz import QuizGenerator
from deeptutor.visualizers.builtin import core_visualizers

from services.courses.engine.deeptutor.artifacts import (
    ArtifactRejected,
    import_chart,
    import_quiz,
    import_timeline,
)


async def main():
    fixture = json.loads(Path(sys.argv[1]).read_text())
    source = fixture["sources"]["A-17@1"]
    events = [{"date": e["time"], "title": e["label"], "description": ""} for e in source["events"]]
    ctx = SimpleNamespace(block=SimpleNamespace(params={}),
                          chapter=SimpleNamespace(title="A-17", summary="Shared tablet"), language="en")
    with patch.object(timeline, "llm_json", AsyncMock(return_value={"events": events})):
        payload, _, _ = await timeline.TimelineGenerator()._generate(ctx)
    assert import_timeline(payload, source)[0] == source
    extra = [{"id": f"extra-{i}", "time": f"11:0{i}", "label": f"Extra {i}"} for i in range(4)]
    extended = {**source, "events": [*source["events"], *extra]}
    with patch.object(timeline, "llm_json", AsyncMock(return_value={"events": [*events, *[
            {"date": e["time"], "title": e["label"]} for e in extra]]})):
        truncated, _, _ = await timeline.TimelineGenerator()._generate(ctx)
    assert len(truncated["events"]) == 8
    try:
        import_timeline(truncated, extended)
    except ArtifactRejected as exc:
        assert str(exc) == "incomplete_timeline"
    else:
        raise AssertionError("truncated timeline accepted")
    quiz, = QuizGenerator._extract_questions({"results": [{"qa_pair": {
        "question_type": "written", "question": "Какой путь?", "correct_answer": "10 м", "explanation": "6 + 4"}}]})
    public, private = import_quiz(quiz)
    assert "correct_answer" not in public and private["correct_answer"] == "10 м"
    source = fixture["sources"]["F1@1"]
    chart = next(v for v in core_visualizers() if v.manifest.id == "chartjs")
    for values, accepted in (([0, 6, 6, 10], True), (source["x"], False)):
        ok, payload, _ = chart.validate_payload(json.dumps({"type": "line", "data": {
            "labels": source["t"], "datasets": [{"label": "Пройденный путь, м", "data": values}]}}))
        assert ok
        try:
            import_chart(payload, source)
        except ArtifactRejected:
            assert not accepted
        else:
            assert accepted
    print("Book timeline 5/9, quiz private key, Chart.js distance/coordinate: OK")


if __name__ == "__main__":
    asyncio.run(main())
