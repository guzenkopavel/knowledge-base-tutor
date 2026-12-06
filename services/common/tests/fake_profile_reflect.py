"""Deterministic Hindsight reflect transport for the disposable worker test."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

gate_lock = threading.Lock()
gate_armed = False
gate_entered = threading.Event()
gate_release = threading.Event()
quoted_proposals = 0


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/test/quoted-proposals':
            data = json.dumps({'count': quoted_proposals}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if self.path != '/test/held':
            self.send_error(404)
            return
        data = json.dumps({'held': gate_entered.is_set()}).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        global gate_armed, quoted_proposals
        if self.path in ('/test/hold', '/test/release'):
            with gate_lock:
                if self.path == '/test/hold':
                    gate_entered.clear()
                    gate_release.clear()
                    gate_armed = True
                else:
                    gate_release.set()
            self.send_response(204)
            self.end_headers()
            return
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        query = body['query']
        if 'Find possible user profile attributes' in query:
            with gate_lock:
                held = gate_armed
                gate_armed = False
            if held:
                gate_entered.set()
                if not gate_release.wait(90):
                    self.send_error(503)
                    return
            payload = json.loads(query.split('Input: ', 1)[1])
            with open('/tmp/fake-profile-reflect-paths', 'a', encoding='utf-8') as output:
                output.write('memobase\n' if 'hints' in payload else 'hindsight\n')
            proposals = [{'source': s['id'], 'field': 'music.instrument', 'value': 'альте',
                          'kind': 'stated_fact', 'evidence': s['text']}
                         for s in payload['sources'] if s['text'] == 'Я играю на альте']
            proposals.extend({'source': s['id'], 'field': 'music.instrument', 'value': 'альте',
                              'kind': 'hypothesis', 'evidence': s['text']}
                             for s in payload['sources'] if s['text'] == 'Я много репетирую на альте')
            for source in payload['sources']:
                if source['text'] == 'Цитата «Я играю на альте»':
                    # Deliberately wrong even if the verifier would approve it.
                    proposals.extend({'source': source['id'], 'field': 'music.instrument',
                                      'value': 'альте', 'kind': kind, 'evidence': source['text']}
                                     for kind in ('stated_fact', 'hypothesis'))
                    quoted_proposals += 1
            value = {'proposals': proposals}
        else:
            payload = json.loads(query.split('Input: ', 1)[1])
            value = {'approved': list(range(len(payload['proposals'])))}
        data = json.dumps({'text': json.dumps(value, ensure_ascii=False)}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


ThreadingHTTPServer(('0.0.0.0', 19012), Handler).serve_forever()
