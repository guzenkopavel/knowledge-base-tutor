"""Локальная проба DeepTutor 37d9d984 и предметной модели из рабочего дерева.

Используется Python окружения DeepTutor. Команда приведена в разделе «Проверки» плана.
Сетевых обращений, генерации кода, показа в Web и оценки учеников здесь нет.
"""

import asyncio
import json
import os
import sys
from fractions import Fraction
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


def frame(points, time):
    """Независимый расчёт пары (координата, путь) в выбранный момент."""
    path = 0
    for (t0, x0), (t1, x1) in pairwise(zip(points["t"], points["x"], strict=True)):
        if t0 <= time <= t1:
            shift = Fraction(time - t0, t1 - t0) * (x1 - x0)
            return x0 + shift, path + abs(shift)
        path += abs(x1 - x0)
    raise ValueError("time outside the sample")


def examples(fixture):
    from services.courses.learning.motion import model

    assert fixture["format"] == "persea.lesson-tools.example/1"
    case, ruler, plot = fixture["examples"]
    for scene in (case, ruler, plot):
        assert scene["source"] in fixture["sources"]
        tools = {t["id"] for t in scene["tools"]}
        assert len(tools) == len(scene["tools"])
        inputs = {t["id"] for t in scene["tools"] if t.get("input")}
        for link in scene["links"]:
            assert link["from"].split(".")[0] in tools
            assert link["to"].split(".")[0] in tools - inputs
        assert {s.split(".")[0] for s in scene["submission"]} == inputs
    assert case["requires"] == "accepted-training"
    history = fixture["sources"][case["source"]]["events"]
    assert [e["time"] for e in history if e["id"] == case["selection"]["event"]] == [
        "09:10"
    ]
    assert ruler["source"] == plot["source"] == "F1@1"
    assert ruler["generatedExample"]["id"] == "G6@1"
    assert plot["generatedExample"]["id"] == "G9@1"
    samples = [
        (fixture["sources"]["F1@1"], (2, 4), 10, 2, -2, Fraction(5, 3)),
        (ruler["generatedExample"], (1, 4), 7, 1, Fraction(-3, 2), Fraction(7, 6)),
        (plot["generatedExample"], (2, 3), 14, -6, Fraction(-5, 2), 2),
    ]
    for points, stop, distance, displacement, signed, speed in samples:
        assert points["units"] == ["s", "m"]
        report = model(points)
        assert report["stop"] == [stop]
        assert report["distance"] == distance and report["displacement"] == displacement
        assert report["velocity"][-1] == signed and report["mean-speed"] == speed
    print("F1, G6, G9 | references, intervals, paths, displacement and speed OK")
    f1, g6, g9 = (row[0] for row in samples)
    assert frame(f1, ruler["selection"]["time"]) == (6, 6)
    assert frame(f1, plot["selection"]["time"]) == (4, 8)
    assert frame(g6, 4) == (5, 4) and frame(g6, 6) == (2, 7)
    assert [end - start for start, end in pairwise(g9["t"])] == [2, 1, 4]
    assert frame(g9, 5) == (1, 9)
    print("G6 | 4 s → x=5, s=4 | G9 | 5 s → x=1, s=9 | widths 2:1:4")
    try:
        model({**g6, "t": [0, 1, 1, 6]})
    except ValueError:
        print("G6 | repeated time rejected")
    else:
        raise AssertionError("expected invalid times to fail")


async def book(fixture):
    from deeptutor.book.blocks import timeline
    from deeptutor.book.blocks.quiz import QuizGenerator

    case = fixture["sources"]["A-17@1"]["events"]
    events = [{"id": e["id"], "date": e["time"], "title": e["label"]} for e in case]
    ctx = SimpleNamespace(
        block=SimpleNamespace(params={}),
        chapter=SimpleNamespace(title="A-17", summary="Shared tablet"),
        language="en",
    )
    # The second input deliberately exceeds the requested 4–8 events.
    extra = [{"date": f"09:{m}", "title": "Observation"} for m in (21, 22, 23, 24)]
    for raw in (events, [*events[:-1], *extra, events[-1]]):
        mock = AsyncMock(return_value={"events": raw})
        with patch.object(timeline, "llm_json", mock):
            payload, _, _ = await timeline.TimelineGenerator()._generate(ctx)
        actual = payload["events"]
        assert len(actual) == min(8, len(raw))
        assert all("id" not in e for e in actual)
        assert [e["date"] for e in actual] == [e["date"] for e in raw[:8]]
        print(
            f"Book timeline | {len(raw)} → {len(actual)}, no event ids, last {actual[-1]['date']}"
        )
    item = {"question": "Какой путь?", "correct_answer": "10 м", "explanation": "6 + 4"}
    (quiz,) = QuizGenerator._extract_questions({"results": [{"qa_pair": item}]})
    assert all(quiz[key] == value for key, value in item.items())
    print("Book quiz | raw item retains correct_answer and explanation")


def charts(fixture):
    from deeptutor.visualizers.builtin import core_visualizers

    chart = next(v for v in core_visualizers() if v.manifest.id == "chartjs")
    points = fixture["sources"]["F1@1"]
    for series in ([0, 6, 6, 10], points["x"]):
        payload = {
            "type": "line",
            "data": {
                "labels": points["t"],
                "datasets": [{"label": "Пройденный путь, м", "data": series}],
            },
        }
        ok, result, _ = chart.validate_payload(json.dumps(payload))
        assert ok and result["data"]["datasets"][0]["data"] == series
        print(f"Chart.js | distance {series} accepted by format validator")
    assert points["x"] == [0, 6, 6, 2]


if __name__ == "__main__":
    fixture = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    with (
        TemporaryDirectory() as tmp,
        patch.dict(os.environ, {"DEEPTUTOR_HOME": tmp, "HOME": tmp}),
    ):
        examples(fixture)
        asyncio.run(book(fixture))
        charts(fixture)
