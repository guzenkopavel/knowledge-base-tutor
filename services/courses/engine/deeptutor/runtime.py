"""Private, per-generation DeepTutor runtime for the local synthetic pilot only."""

import json
import os
import secrets
import socket
import subprocess
import threading
import time
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from dotenv import dotenv_values

from ... import local_model
from ...pilot_billing import metered


def timing(stage, start, operation=""):
    if os.getenv("COURSES_TIMINGS") == "1":
        from ...storage import digest

        print(
            "tutor_ms",
            digest(operation)[:16],
            stage,
            round((time.monotonic() - start) * 1000, 2),
            flush=True,
        )


def record_usage(raw, stream, operation):
    """Drop content and routing identifiers. Unknown cost remains unknown."""
    if os.getenv("COURSES_TIMINGS") != "1":
        return
    from ...storage import digest

    data = (
        (line[5:].strip() for line in raw.splitlines() if line.startswith(b"data:"))
        if stream
        else (raw,)
    )
    usage = {}
    for value in data:
        if value in (b"[DONE]", b""):
            continue
        parsed = json.loads(value)
        if parsed.get("usage"):
            usage = parsed["usage"]
    numbers = {
        k: v if type(v) in (float, int) else None
        for k in ("prompt_tokens", "completion_tokens", "cost")
        for v in [usage.get(k)]
    }
    print("tutor_usage", digest(operation)[:16], json.dumps(numbers), flush=True)


def config():
    if local_model.enabled():
        return "local", local_model.MODEL
    values = (
        dotenv_values(os.environ["COURSES_ROUTER_ENV"])
        if os.getenv("COURSES_ROUTER_ENV")
        else {}
    )
    key, model = (
        os.environ.get(k) or values.get(k)
        for k in ("OPENROUTER_API_KEY", "OPENROUTER_LLM_MODEL")
    )
    if not key or not model or not model.startswith("deepseek/"):
        raise RuntimeError("router_configuration")
    return key, model


def permitted(raw, stream, required):
    """Validate all requested tools before delivering any fragment to DeepTutor."""
    calls = {}
    lines = (
        (line[5:].strip() for line in raw.splitlines() if line.startswith(b"data:"))
        if stream
        else (raw,)
    )
    for line in lines:
        if not line or line == b"[DONE]":
            continue
        for choice in json.loads(line).get("choices", []):
            message = choice.get("delta") or choice.get("message") or {}
            if message.get("function_call"):
                return False
            for part in message.get("tool_calls") or []:
                if part.get("type", "function") != "function" or not required:
                    return False
                call = calls.setdefault(
                    (choice.get("index", 0), part.get("index", 0)),
                    {"name": "", "arguments": ""},
                )
                for field in call:
                    call[field] += part.get("function", {}).get(field) or ""
    if not calls:
        return True
    if len(calls) != 1:
        return False
    call = next(iter(calls.values()))
    args = json.loads(call["arguments"])
    return (
        call["name"] == "mastery_quiz"
        and not args.get("questions")
        and isinstance(args.get("expected_answer"), str)
        and bool(args["expected_answer"].strip())
        and all(args.get(k) == v for k, v in required.items())
    )


@contextmanager
def gateway():
    """Limit provider calls to the configured model. No upstream API key reaches the tutor."""
    key, model = config()
    local = model == local_model.MODEL
    access = secrets.token_urlsafe(32)
    audit = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if (
                not self.server.active
                or self.path != "/v1/chat/completions"
                or self.headers.get("authorization") != "Bearer " + access
            ):
                self.send_error(403)
                return
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if body.get("model") != model:
                self.send_error(400)
                return
            operation = self.server.operation
            started = time.monotonic()
            if os.getenv("COURSES_TUTOR_FAST") == "1":
                body["reasoning"] = {"enabled": False}
                body.pop("reasoning_effort", None)
            offered = [
                t
                for t in body.get("tools", [])
                if t.get("function", {}).get("name") == "mastery_quiz"
            ]
            if offered and self.server.allow_quiz:
                fun = offered[0]["function"]
                for name, value in self.server.required.items():
                    fun["parameters"]["properties"][name]["enum"] = [value]
                # The stock quiz builder rejects an empty expected_answer.
                # In the one-card flow it cannot be omitted as in a group quiz.
                params = fun["parameters"]
                params["required"] = sorted(
                    set(params.get("required", [])) | set(self.server.required) | {"expected_answer"}
                )
                params["properties"]["expected_answer"]["minLength"] = 1
                body["tools"] = offered
                body["tool_choice"] = {
                    "type": "function",
                    "function": {"name": "mastery_quiz"},
                }
            else:
                for k in ("tools", "tool_choice", "parallel_tool_calls"):
                    body.pop(k, None)
            audit.append([t["function"]["name"] for t in body.get("tools", [])])
            try:
                with httpx.stream(
                    "POST",
                    local_model.URL
                    if local
                    else "https://openrouter.ai/api/v1/chat/completions",
                    json=local_model.prepare(body, self.server.required)
                    if local
                    else metered(body, "grader"),
                    headers={} if local else {"Authorization": "Bearer " + key},
                    trust_env=False,
                    timeout=100,
                ) as resp:
                    raw = resp.read()
                    timing("provider", started, operation)
                    if not self.server.active or operation != self.server.operation:
                        self.send_error(403)
                        return
                    if not resp.is_success or not permitted(
                        raw,
                        body.get("stream"),
                        self.server.required if body.get("tools") else None,
                    ):
                        self.send_error(502)
                        return
                    record_usage(raw, body.get("stream"), operation)
                    self.send_response(resp.status_code)
                    self.send_header(
                        "Content-Type",
                        resp.headers.get("content-type", "application/json"),
                    )
                    self.end_headers()
                    self.wfile.write(raw)
            except (httpx.HTTPError, OSError, ValueError, TypeError, AttributeError):
                self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.operation = ""
    server.required = {}
    server.active = True
    server.allow_quiz = False
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    try:
        yield (
            {
                "id": "pilot",
                "name": "pilot",
                "binding": "openai",
                "base_url": f"http://127.0.0.1:{server.server_port}/v1",
                "api_key": access,
                "models": [{"id": "ds", "name": model, "model": model}],
            },
            server,
            audit,
        )
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def runtime(home: Path, lock_fd=-1, operation="", *, gateway_factory=None, suppress_setup_intro=False,
            sandboxed=False, source_root=None, lesson_mcp=False):
    started = time.monotonic()
    root = Path(
        os.environ.get(
            "COURSES_DEEPTUTOR_ROOT", Path.home() / ".local/share/persea-deeptutor"
        )
    )
    from .tool_gate import tool_gate
    with (gateway_factory or gateway)() as (profile, server, audit), \
            (tool_gate(server) if sandboxed else nullcontext(None)) as gate:
        timing("gateway", started, operation)
        home = home.resolve()
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        data = home / "data"
        for rel, value in {
            "system/modules.json": {"schema_version": 1, "enabled": {"memory": False}},
            "user/settings/model_catalog.json": {
                "version": 1,
                "connections": [],
                "services": {
                    "llm": {
                        "active_profile_id": "pilot",
                        "active_model_id": "ds",
                        "profiles": [profile],
                        "fallbacks": [],
                    }
                },
            },
        }.items():
            target = data / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(value))
        if suppress_setup_intro:
            # A private teaching workspace never exposes provider configuration to learners.
            interface = data / "user/settings/interface.json"
            settings = json.loads(interface.read_text()) if interface.exists() else {}
            settings["setup_intro_shown"] = True
            interface.parent.mkdir(parents=True, exist_ok=True)
            interface.write_text(json.dumps(settings))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            "HOME": str(home),
            "DEEPTUTOR_HOME": str(home),
            "PYTHONPATH": str(source_root or root / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
        }
        if gateway_factory is not None:
            # The private gateway buffers structured responses and enforces its
            # own deadline. Native's default 90s stream-idle timeout would retry
            # while that request is still running, leaving its reservation open.
            from .mastery_gateway import _LOCAL_MODEL_SECONDS
            env["DEEPTUTOR_STREAM_IDLE_TIMEOUT_SECONDS"] = str(_LOCAL_MODEL_SECONDS + 30)
        if gate:
            env["PERSEA_TOOL_GATE_URL"] = f"http://127.0.0.1:{gate[0]}/authorize"
            env["PERSEA_TOOL_GATE_TOKEN"] = gate[1]
        if lesson_mcp:
            if not gate or not sandboxed:
                raise RuntimeError("lesson_mcp_requires_sandbox")
            from .tool_gate import LESSON_MCP
            private = home / "lesson-mcp"
            private.mkdir(exist_ok=True, mode=0o700)
            script = private / "server.py"
            script.write_text(Path(__file__).with_name("lesson_mcp_server.py").read_text())
            script.chmod(0o600)
            ticket = private / "ticket.json"
            ticket.write_text(json.dumps({"url": f"http://127.0.0.1:{gate[0]}/lesson",
                                          "token": server.lesson_mcp_token}))
            ticket.chmod(0o600)
            config = data / "user/settings/mcp.json"
            config.parent.mkdir(parents=True, exist_ok=True)
            config.write_text(json.dumps({"servers": {"persea": {
                "command": str(root / "venv/bin/python"), "args": ["-B", str(script)],
                "enabled_tools": [name.removeprefix("mcp_persea_") for name in LESSON_MCP],
            }}}))
            config.chmod(0o600)
            env["PERSEA_LESSON_MCP"] = "1"
        argv = [
                str(root / "venv/bin/python"),
                str(Path(__file__).with_name("supervise.py").resolve()),
                str(lock_fd),
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ]
        if sandboxed:
            from .sandbox import command
            (home / "tmp").mkdir(exist_ok=True)
            env["TMPDIR"] = str(home / "tmp")
            argv = command(argv, home=home, root=root, source=source_root, server_port=port,
                           gateway_port=server.server_port, tool_port=gate[0] if gate else None,
                           script=Path(__file__).with_name("supervise.py").resolve())
        proc = subprocess.Popen(
            argv,
            pass_fds=(lock_fd,) if lock_fd >= 0 else (),
            stdin=subprocess.PIPE,
            cwd=home,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        server.child = proc
        timing("launch", started, operation)
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}/api/mastery-paths/",
                trust_env=False,
                timeout=15,
            ) as api:
                for _ in range(150):
                    if proc.poll() is not None:
                        raise RuntimeError("tutor_start_failed")
                    try:
                        api.get("topics").raise_for_status()
                        break
                    except httpx.ConnectError:
                        time.sleep(0.2)
                else:
                    raise TimeoutError("tutor_start_timeout")
                timing("http_ready", started, operation)
                yield api, port, server, audit
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            proc.stdin.close()
            target.unlink(missing_ok=True)
