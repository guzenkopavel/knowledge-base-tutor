"""Disposable in-container proxy: lose one committed delegated-claim response."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import socket

import requests


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    dropped = os.environ.get('PROFILE_PROXY_DROP', '1') == '0'

    def log_message(self, *args):
        pass

    def forward(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() not in ('host', 'connection', 'content-length')}
        result = requests.request(self.command, 'http://user-profile:8000' + self.path,
                                  data=body, headers=headers, timeout=20, allow_redirects=False)
        if (self.command == 'POST' and self.path == '/v1/internal/users/u/delegated-claims'
                and result.status_code == 201 and not Handler.dropped):
            Handler.dropped = True
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        self.send_response(result.status_code)
        self.send_header('Content-Type', result.headers.get('Content-Type', 'application/json'))
        self.send_header('Content-Length', str(len(result.content)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.wfile.write(result.content)
        self.close_connection = True

    do_GET = forward
    do_POST = forward


ThreadingHTTPServer(('127.0.0.1', 19010), Handler).serve_forever()
