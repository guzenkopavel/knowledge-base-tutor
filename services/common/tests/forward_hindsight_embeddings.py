"""Disposable relay to the local MiniLM embedding server, not a model stub."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import time
from urllib.request import Request, urlopen


HOLD = Path('/tmp/companion-fence-hold')
STARTED = Path('/tmp/companion-fence-started')


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/__control/status':
            self.send_error(404)
            return
        payload = json.dumps({'started': STARTED.exists()}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if self.path in ('/__control/hold', '/__control/release'):
            if self.path.endswith('hold'):
                STARTED.unlink(missing_ok=True)
                HOLD.touch()
            else:
                HOLD.unlink(missing_ok=True)
            self.send_response(204)
            self.end_headers()
            return
        if HOLD.exists():
            STARTED.touch()
            until = time.monotonic() + 90
            while HOLD.exists() and time.monotonic() < until:
                time.sleep(.05)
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
