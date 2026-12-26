"""Изолированная трасса §6.8. Модель сценарная, MCP и DeepTutor реальные.

PYTHONPATH=. .venv/bin/python -B KnowledgeBase/discovery/experiments/persea-deeptutor-scoped-tools.py
Только синтетический объект. В рабочий профиль Courses этот опыт не подключается.
"""
import json
import os
import runpy
import secrets
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

previous = runpy.run_path(str(Path(__file__).with_name("persea-deeptutor-tools.py")))
probe = previous["probe"]
runtime = previous["runtime"]

SERVER = """
import json
import urllib.request
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("persea")
def invoke(operation, args):
    request = urllib.request.Request(URL, data=json.dumps({"operation": operation, "args": args}).encode(),
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.read().decode()
    except Exception:
        return '{"status":"denied"}'

@mcp.tool()
def lesson_options(goal: str) -> str:
    '''Find allowed lesson objects for a presentation goal.'''
    return invoke("options", {"goal": goal})

@mcp.tool()
def lesson_present(contextVersion: str, key: str, sourceId: str, revision: int, operation: str) -> str:
    '''Queue an allowed operation on a versioned lesson object.'''
    return invoke("present", {"contextVersion": contextVersion, "key": key, "sourceId": sourceId,
                              "revision": revision, "operation": operation})

@mcp.tool()
def lesson_observe(operationId: str) -> str:
    '''Read the delivery state of a lesson operation.'''
    return invoke("observe", {"operationId": operationId})

mcp.run(transport="stdio")
"""


@contextmanager
def broker():
    # The token maps to server-held scope, never to a model-supplied owner.
    token, key, operation_id = (secrets.token_urlsafe(32) for _ in range(3))
    state = {"scope": ("actor", "enrollment", "generation", "action", "turn"),
             "current": True, "expires": time.monotonic() + 120,
             "key": key, "operation": operation_id, "issued": False, "queued": False, "audit": []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            status, reply = 403, {"status": "denied"}
            try:
                length = int(self.headers.get("Content-Length", "0"))
                valid = (self.path == "/lesson" and self.headers.get("Authorization") == "Bearer " + token
                         and state["current"] and time.monotonic() < state["expires"]
                         and 0 < length <= 4096)
                if valid:
                    request = json.loads(self.rfile.read(length))
                    operation, args = request["operation"], request["args"]
                    if operation == "options" and args == {"goal": "compare"}:
                        state["issued"] = True
                        reply = {"status": "available", "contextVersion": "v1", "key": key,
                                 "sourceId": "F1", "revision": 1, "operations": ["compare"]}
                    elif operation == "present" and state["issued"] and args == {
                        "contextVersion": "v1", "key": key, "sourceId": "F1", "revision": 1,
                        "operation": "compare"
                    }:
                        state["queued"] = True
                        reply = {"status": "queued", "operationId": operation_id}
                    elif operation == "observe" and state["queued"] and args == {"operationId": operation_id}:
                        reply = {"status": "queued", "operationId": operation_id}
                    if reply["status"] != "denied":
                        status = 200
            except (ValueError, KeyError, TypeError):
                pass
            state["audit"].append((status, reply["status"]))
            body = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/lesson", token, state
        finally:
            server.shutdown()


def run():
    root = Path(os.environ.get("COURSES_DEEPTUTOR_ROOT", Path.home() / ".local/share/persea-deeptutor"))
    with TemporaryDirectory() as tmp, broker() as (url, token, state):
        home = Path(tmp)
        config = home / "data/user/settings/mcp.json"
        config.parent.mkdir(parents=True)
        # Private temporary configuration for this isolated stdio process.
        code = f"URL = {url!r}\nTOKEN = {token!r}\n" + SERVER
        server_script = home / "scoped_server.py"
        server_script.write_text(code)
        server_script.chmod(0o600)
        config.write_text(json.dumps({"servers": {"persea": {
            "command": str(root / "venv/bin/python"), "args": ["-B", str(server_script)],
            "enabled_tools": ["lesson_options", "lesson_present", "lesson_observe"],
        }}}))
        config.chmod(0o600)
        with (
            patch.object(runtime, "gateway", probe["scripted_gateway"]),
            runtime.runtime(home) as (api, port, server, _),
        ):
            ask, progress, _ = probe["conversation"](api, port, server, probe["COURSE"])
            names = ["mcp_persea_lesson_options", "mcp_persea_lesson_present", "mcp_persea_lesson_observe"]
            dispatched = []
            def route(request, tools):
                if request["messages"][-1].get("role") != "tool" or server.planned:
                    return
                if names[0] in tools and not state["issued"]:
                    dispatched.append(names[0])
                    server.planned = (names[0], {"goal": "compare"})
                elif state["issued"] and not state["queued"] and (names[1] in tools or "call_tool" in tools):
                    args = {"contextVersion": "v1", "key": state["key"], "sourceId": "F1",
                            "revision": 1, "operation": "compare"}
                    server.planned = ((names[1], args) if names[1] in tools else
                                      ("call_tool", {"name": names[1], "arguments": args}))
                    dispatched.append(server.planned[0])
                elif state["queued"] and len(state["audit"]) == 2 and names[2] in tools:
                    dispatched.append(names[2])
                    server.planned = (names[2], {"operationId": state["operation"]})
            server.on_tool_request = route
            server.planned = ("load_tools", {"names": names})
            events = ask("Сравни доступные представления.", mcp=["deployment:persea"])
            assert any(e["type"] == "tool_result" for e in events)
            assert state["issued"] and state["queued"] and state["audit"][-1] == (200, "queued"), (
                state["issued"], state["queued"], state["audit"], [e["type"] for e in events])
            args = {"contextVersion": "v1", "key": state["key"], "sourceId": "F1",
                    "revision": 1, "operation": "compare"}
            def loaded_call(name, arguments):
                before = len(state["audit"])
                scheduled = False
                def dispatch(request, tools):
                    nonlocal scheduled
                    if not scheduled and request["messages"][-1].get("role") == "tool" and name in tools:
                        scheduled = True
                        server.planned = (name, arguments)
                server.on_tool_request = dispatch
                server.planned = ("load_tools", {"names": names})
                ask("Проверь доступ.", mcp=["deployment:persea"])
                assert scheduled and len(state["audit"]) == before + 1
                server.on_tool_request = None
            loaded_call(names[1], {**args, "sourceId": "other"})
            assert state["audit"][-1] == (403, "denied")
            state["expires"] = time.monotonic() - 1
            loaded_call(names[2], {"operationId": state["operation"]})
            assert state["audit"][-1] == (403, "denied")
            assert not progress().get("pending_question") and not progress()["quiz_attempts"]
            print("MCP:", " → ".join(dispatched), "; foreign source and expired grant denied")
            print("No learner attempts; presentation remains queued without client receipt")

if __name__ == "__main__":
    run()
