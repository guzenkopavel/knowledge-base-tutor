"""Deterministic test-only OpenAI-compatible embeddings inside Hindsight container."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        inputs = body['input'] if isinstance(body['input'], list) else [body['input']]
        result = json.dumps({'object': 'list', 'model': 'test', 'data': [
            {'object': 'embedding', 'index': i, 'embedding': [0.01] * 384} for i, _ in enumerate(inputs)],
            'usage': {'prompt_tokens': 1, 'total_tokens': 1}}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(result)))
        self.end_headers()
        self.wfile.write(result)
    def log_message(self, *args):
        pass

ThreadingHTTPServer(('127.0.0.1', 19999), Handler).serve_forever()
