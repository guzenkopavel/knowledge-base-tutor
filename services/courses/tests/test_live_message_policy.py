"""Policy before release. No live provider or real subject in these checks."""

import json

import pytest

from ..contracts import Failure
from ..interaction import messages
from ..rules.feedback import scene_instruction


def test_scope_instruction():
    from .client import fixture

    manifest = fixture()
    assert "barista" in scene_instruction(manifest, "cafe", "Cafe")
    assert "receptionist" in scene_instruction(manifest, "hotel", "Hotel")
    assert "receptionist" in scene_instruction(
        dict(manifest, edition="2"), "hotel", "Custom"
    )


@pytest.mark.parametrize("ambiguous_again", [False, True])
def test_changed_promise_precedes_release(monkeypatch, ambiguous_again):
    # A negated count is not authoritative even when an affirmative count also appears.
    mixed = "Дам два примера после урока, а не один."
    agreed = "После урока дам два примера о погоде."
    policies = []

    class Provider:
        def post(self, *args, **options):
            policies.append(options["json"]["messages"][0]["content"])
            return self

        def raise_for_status(self):
            pass

        def json(self):
            answer = mixed if len(policies) == 1 or ambiguous_again else agreed
            content = json.dumps({"kind": "promise", "text": answer})
            return {"choices": [{"message": {"content": content}}]}

    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic")
    monkeypatch.setenv("OPENROUTER_LLM_MODEL", "deepseek/synthetic")
    monkeypatch.setattr(messages, "_post", lambda *a, **kw: Provider().post(*a, **kw))
    args = ("Дай два примера вместо одного", None, {}, {}, False)
    if ambiguous_again:
        with pytest.raises(Failure):
            messages.generate(*args)
    else:
        assert messages.generate(*args) == (agreed, None)
    assert len(policies) == 2 and policies[1] != policies[0]


@pytest.mark.parametrize("unsafe_again", [False, True])
def test_active_role_discards_disclosing_draft(monkeypatch, unsafe_again):
    calls = []
    unsafe = "Can I have tea, please?"
    safe = "Welcome to the cafe."

    class Provider:
        def post(self, *args, **options):
            calls.append(options["json"])
            return self

        def raise_for_status(self):
            pass

        def json(self):
            text = unsafe if len(calls) == 1 or unsafe_again else safe
            content = json.dumps({"kind": "reply", "text": text})
            return {"choices": [{"message": {"content": content}}]}

    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic")
    monkeypatch.setenv("OPENROUTER_LLM_MODEL", "deepseek/synthetic")
    monkeypatch.setattr(messages, "_post", lambda *a, **kw: Provider().post(*a, **kw))
    answer, unit = messages.generate("Welcome me", "barista", {}, {}, True)
    assert len(calls) == 2 and unsafe not in json.dumps(calls)
    assert unit is None
    if unsafe_again:
        assert "подсказку" in answer and unsafe not in answer
    else:
        assert answer == safe


@pytest.mark.parametrize("duplicate_again", [True, False])
def test_explicit_new_example_rejects_repeated_draft(monkeypatch, duplicate_again):
    from unittest.mock import Mock

    old = "It is raining."
    new = "The sun is shining."
    packet = {
        "commitments": [
            {
                "current": True,
                "promised": 2,
                "fulfilled": 1,
                "id": "p",
                "text": "Weather",
            }
        ],
        "history": [{"role": "agent", "text": old}],
    }
    provider = Mock()

    def response(text):
        return {
            "choices": [
                {"message": {"content": json.dumps({"kind": "example", "text": text})}}
            ]
        }

    provider.post.return_value.json.side_effect = [
        response(old),
        response(old if duplicate_again else new),
    ]
    monkeypatch.setenv("COURSES_LIVE_DIALOGUE", "1")
    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic")
    monkeypatch.setenv("OPENROUTER_LLM_MODEL", "deepseek/synthetic")
    monkeypatch.setattr(messages, "_post", provider.post)
    args = ("Дай другой пример.", None, {}, packet, False)
    if duplicate_again:
        with pytest.raises(Failure):
            messages.generate(*args)
    else:
        assert messages.generate(*args) == (new, messages.digest(["p", 2]))
    assert provider.post.call_count == 2


def test_retry_rechecks_authority_before_disclosing(monkeypatch):
    from unittest.mock import Mock

    provider = Mock()
    provider.post.return_value.json.return_value = {
        "choices": [{"message": {"content": json.dumps({
            "kind": "promise", "text": "Дам два примера, а не один."
        })}}]
    }
    checks = []

    def authorize():
        checks.append(True)
        if len(checks) == 2:
            raise Failure(412, "stale_version")

    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic")
    monkeypatch.setenv("OPENROUTER_LLM_MODEL", "deepseek/synthetic")
    monkeypatch.setattr(messages, "_post", provider.post)
    with pytest.raises(Failure) as error:
        messages.generate("Дай примеры", None, {}, {}, False, authorize=authorize)
    assert error.value.status == 412
    assert len(checks) == 2 and provider.post.call_count == 1


def test_provider_cookies_never_cross_requests_or_retries(monkeypatch):
    import httpx

    seen = []

    def transport(request):
        seen.append((dict(request.headers), json.loads(request.content)))
        text = "Дам два примера, а не один." if len(seen) == 1 else "Дам два примера о погоде."
        content = json.dumps({"kind": "promise", "text": text})
        return httpx.Response(200, headers={"set-cookie": "tracking=private; Path=/"},
                              json={"choices": [{"message": {"content": content}}]})

    monkeypatch.delenv("COURSES_ROUTER_ENV", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-a")
    monkeypatch.setenv("OPENROUTER_LLM_MODEL", "deepseek/synthetic")
    with httpx.Client(transport=httpx.MockTransport(transport)) as client:
        monkeypatch.setattr(messages, "_router", lambda: client)
        messages.generate("Первый", None, {}, {}, False)
        monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-b")
        messages.generate("Второй", None, {}, {}, False)
    assert len(seen) == 3
    assert [headers["authorization"] for headers, _ in seen] == [
        "Bearer synthetic-a", "Bearer synthetic-a", "Bearer synthetic-b"
    ]
    assert all("cookie" not in headers and "x-persea-pilot-trace" not in headers
               for headers, _ in seen)
    assert "Первый" not in json.dumps(seen[2][1], ensure_ascii=False)
