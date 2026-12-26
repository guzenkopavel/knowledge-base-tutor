"""Offline-only embedding stub for the isolated dry2 Hindsight plumbing test."""
import hashlib
import json
import math
import os
import secrets
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if os.getenv("COURSES_LATENCY_DRY") != "1" or os.getenv("COURSES_LATENCY_DRY_DIR") != "dry2":
    raise RuntimeError("Offline dry2 only")
container = os.getenv("COURSES_PROBE_CONTAINER") == "1"
token = (os.environ["PROBE_TOKEN"] if container else
         (Path(os.environ["COURSES_TTS_DIRECTORY"]) / "memory/proxy").read_text().strip())
if len(token) < 32:
    raise RuntimeError("Missing synthetic probe token")


def embedding(text):
    vector = [0.0] * 1536
    for word in re.findall(r"\w+", text.casefold()):
        digest = hashlib.sha256(word.encode()).digest()
        vector[int.from_bytes(digest[:4], "big") % len(vector)] += 1.0
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [v / norm for v in vector]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if not secrets.compare_digest(self.headers.get("Authorization", ""), "Bearer " + token):
            return self.send_error(403)
        if self.path == "/v1/chat/completions":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1048576:
                    return self.send_error(413)
                json.loads(self.rfile.read(size))
                # A valid empty extraction keeps the rehearsal deterministic.
                content = json.dumps({"facts":[]})
                body = json.dumps({"id":"synthetic","object":"chat.completion","model":"offline-dry2",
                    "choices":[{"index":0,"message":{"role":"assistant","content":content},"finish_reason":"stop"}],
                    "usage":{"prompt_tokens":1,"completion_tokens":1,"total_tokens":2}}).encode()
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            except (ValueError,TypeError):
                return self.send_error(400)
        if self.path != "/v1/embeddings":
            return self.send_error(503)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 262144:
                return self.send_error(413)
            inputs = json.loads(self.rfile.read(size))["input"]
            if isinstance(inputs, str):
                inputs = [inputs]
            if not isinstance(inputs, list) or not 1 <= len(inputs) <= 64 or not all(isinstance(x, str) for x in inputs):
                return self.send_error(400)
            body = json.dumps({"object": "list", "model": "offline-dry2",
                "data": [{"object": "embedding", "index": i, "embedding": embedding(t)}
                         for i, t in enumerate(inputs)],
                "usage": {"prompt_tokens": 1, "total_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (KeyError, ValueError, TypeError):
            self.send_error(400)


ThreadingHTTPServer(("0.0.0.0" if container else "127.0.0.1", 19940), Handler).serve_forever()
