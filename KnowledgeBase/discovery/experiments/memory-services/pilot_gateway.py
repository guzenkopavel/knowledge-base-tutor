# /// script
# requires-python = ">=3.13,<3.14"
# dependencies = ["fastembed==0.9.1"]
# ///
"""Loopback relay used to give both engines identical provider settings."""
import argparse
import hmac
import json
import os
import time
from uuid import uuid4
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from fastembed import TextEmbedding

MODEL = "google/gemini-3.5-flash"
ENCODER = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
UPSTREAM = "https://openrouter.ai/api/v1/chat/completions"


class Relay(BaseHTTPRequestHandler):
    def do_POST(self):
        authorization = self.headers.get("Authorization", "")
        if not hmac.compare_digest(authorization, self.server.authorization):
            return self.reply(403, {"error": {"message": "Unknown local credential"}})
        size = int(self.headers.get("Content-Length", 0))
        if not 0 < size <= 1_000_000:
            return self.reply(413, {"error": {"message": "Invalid request size"}})
        args = json.loads(self.rfile.read(size))
        if self.path.endswith("/embeddings"):
            texts = args["input"]
            with self.server.lock:
                vectors = list(self.server.encoder.embed([texts] if isinstance(texts, str) else texts))
            return self.reply(200, {"model": ENCODER, "object": "list", "data": [
                {"object": "embedding", "index": i, "embedding": v.tolist()} for i, v in enumerate(vectors)
            ], "usage": {"prompt_tokens": 0, "total_tokens": 0}})
        if not self.path.endswith("/chat/completions") or args.get("model") != MODEL:
            return self.reply(400, {"error": {"message": "Unsupported route or model"}})
        with self.server.lock:
            if self.server.remaining == 0:
                return self.reply(429, {"error": {"message": "Pilot request limit reached"}})
            self.server.remaining -= 1
        args.pop("stream_options", None)
        args.pop("max_completion_tokens", None)
        reasoning = args.get("reasoning") if os.environ.get("PILOT_PRESERVE_REASONING") == "1" else None
        if reasoning == {"enabled": False}:
            print("PILOT_REFLECT_REASONING_DISABLED", flush=True)
        args.update(temperature=0.2, reasoning=reasoning or {"effort": "minimal"}, stream=False,
                    max_tokens=self.server.max_output_tokens)
        request = Request(UPSTREAM, data=json.dumps(args).encode(), headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"],
        })
        call_id = uuid4().hex
        print(json.dumps({"event": "start", "time": time.time(), "call": call_id, "route": self.path}), flush=True)
        try:
            with urlopen(request, timeout=95) as response:
                result = json.load(response)
            print(json.dumps({"event": "response", "time": time.time(), "call": call_id,
                              "route": self.path, "usage": result.get("usage")}), flush=True)
            self.reply(200, result)
        except HTTPError as exc:
            self.reply(exc.code, {"error": {"message": f"OpenRouter HTTP {exc.code}"}})
        except OSError:
            self.reply(502, {"error": {"message": "OpenRouter unavailable"}})

    def reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--max-calls", type=int, default=16)
    args = parser.parse_args()
    if args.max_calls < 1:
        parser.error("max-calls must be positive")
    token = os.environ["PILOT_GATEWAY_TOKEN"]
    if not token or not os.environ["OPENROUTER_API_KEY"]:
        parser.error("Set both credentials in the environment")
    with ThreadingHTTPServer(("127.0.0.1", args.port), Relay) as server:
        server.authorization = "Bearer " + token
        server.encoder = TextEmbedding(ENCODER)
        server.remaining = args.max_calls
        server.max_output_tokens = 4096
        server.lock = Lock()
        server.serve_forever()
