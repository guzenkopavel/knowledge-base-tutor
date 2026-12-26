"""Test the pinned DeepTutor book and HTML format paths, without model access.

Run via persea-deeptutor-interactive.mjs. Inputs are fixed synthetic strings.
The Python side never executes the page or returns runnable code.
"""

import asyncio
import json
import os
import sys
from contextlib import chdir
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


async def inspect(cases):
    from deeptutor.agents.visualize import pipeline
    from deeptutor.book.blocks import interactive
    from deeptutor.services.llm import config
    from deeptutor.visualizers.builtin import core_visualizers

    renderer = next(p for p in core_visualizers() if p.manifest.id == "html")
    llm = SimpleNamespace(api_key="unused", base_url="", api_version="")
    analysis = SimpleNamespace(description="Test", chart_type="interactive")
    agent = SimpleNamespace(binding="openai", get_model=lambda: "synthetic")
    ctx = SimpleNamespace(
        block=SimpleNamespace(params={}),
        chapter=SimpleNamespace(title="Lesson", summary="", learning_objectives=[]),
        language="en",
    )
    generator = interactive.InteractiveGenerator()

    async def book(pages):
        fake = SimpleNamespace(
            run_analysis=AsyncMock(return_value=analysis),
            run_code_generation=AsyncMock(side_effect=pages),
            code_agent=agent,
        )
        with (
            patch.object(config, "get_llm_config", return_value=llm),
            patch.object(pipeline, "VisualizePipeline", return_value=fake),
        ):
            item, _, _ = await generator._generate(ctx)
        assert fake.run_analysis.await_count == 1
        assert item["code"]["content"] == pages[-1]
        return fake.run_code_generation.await_count

    for name, html in cases.items():
        assert await book([html]) == 1
        valid, _, _ = renderer.validate_payload(html)
        assert valid == (name != "static"), name
        print(f"{name} | Book interactive accepted | visualize html accepted={valid}")

    sample = cases["G6"]
    fragment = sample.split("</body>")[0]
    assert await book([fragment, sample]) == 2
    print("Book | truncated then complete → two generation calls")


if __name__ == "__main__":
    fixture = json.load(sys.stdin)
    with (
        TemporaryDirectory() as tmp,
        patch.dict(os.environ, {"DEEPTUTOR_HOME": tmp, "HOME": tmp}),
        chdir(tmp),
    ):
        asyncio.run(inspect(fixture))
