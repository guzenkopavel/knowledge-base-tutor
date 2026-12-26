"""Read projection checks are shared only within a fenced response."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from services.courses.contracts import Failure
from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.learning import mastery_guard as guard


def test_repeated_reads_are_deduplicated_and_revocation_fences(monkeypatch):
    actor = SimpleNamespace(owner=("app", "tenant", "learner"), revision=1)
    calls = []

    def check(_actor, placements):
        calls.append(set(placements))
        if len(calls) == 2:
            raise GuardDenied("source_unavailable")

    monkeypatch.setattr(guard, "_check_placements_uncached", check)
    monkeypatch.setattr(guard, "connect", lambda: nullcontext(None))
    monkeypatch.setattr(guard, "authorize", lambda *_: actor)
    monkeypatch.setattr(guard, "require", lambda *_: None)
    grants = [{"placement": {"resource": "one"}}]
    with pytest.raises(Failure), guard.read_scope():
        guard._check_grants(actor, grants)
        guard._check_grants(actor, grants)
        guard._check_placements(actor, {"other-key": grants[0]["placement"]})
    assert len(calls) == 2 and calls[0] == calls[1]
    # A subsequent request checks again.
    guard._check_grants(actor, grants)
    assert len(calls) == 3


def test_distinct_actors_and_revisions_never_share_checks(monkeypatch):
    first = SimpleNamespace(owner=("app", "tenant", "learner"), revision=1)
    second = SimpleNamespace(owner=("app", "tenant", "learner"), revision=2)
    third = SimpleNamespace(owner=("app", "tenant", "other"), revision=1)
    calls = []
    monkeypatch.setattr(guard, "_check_placements_uncached",
        lambda actor, placements: calls.append((actor.owner, actor.revision)))
    monkeypatch.setattr(guard, "connect", lambda: nullcontext(None))
    monkeypatch.setattr(guard, "authorize", lambda *_: first)
    monkeypatch.setattr(guard, "require", lambda *_: None)
    with guard.read_scope():
        for actor in (first, first, second, third):
            guard._check_placements(actor, {"p": {"resource": "one"}})
    assert len(calls) == 6  # Three initial checks and three fresh fences.


@pytest.mark.parametrize("change", ["action_version", "generation", "status", "snapshot", "frozen"])
def test_projection_rejects_changed_binding(monkeypatch, change):
    actor = SimpleNamespace(owner=("app", "tenant", "learner"), revision=1)
    enrollment = {"id": "e", "version": 1, "stage": "mastery", "state": {}, "frozen": False,
                  "generation": 1}
    binding = {"id": "b", "generation": 1, "action_version": 1, "status": "ready",
               "public_state": {}, "snapshot": {}}
    monkeypatch.setattr(guard, "connect", lambda: nullcontext(None))
    monkeypatch.setattr(guard, "authorize", lambda *_: actor)
    monkeypatch.setattr(guard, "require", lambda *_: None)
    monkeypatch.setattr(guard.work, "owner", lambda *a, **k: enrollment)
    monkeypatch.setattr(guard.work, "one", lambda *_: binding)
    with pytest.raises(Failure, match="version_conflict"), guard.read_scope():
        guard.watch_binding(actor, "e")
        if change == "frozen":
            enrollment["frozen"] = True
        else:
            binding[change] = {"changed": True} if change == "snapshot" else "changed"


def test_review_projection_never_requests_speech(monkeypatch):
    from services.courses.learning import http, voice_mastery

    actor = SimpleNamespace(grants={"learn"})
    request = SimpleNamespace(path_params={"id": "e"}, cookies={},
                              app=SimpleNamespace(state=SimpleNamespace()))
    monkeypatch.setattr(http, "connect", lambda: nullcontext(None))
    monkeypatch.setattr(http, "resolve", lambda *_: actor)
    monkeypatch.setattr(http, "require", lambda *_: None)
    monkeypatch.setattr(http.release, "pilot", lambda *_: None)
    monkeypatch.setattr(guard, "watch_binding", lambda *_: None)
    monkeypatch.setattr(http.mastery, "read_public", lambda *_: {"status": "requires_review", "messages": []})
    monkeypatch.setattr(voice_mastery, "speeches", lambda *_: pytest.fail("hidden speech requested"))
    result = http.dispatch(request, "mastery", {})
    assert result["speeches"] == []
