import json
import socket
from concurrent.futures import ThreadPoolExecutor

import pytest

from ..pilot_billing import metered


def test_budget_only_sends_anonymous_size_after_isolation(monkeypatch, tmp_path):
    body = {
        "model": "deepseek/deepseek-v4.1-flash-1214",
        "messages": [{"content": "marker"}],
        "plugins": ["web"],
        "n": 3,
        "max_tokens": 7777,
    }
    monkeypatch.delenv("COURSES_TTS_ISOLATED", raising=False)
    assert metered(body, "grader") is body
    monkeypatch.setenv("COURSES_TTS_ISOLATED", "1")
    monkeypatch.setenv("COURSES_TTS_PILOT", "synthetic")
    monkeypatch.setenv("COURSES_TTS_DIRECTORY", str(tmp_path))
    with pytest.raises(ValueError):
        metered({"model": "other"}, "grader")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        # macOS Unix socket paths have a short fixed limit.
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("COURSES_TTS_DIRECTORY", ".")
        server.bind("control.sock")
        server.listen()
        server.settimeout(2)

        def accept(approved):
            with server.accept()[0] as client:
                data = json.loads(client.recv(512))
                client.sendall(json.dumps({"approved": approved}).encode() + b"\n")
            assert set(data) == {"route", "slot", "bytes"}
            assert data["route"] == "grader"

        with ThreadPoolExecutor() as pool:
            denied = pool.submit(accept, False)
            with pytest.raises(ValueError):
                metered(body, "grader")
            denied.result()
            accepted = pool.submit(accept, True)
            result = metered(body, "grader")
            accepted.result()
            assert result["messages"] == body["messages"]
            assert result["n"] == 1 and result["max_tokens"] == 4096
            assert not result["provider"]["allow_fallbacks"]
            assert "plugins" not in result


def test_memory_cost_keeps_slot_and_ignores_unknown_precision(monkeypatch):
    from .. import pilot_billing

    calls = []
    monkeypatch.setattr(pilot_billing, "_control", calls.append)
    for value in (None, "0", True, -1, 1e-10, float("nan")):
        pilot_billing.memory_receipt("abc", value)
    assert not calls
    pilot_billing.preflight({"input": "private"}, "memory", slot="abc")
    pilot_billing.memory_receipt("abc", 2e-8)
    assert calls == [
        {"route": "memory", "slot": "abc", "bytes": 20},
        {"route": "memory", "slot": "abc", "memoryNano": 20},
    ]
