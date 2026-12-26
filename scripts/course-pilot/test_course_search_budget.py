"""Loopback-only regression for the pilot's one-shot semantic read budget."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import Lock, Thread
from time import monotonic, sleep

import pytest

from matrix_lifecycle import Lifecycle, Matrix3Lifecycle, course_search_timeout
from services.memory.course_read import Search, read_pair, recall
from coordinator import GlobalStop


def test_pilot_budget_by_campaign():
    assert course_search_timeout("matrix2") == "2"
    assert course_search_timeout("matrix3") == "2.5"
    with pytest.raises(GlobalStop, match="Unknown matrix campaign"):
        course_search_timeout("unknown")


@pytest.mark.parametrize("lifecycle,expected", [(Lifecycle, "2"), (Matrix3Lifecycle, "2.5")])
@pytest.mark.parametrize("arm", ["A", "D"])
def test_stage_environment_shares_budget(tmp_path, lifecycle, expected, arm):
    salt = tmp_path / "trace-salt"
    salt.write_text("synthetic")
    salt.chmod(0o600)
    obj = lifecycle.__new__(lifecycle)
    obj.base, obj.router = Path(tmp_path).resolve(), Path(tmp_path) / "unused"
    obj.verified, obj.block, obj.owner = True, 0, "synthetic"
    obj.approval, obj.voice_secret = "synthetic", "synthetic"
    env = obj.stage_environment(arm, 0, 0)
    assert env["COURSE_SEARCH_TIMEOUT"] == expected
    assert env["COURSES_CONTEXT_TIMEOUT"] == "15"


def test_one_shot_recall_with_bounded_pilot_budget(monkeypatch):
    # The slow case represents 2.136 s upstream plus 45 ms of local work.
    delays = {"old": 2.181, "new": 2.181, "over": 2.8,
              "short": .02, "deadline": 1, "missing": 0}
    calls, lock = Counter(), Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            query = data["query"]
            with lock:
                calls[query] += 1
            if (self.path != "/v1/default/banks/test/memories/recall"
                    or data != {"query": query, "max_tokens": 1500}
                    or query not in delays):
                self.send_error(400)
                return
            sleep(delays[query])
            try:
                self.send_response(404 if query == "missing" else 200)
                self.end_headers()
                self.wfile.write(json.dumps({"results": [{"document_id": "source"}]}).encode())
            except (BrokenPipeError, ConnectionResetError):
                pass

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = False
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = "http://127.0.0.1:" + str(server.server_port)

    def search(query, timeout, budget=15):
        return Search(root, "test", query, monotonic() + budget, float(timeout))

    try:
        old, new = course_search_timeout("matrix2"), course_search_timeout("matrix3")
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(recall, search(query, timeout))
                    for query, timeout in (("old", old), ("new", new), ("over", new))]
            assert [job.result() for job in jobs] == [
                (set(), "unavailable"), ({"source"}, "ready"), (set(), "unavailable")]
        assert recall(search("short", new)) == ({"source"}, "ready")
        assert recall(search("missing", new)) == (set(), "unavailable")
        started = monotonic()
        assert read_pair(search("deadline", new, .4), lambda: "profile", True) == (
            "profile", set(), "unavailable")
        assert monotonic() - started < .85
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    assert calls == Counter({key: 1 for key in delays})
