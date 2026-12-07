"""Forward real HTTP requests and drop one selected committed response in tests."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket
from threading import Thread

import requests


@contextmanager
def drop_first_response(upstream, path, status):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        dropped = []

        def log_message(self, *args):
            pass

        def forward(self):
            body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            headers = {k: v for k, v in self.headers.items()
                       if k.lower() not in ('host', 'connection', 'content-length')}
            response = requests.request(self.command, upstream + self.path, headers=headers,
                                        data=body, timeout=20, allow_redirects=False)
            if self.command == 'POST' and self.path == path and response.status_code == status and not Handler.dropped:
                Handler.dropped.append(response.status_code)
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            self.send_response(response.status_code)
            self.send_header('Content-Type', response.headers.get('Content-Type', 'application/json'))
            self.send_header('Content-Length', str(len(response.content)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(response.content)
            self.close_connection = True

        do_GET = forward
        do_POST = forward

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:' + str(server.server_port), Handler.dropped
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
