from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
import json
import hashlib
import hmac
from time import sleep

import pytest

from services.common.course_timing import alias, span, trace, wrap


def test_worker_uses_same_origin_and_only_trace_context(monkeypatch, capsys):
    monkeypatch.setenv("COURSES_TIMINGS", "1")
    private = ContextVar("private", default=None)
    with trace("memory", "a" * 32):
        token = private.set("secret")
        try:
            def worker():
                assert private.get() is None
                with span("recall"):
                    sleep(.01)
                raise ValueError("test")

            job = wrap(worker)
            with span("capture"), ThreadPoolExecutor(max_workers=1) as pool:
                with pytest.raises(ValueError):
                    pool.submit(job).result()
                # The worker's context is restored even after an exception.
                assert pool.submit(lambda: wrap(lambda: private.get())()).result() is None
            with span("join_search"):
                pass
        finally:
            private.reset(token)
    events = [json.loads(line.removeprefix("course_span "))
              for line in capsys.readouterr().out.splitlines()]
    assert [e["stage"] for e in events] == ["recall", "capture", "join_search"]
    assert all(e["service"] == "memory" and e["trace"] == "a" * 32 for e in events)
    assert events[0]["offset_us"] >= events[1]["offset_us"]
    assert events[0]["duration_us"] >= 5_000
    assert events[2]["offset_us"] >= events[0]["offset_us"] + events[0]["duration_us"]


def test_disabled_wrapper_does_not_emit(monkeypatch, capsys):
    monkeypatch.delenv("COURSES_TIMINGS", raising=False)
    with trace("memory"):
        wrap(lambda: span("recall"))()
    assert capsys.readouterr().out == ""


def test_alias_requires_pilot_and_salt(monkeypatch):
    monkeypatch.delenv("COURSE_PILOT_TRACE_SALT", raising=False)
    monkeypatch.setenv("COURSES_TIMINGS", "1")
    assert alias("call") is None
    monkeypatch.setenv("COURSE_PILOT_TRACE_SALT", "pilot-salt")
    assert alias("call") is None
    salt = "проверка" * 4
    monkeypatch.setenv("COURSE_PILOT_TRACE_SALT", salt)
    assert alias("call") == hmac.new(salt.encode(), b"call", hashlib.sha256).hexdigest()[:32]
    monkeypatch.setenv("COURSES_TIMINGS", "0")
    assert alias("call") is None
