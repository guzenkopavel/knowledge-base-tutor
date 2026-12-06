"""Disposable relay to the local MiniLM embedding server, not a model stub."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from urllib.request import Request, urlopen


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        request = Request(os.environ['TEST_EMBEDDING_URL'], data=body, method='POST', headers={
            'Content-Type': 'application/json',
            'Authorization': 'Bearer ' + os.environ['TEST_EMBEDDING_TOKEN']})
        with urlopen(request, timeout=45) as response:
            payload = response.read()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(('0.0.0.0', 19999), Handler).serve_forever()
