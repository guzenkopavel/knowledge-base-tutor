import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest
from urllib.error import HTTPError
from types import SimpleNamespace

from services.memory.embeddings import Embeddings


class EmbeddingTransportTest(unittest.TestCase):
    def test_redirect_never_exposes_credentials_or_input(self):
        received = []
        class Target(BaseHTTPRequestHandler):
            def do_GET(self):
                received.append((self.headers.get('Authorization'), self.path))
                self.send_response(204); self.end_headers()
            do_POST = do_GET
            def log_message(self, *args): pass
        target = ThreadingHTTPServer(('127.0.0.1', 0), Target)
        class Redirect(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(int(self.path[1:]))
                self.send_header('Location', f'http://127.0.0.1:{target.server_port}/stolen')
                self.send_header('Content-Length', '0'); self.end_headers()
            def log_message(self, *args): pass
        redirect = ThreadingHTTPServer(('127.0.0.1', 0), Redirect)
        threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (target, redirect)]
        for thread in threads: thread.start()
        try:
            for status in (301, 302, 303, 307, 308):
                provider = Embeddings(f'http://127.0.0.1:{redirect.server_port}/{status}', 'private-key')
                for call in (lambda: provider.embed('private text', 'model', 3),
                             lambda: provider.embed_many(['private text'], 'model', 3)):
                    with self.assertRaises(HTTPError): call()
            self.assertEqual(received, [])
        finally:
            for server in (redirect, target): server.shutdown(); server.server_close()
            for thread in threads: thread.join()

    def test_staged_model_does_not_change_reading_model(self):
        from services.memory.embedding_worker import _config, _configs
        active={'enabled':True,'model_revision':'old','dimensions':3,
                'staged':{'model_revision':'new','dimensions':4}}
        self.assertEqual(_config({'embeddings':active}),('old',3))
        self.assertEqual(_configs({'embeddings':active}),(('old',3),('new',4)))
        for bad in (None, [], {'model_revision':'new','dimensions':True},
                    {'model_revision':'','dimensions':3}):
            self.assertEqual(_configs({'embeddings':active | {'staged':bad}}),(('old',3),))
        self.assertEqual(_configs({'embeddings':active | {'enabled':False}}),())

    def test_invalid_similarity_never_enables_semantic_candidates(self):
        from services.memory.vector_search import semantic_references
        for value in (True, -0.1, 1.1, float('nan'), '0.3', None):
            identity = SimpleNamespace(config={'embeddings': {'enabled': True, 'model_revision': 'model',
                                                                'dimensions': 3, 'min_similarity': value}})
            self.assertEqual(semantic_references(None, identity, 'session',
                                                {'query': 'вопрос', 'purpose': 'direct_answer'}), [])

    def test_request_and_reject_malformed_dimensions(self):
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append((self.path,self.headers.get('Authorization'),payload))
                vector=[1.,0.,0.] if payload['model']=='ok' else [1.]
                raw=json.dumps({'data':[{'embedding':vector}]}).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            def log_message(self,*args):
                pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            provider=Embeddings('http://127.0.0.1:'+str(server.server_port)+'/embeddings','test-key')
            self.assertEqual(provider.embed('тест','ok',3),[1.,0.,0.])
            self.assertEqual(requests[0],('/embeddings','Bearer test-key',
                                          {'model':'ok','input':'тест','dimensions':3}))
            with self.assertRaises(ValueError):
                provider.embed('тест','bad',3)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
