from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
class Handler(BaseHTTPRequestHandler):
 def do_POST(self):
  body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
  if body.get('stream'):
   output=b'data: {"id":"test","object":"chat.completion.chunk","created":100,"model":"chat","choices":[{"index":0,"delta":{"content":"hello"},"finish_reason":null}]}\n\ndata: {"id":"test","object":"chat.completion.chunk","created":100,"model":"chat","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
   self.send_response(200);self.send_header('Content-Type','text/event-stream')
  else:
   output=json.dumps({'id':'test','object':'chat.completion','created':100,'model':'chat','choices':[{'index':0,'message':{'role':'assistant','content':'hello'},'finish_reason':'stop'}]}).encode()
   self.send_response(200);self.send_header('Content-Type','application/json')
  self.send_header('Content-Length',str(len(output)));self.end_headers();self.wfile.write(output)
 def log_message(self,*args): pass
ThreadingHTTPServer(('127.0.0.1',19011),Handler).serve_forever()
