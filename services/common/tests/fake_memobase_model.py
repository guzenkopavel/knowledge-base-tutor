"""Controlled model responses for the disposable Compose Memobase check."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    calls = 0

    def do_POST(self):
        json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        Handler.calls += 1
        content = 'User plays viola.' if Handler.calls % 2 else '- hobby::music::plays viola'
        response = json.dumps({'id': 'test', 'object': 'chat.completion', 'created': 1, 'model': 'test',
            'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': content}}],
            'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15,
                      'prompt_tokens_details': {'cached_tokens': 0}}}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(('127.0.0.1', 19011), Handler).serve_forever()
