"""A1 synthetic provider policy. The real integration is exercised by the DT probe."""

import json

import httpx
import pytest

from .. import local_model
from ..contracts import Failure
from ..engine.deeptutor import runtime
from ..interaction import messages


@pytest.fixture()
def loopback(monkeypatch):
    monkeypatch.setenv("COURSES_LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OPENROUTER_API_KEY", "must-not-leave-process")
    monkeypatch.setenv("OPENROUTER_LLM_MODEL", "deepseek/example")
    monkeypatch.setenv("COURSES_ROUTER_ENV", "unused")
    for module in (runtime, messages):
        monkeypatch.setattr(
            module, "dotenv_values", lambda *_: pytest.fail("read paid credentials")
        )


def test_strict_provider(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic")
    monkeypatch.setenv("OPENROUTER_LLM_MODEL", "deepseek/example")
    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    monkeypatch.delenv("COURSES_LLM_PROVIDER", raising=False)
    assert runtime.config() == ("synthetic", "deepseek/example")
    monkeypatch.setenv("COURSES_LLM_PROVIDER", "ollma")
    with pytest.raises(RuntimeError):
        runtime.config()
    with pytest.raises(Failure):
        messages.generate("Hi", None, {}, {}, False)


def test_local_gateway_no_paid_fallback(loopback, monkeypatch):
    calls = []

    def unavailable(method, endpoint, **opts):
        calls.append((method, endpoint, opts))
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(runtime.httpx, "stream", unavailable)
    with runtime.gateway() as (profile, _, _), pytest.raises(httpx.RemoteProtocolError):
        httpx.post(
            profile["base_url"] + "/chat/completions",
            headers={"Authorization": "Bearer " + profile["api_key"]},
            json={
                "model": local_model.MODEL,
                "messages": [{"role": "user", "content": "Hi"}],
            },
            trust_env=False,
        )
    [(method, endpoint, opts)] = calls
    assert method == "POST" and endpoint == local_model.URL
    assert opts["headers"] == {} and opts["trust_env"] is False


def test_local_dialogue_no_paid_fallback(loopback, monkeypatch):
    calls = []

    def unavailable(request):
        calls.append(request)
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(
        messages, "_router", lambda: pytest.fail("called paid endpoint")
    )
    with httpx.Client(transport=httpx.MockTransport(unavailable)) as client:
        monkeypatch.setattr(messages, "_loopback", lambda: client)
        with pytest.raises(Failure):
            messages.generate("Hi", None, {}, {}, False)
    [request] = calls
    assert str(request.url) == local_model.URL
    assert "authorization" not in request.headers
    assert json.loads(request.content)["model"] == local_model.MODEL


def test_model_creates_key_and_chooses_verdict():
    required = {
        "question": "New question",
        "knowledge_point_id": "a",
        "question_type": "open",
    }
    props = {k: {"type": "string"} for k in [*required, "expected_answer", "visual"]}
    fun = {"name": "mastery_quiz", "parameters": {"properties": props}}
    request = local_model.prepare(
        {"messages": [], "tools": [{"function": fun}]}, required
    )
    assert json.loads(request["messages"][-1]["content"]) == required
    assert set(fun["parameters"]["properties"]) == {*required, "expected_answer"}
    msg = [
        {
            "role": "system",
            "content": "Assess each actual learner answer against its question.",
        },
        {
            "role": "user",
            "content": json.dumps(
                [
                    {
                        "question_type": "open",
                        "question_id": "xyz",
                        "answer": "new answer",
                    }
                ]
            ),
        },
    ]
    result = local_model.prepare({"messages": msg}, {})
    verdict = result["response_format"]["json_schema"]["schema"]["properties"][
        "verdicts"
    ]["items"]["properties"]
    assert verdict["question_id"]["enum"] == ["xyz"]
    assert set(verdict["result"]["enum"]) == {
        "ungraded",
        "correct",
        "incorrect",
        "partial",
    }
    assert json.loads(result["messages"][1]["content"])[0]["answer"] == "new answer"
