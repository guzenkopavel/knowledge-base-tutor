"""Disposable controllable embedding endpoint for a real Hindsight retain race."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import time

HOLD = Path('/tmp/companion-fence-hold')
STARTED = Path('/tmp/companion-fence-started')


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != '/__control/status':
            self.send_error(404)
            return
        data = json.dumps({'started': STARTED.exists()}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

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
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        items = body['input'] if isinstance(body['input'], list) else [body['input']]
        data = json.dumps({'object': 'list', 'model': 'test', 'data': [
            {'object': 'embedding', 'index': index, 'embedding': [0.01] * 384}
            for index, _ in enumerate(items)], 'usage': {'prompt_tokens': 1, 'total_tokens': 1}}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(('0.0.0.0', 19999), Handler).serve_forever()
