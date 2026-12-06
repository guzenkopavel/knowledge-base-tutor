"""Disposable, deterministic streaming provider for the Compose acceptance run."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event

calls=0
release=Event()
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/release':
            release.set()
        body=json.dumps({'calls':calls}).encode()
        self.send_response(200); self.send_header('Content-Length',str(len(body))); self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        global calls
        calls+=1
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(200); self.send_header('Content-Type','text/event-stream')
        self.send_header('Connection','close'); self.end_headers()
        def emit(content,finish=None):
            chunk={'object':'chat.completion.chunk','choices':[{'index':0,'delta':{'content':content},'finish_reason':finish}]}
            self.wfile.write(b'data: '+json.dumps(chunk).encode()+b'\n\n'); self.wfile.flush()
        try:
            if body['messages'][-1]['content']=='pause': release.clear()
            emit('first')
            if body['messages'][-1]['content']=='truncate': return
            if body['messages'][-1]['content']=='duplicate-delta':
                self.wfile.write(b'data: {"object":"chat.completion.chunk","choices":[{"index":0,'
                    b'"delta":{"tool_calls":[{"id":"unexpected-tool"}]},'
                    b'"delta":{"content":"apparently-safe"},"finish_reason":null}]}\n\n')
                self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()
                return
            if body['messages'][-1]['content']=='pause':
                if not release.wait(15): return
            emit('second'); emit('', 'stop')
            self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError):
            pass
    def log_message(self,*_args): pass

ThreadingHTTPServer(('127.0.0.1',19011),Handler).serve_forever()
