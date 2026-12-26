"""Test-only loopback fault at the real local model response boundary."""

import json
import socket
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx

from services.courses import local_model


@contextmanager
def provider_fault():
    """Forward only the pinned local model. Once armed, drop one completed response.

    Further requests are rejected locally until disarmed by ending this context.
    No request bodies, credentials or model output are retained.
    """
    upstream = "http://127.0.0.1:19554/v1/chat/completions"
    lock = threading.Lock()
    state = {"armed": False, "forwarded": 0, "cut": 0, "blocked": 0, "inflight": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4 * 1024 * 1024:
                    raise ValueError
                body = json.loads(self.rfile.read(length))
                if body.get("model") != local_model.MODEL:
                    raise ValueError
            except (ValueError, TypeError, AttributeError):
                self.send_error(400)
                return
            with lock:
                blocked = state["cut"] > 0 or state["inflight"]
                if blocked:
                    state["blocked"] += 1
                else:
                    state["forwarded"] += 1
                    state["inflight"] = state["armed"]
            if blocked:
                self.send_error(503)
                return
            try:
                with httpx.Client(trust_env=False, follow_redirects=False, timeout=100) as client:
                    response = client.post(upstream, json=body)
                with lock:
                    cut = state["armed"] and response.is_success
                    if cut:
                        state["cut"] += 1
                if cut:
                    self.close_connection = True
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                    return
                self.send_response(response.status_code)
                self.send_header("Content-Type", response.headers.get("content-type", "application/json"))
                self.send_header("Content-Length", str(len(response.content)))
                self.end_headers()
                self.wfile.write(response.content)
            except (httpx.HTTPError, OSError):
                self.close_connection = True
            finally:
                with lock:
                    state["inflight"] = False

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1/chat/completions", state
        finally:
            server.shutdown()
            thread.join()
