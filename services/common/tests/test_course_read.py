"""Controlled races. No external requests or sleeps on the critical path."""
from threading import Event, get_ident
from time import monotonic

import pytest
from services.common.course_timing import trace
from services.memory import course_read as read


def search(timeout=10):
    return read.Search("http://127.0.0.1:1", "private-bank", "private-question",
                       monotonic() + timeout, .42)


def test_profile_and_search_overlap_without_connection_transfer(monkeypatch, capsys):
    owner = get_ident()
    running, captured = Event(), Event()
    monkeypatch.setenv("COURSES_TIMINGS", "1")

    def lookup(client, bank, text):
        assert get_ident() != owner
        running.set()
        assert captured.wait(5)
        return ["evidence"]

    def profile():
        assert get_ident() == owner and running.wait(5)
        captured.set()
        return "profile"

    monkeypatch.setattr(read.Hindsight, "recall_document_ids", lookup)
    with trace("memory", "a" * 32):
        assert read.read_pair(search(), profile, True) == ("profile", {"evidence"}, "ready")
    output = capsys.readouterr().out
    assert "private" not in output and "evidence" not in output
    assert output.count("a" * 32) == 3


def test_no_duplicate_on_timeout_or_profile_failure(monkeypatch):
    running, release = Event(), Event()
    calls = []
    owner = get_ident()

    def lookup(client, bank, text):
        calls.append(get_ident())
        if get_ident() != owner:
            running.set()
            assert release.wait(10)
        return []

    def stale():
        assert running.wait(5)
        raise ValueError("revoked")

    monkeypatch.setattr(read.Hindsight, "recall_document_ids", lookup)
    try:
        with pytest.raises(ValueError, match="revoked"):
            read.read_pair(search(), stale, True)
        running.clear()
        assert read.read_pair(search(.4), lambda: running.wait(5), True) == (True, set(), "unavailable")
        # Both attempts still occupy their workers. Third read is synchronous.
        assert read.read_pair(search(), lambda: 3, True) == (3, set(), "empty")
        assert len(calls) == 3 and calls[-1] == owner
    finally:
        release.set()
        for _ in range(2):
            assert read._capacity.acquire(timeout=5)
        for _ in range(2):
            read._capacity.release()


def test_serial_capture_failure_never_starts_recall(monkeypatch):
    monkeypatch.setattr(read.Hindsight, "recall_document_ids", lambda *_: pytest.fail("unexpected search"))
    assert read.read_pair(None, lambda: None, True) == (None, set(), "disabled")
    with pytest.raises(ZeroDivisionError):
        read.read_pair(search(), lambda: 1 / 0, False)


def test_profile_deadline_applies_to_late_response_and_next_page(monkeypatch):
    from services.memory import profile_projection_client as profile

    clock = [0.0]
    monkeypatch.setattr(profile, "monotonic", lambda: clock[0])
    monkeypatch.setenv("USER_PROFILE_API_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("MEMORY_PROFILE_ROUTES_FILE", "unused")
    monkeypatch.setattr(profile, "read_routes", lambda _: {("app", "tenant"): "token"})
    calls = []

    def late(*args, **kwargs):
        timeout = kwargs["timeout"]
        calls.append(timeout)
        assert timeout.total == 1.0 and timeout.connect_timeout == 1.0
        clock[0] = 1.1
        return object()

    with pytest.raises(profile.ProfileUnavailable):
        profile._request(("app", "tenant", "user"), {}, post=late, deadline=1)
    assert len(calls) == 1
    clock[0] = 0
    pages = []

    def page(scope, body, *, deadline):
        pages.append(deadline)
        clock[0] = 1.1
        return {"profile_snapshot": "s", "profile_version": 1, "dictionary_revision": 1,
                "features": [{"view_id": "v"}], "next_cursor": "next"}, None

    monkeypatch.setattr(profile, "_request", page)
    with pytest.raises(profile.ProfileUnavailable):
        profile.fetch(("app", "tenant", "user"), (0, 0, 0), {}, deadline=1)
    assert pages == [1]
