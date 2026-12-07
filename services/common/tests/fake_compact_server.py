"""Disposable deterministic model endpoint for network-level checkpoint tests."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        source = json.loads(request['messages'][1]['content'])
        forgotten = next((row for row in source if row['event']['data'].get('text') ==
                          'AC03_FORGOTTEN_SOURCE'), None)
        generated = next((row for row in source if row['event']['data'].get('stage') == 'generated'), None)
        chosen = forgotten or generated
        text = chosen['event']['data']['text'] if chosen else 'Пользователь начал разговор.'
        cited = chosen['seq'] if chosen else source[0]['seq']
        payload = {'choices': [{'message': {'content': json.dumps({'points': [
            {'text': text, 'seqs': [cited]}]}, ensure_ascii=False)}}]}
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


HTTPServer(('127.0.0.1', 19009), Handler).serve_forever()
