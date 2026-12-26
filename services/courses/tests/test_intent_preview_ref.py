"""Intent list reads check current access without loading source titles."""

from types import SimpleNamespace

from services.courses.contracts import Failure
from services.courses.learning import intents


def test_preview_ref_checks_access_without_resolving_titles(monkeypatch):
    calls = []
    actor = SimpleNamespace()
    monkeypatch.setattr(intents, "_preview", lambda *_: (
        {}, {"version": 3}, {}, {}, "ready", "fingerprint"))
    monkeypatch.setattr(intents, "_source_titles", lambda *_: (_ for _ in ()).throw(
        AssertionError("The list must not resolve source titles")))
    monkeypatch.setattr(intents, "check_preview_access", lambda a, p: calls.append((a, p)))
    assert intents.preview_ref(None, actor, "intent", "preview") == {
        "id": "preview", "version": 3, "digest": "fingerprint", "status": "ready"}
    assert calls == [(actor, "preview")]

    def revoked(*_):
        raise Failure(403, "action_denied")

    monkeypatch.setattr(intents, "check_preview_access", revoked)
    assert intents.preview_ref(None, actor, "intent", "preview")["status"] == "incomplete"
