"""Exercise the built control image with a real isolated database and fake model HTTP."""
import json
import os
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


@unittest.skipUnless(os.environ.get('TEST_PG_PORT') and os.environ.get('TEST_MEMOBASE_IMAGE'),
                     'requires disposable PostgreSQL and control image')
class MemobaseImageTest(unittest.TestCase):
    def test_control_image_extracts_through_isolated_process(self):
        command=['docker','exec','-e','MEMOBASE_CONTROL_DB_PASSWORD=test-control',
                 os.environ['TEST_PG_CONTAINER'],'sh','/tmp/provision-memobase-control.sh']
        result=subprocess.run(command,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        calls=[]
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                content='User plays viola.' if len(calls)==1 else '- hobby::music::plays viola'
                body=json.dumps({'id':'test','object':'chat.completion','created':1,'model':'test',
                    'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':content}}],
                    'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15,
                             'prompt_tokens_details':{'cached_tokens':0}}}).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self,*args): pass
        server=ThreadingHTTPServer(('0.0.0.0',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join,5)
        self.addCleanup(server.shutdown)
        source=[{'id':'s','text':'Я играю на альте','at':'2026-12-01T00:00:00+00:00'}]
        code=('import json,os; from services.memory.memobase_bridge import extract; '
              's=json.loads(os.environ["SOURCE"]); '
              'print(json.dumps(extract(s,python=os.environ["MEMOBASE_CONTROL_PYTHON"],'
              'pythonpath=os.environ["MEMOBASE_CONTROL_PYTHONPATH"],database_url=os.environ["CONTROL_DB"],'
              'redis_url="redis://host.docker.internal:6379",llm_options={'
              '"MEMOBASE_LLM_API_KEY":"test-key","MEMOBASE_LLM_BASE_URL":os.environ["MODEL_URL"],'
              '"MEMOBASE_BEST_LLM_MODEL":"test","MEMOBASE_SUMMARY_LLM_MODEL":"test"}),ensure_ascii=False))')
        db=f"postgresql://companion_memobase_control:test-control@host.docker.internal:{os.environ['TEST_PG_PORT']}/companion_memobase_control"
        run=['docker','run','--rm','-e','SOURCE='+json.dumps(source,ensure_ascii=False),
             '-e','CONTROL_DB='+db,'-e',f'MODEL_URL=http://host.docker.internal:{server.server_port}/v1',
             os.environ['TEST_MEMOBASE_IMAGE'],'python','-c',code]
        result=subprocess.run(run,capture_output=True,text=True,timeout=90)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout),
            [{'source':'s','memo':'plays viola','topic':'hobby','sub_topic':'music'}])
        self.assertEqual(len(calls),2)
        self.assertNotIn('test-control',result.stdout+result.stderr)
        self.assertNotIn('test-key',result.stdout+result.stderr)


if __name__=='__main__':
    unittest.main()
