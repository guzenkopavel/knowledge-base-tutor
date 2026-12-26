"""Opt-in real Ollama response-loss check. Coordinate the local model slot first."""

import os

import pytest

from scripts.learning_lab.mastery_probe import synthetic_guard
from scripts.learning_lab.provider_fault import provider_fault
from services.courses import local_model
from services.courses.engine.deeptutor import mastery


@pytest.mark.skipif(os.getenv("COURSES_LIVE_PROVIDER_FAULT") != "1",
                    reason="Requires a coordinated local model slot and isolated DeepTutor")
def test_real_provider_lost_response_is_not_resubmitted(tmp_path, monkeypatch):
    monkeypatch.setenv("COURSES_LLM_PROVIDER", "ollama")
    with provider_fault() as (url, state):
        monkeypatch.setattr(local_model, "URL", url)
        adapter = mastery.MasteryAdapter(tmp_path, guard=synthetic_guard())
        binding = "synthetic-fault"
        topic = {"title": "Физика 6", "description": "Движение",
                 "objectives": [{"title": "Путь", "description": "Определить полный путь"}]}
        assert adapter.create(binding, topic)["status"] == "ready"
        before = state["forwarded"]
        state["armed"] = True
        args = {"command_id": "lost-response", "content": "Объясни, как найти полный путь."}
        try:
            first = adapter.turn(binding, **args)
            assert state["cut"] == 1
            assert state["forwarded"] == before + 1 and state["blocked"] == 0
            assert first["status"] in {"unknown", "failed", "requires_review", "rejected"}
            recovered = adapter.recover(binding, command_id=args["command_id"])
            replay = adapter.turn(binding, **args)
            assert recovered["status"] in {"unknown", "failed", "requires_review", "rejected"}
            assert replay["status"] == recovered["status"]
            assert state["forwarded"] == before + 1 and state["blocked"] == 0
            assert not recovered["state"].get("attempts")
        finally:
            mastery._close(str(tmp_path.resolve() / mastery._digest(binding)))
