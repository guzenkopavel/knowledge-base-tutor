"""Loopback-only Docker Desktop relay for the isolated Hindsight pilot."""

import json
import os
import secrets
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
from dotenv import dotenv_values

from services.courses.pilot_billing import memory_receipt, metered, preflight

if (
    os.getenv("COURSES_TTS_PILOT") != "synthetic"
    or os.getenv("COURSES_TTS_ISOLATED") != "1"
):
    raise RuntimeError("Synthetic pilot only")
folder = Path(os.environ["COURSES_TTS_DIRECTORY"])
access = (folder / "memory/proxy").read_text().strip()
upstream = dotenv_values(os.environ["COURSES_ROUTER_ENV"])["OPENROUTER_API_KEY"]
if not upstream or len(access) < 32:
    raise RuntimeError("Missing credentials")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if not secrets.compare_digest(
            self.headers.get("Authorization", "").encode(),
            ("Bearer " + access).encode(),
        ):
            return self.send_error(403)
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if not 0 < size <= 262144:
                return self.send_error(413)
            slot = str(uuid.uuid4())
            body = json.loads(self.rfile.read(size))
            if self.path == "/v1/chat/completions":
                if body.get("stream"):
                    return self.send_error(400)
                body = metered(body, "memory", slot=slot)
            elif self.path == "/v1/embeddings":
                inputs = body.get("input")
                if isinstance(inputs, str):
                    inputs = [inputs]
                if (
                    not isinstance(inputs, list)
                    or not 1 <= len(inputs) <= 64
                    or not all(isinstance(x, str) for x in inputs)
                ):
                    return self.send_error(400)
                body = {
                    "input": inputs,
                    "model": "openai/text-embedding-3-small",
                    "provider": {
                        "allow_fallbacks": False,
                        "max_price": {"prompt": 0.02},
                    },
                }
                preflight(body, "memory", slot=slot)
            else:
                return self.send_error(404)
            # Reuse TLS connections only. Standalone requests never inherit
            # cookies or auth headers stored by the client on another turn.
            request = httpx.Request(
                "POST",
                "https://openrouter.ai/api" + self.path,
                json=body,
                headers={"Authorization": "Bearer " + upstream},
            )
            started = time.monotonic()
            response = transport.send(request)
            print(
                "upstream_ms",
                self.path,
                round((time.monotonic() - started) * 1000),
                flush=True,
            )
            if not response.is_success:
                print("upstream", self.path, response.status_code, flush=True)
                return self.send_error(502)
            usage = response.json().get("usage") or {}
            cost = usage.get("cost")
            print(
                "usage",
                self.path,
                cost if type(cost) in (int, float) else "unknown",
                flush=True,
            )
            try:
                memory_receipt(slot, cost)
            except (OSError, ValueError):
                # A failed receipt leaves the full hold. Never repeat an
                # upstream request just because local accounting failed.
                print("receipt unavailable", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response.content)))
            self.end_headers()
            self.wfile.write(response.content)
        except (TypeError, KeyError, ValueError, OSError, httpx.HTTPError):
            self.send_error(503)


with (
    httpx.Client(
        trust_env=False,
        follow_redirects=False,
        timeout=90,
        limits=httpx.Limits(
            max_connections=32, max_keepalive_connections=8, keepalive_expiry=60
        ),
    ) as transport,
    ThreadingHTTPServer(("127.0.0.1", 19640), Handler) as server,
):
    server.serve_forever()
