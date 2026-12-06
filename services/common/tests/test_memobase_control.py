"""Control adapter against native, pinned Memobase classes with stubbed LLM stages."""
import asyncio
import os
import json
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import AsyncMock, patch


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'),'requires disposable PostgreSQL')
class MemobaseControlTest(unittest.TestCase):
    def test_control_process_through_native_stages_and_normalization(self):
        from services.memory.memobase_bridge import extract
        from services.memory.memobase_control import normalize_hints
        provision=subprocess.run(['docker','exec','-e','MEMOBASE_CONTROL_DB_PASSWORD=test-control',
            os.environ['TEST_PG_CONTAINER'],'sh','/tmp/provision-memobase-control.sh'],capture_output=True,text=True)
        self.assertEqual(provision.returncode,0,provision.stderr)
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(request)
                content=('User plays viola.' if len(requests)==1 else '- hobby::music::plays viola')
                body=json.dumps({'id':'test','object':'chat.completion','created':1,'model':'test',
                    'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':content}}],
                    'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15,
                             'prompt_tokens_details':{'cached_tokens':0}}}).encode()
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self,*args):
                pass
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join,5)
        self.addCleanup(server.shutdown)
        sources=[{'id':'s','text':'Я играю на альте','at':'2026-12-01T09:00:00+07:00'}]
        options=dict(python=sys.executable,pythonpath=os.environ['PYTHONPATH'],
            redis_url='redis://127.0.0.1:6379',llm_options={'MEMOBASE_LLM_API_KEY':'disposable-test-key',
                'MEMOBASE_LLM_BASE_URL':f'http://127.0.0.1:{server.server_port}/v1',
                'MEMOBASE_BEST_LLM_MODEL':'test','MEMOBASE_SUMMARY_LLM_MODEL':'test'},timeout=60)
        with self.assertRaises(ValueError):
            extract(sources,database_url=f"postgresql://postgres:test-admin@127.0.0.1:{os.environ['TEST_PG_PORT']}/postgres",**options)
        self.assertEqual(requests,[])
        import psycopg2
        control_dsn=f"postgresql://companion_memobase_control:test-control@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memobase_control"
        with psycopg2.connect(f"postgresql://postgres:test-admin@127.0.0.1:{os.environ['TEST_PG_PORT']}/postgres") as admin:
            with admin.cursor() as cursor:
                cursor.execute('GRANT CONNECT ON DATABASE companion_memory TO companion_memobase_control')
        try:
            with self.assertRaises(ValueError):
                extract(sources,database_url=control_dsn,**options)
            self.assertEqual(requests,[])
        finally:
            with psycopg2.connect(f"postgresql://postgres:test-admin@127.0.0.1:{os.environ['TEST_PG_PORT']}/postgres") as admin:
                with admin.cursor() as cursor:
                    cursor.execute('REVOKE CONNECT ON DATABASE companion_memory FROM companion_memobase_control')
        hints=extract(sources,python=sys.executable,pythonpath=os.environ['PYTHONPATH'],
            database_url=f"postgresql://companion_memobase_control:test-control@127.0.0.1:{os.environ['TEST_PG_PORT']}/companion_memobase_control",
            redis_url='redis://127.0.0.1:6379',llm_options={
                'MEMOBASE_LLM_API_KEY':'disposable-test-key',
                'MEMOBASE_LLM_BASE_URL':f'http://127.0.0.1:{server.server_port}/v1',
                'MEMOBASE_BEST_LLM_MODEL':'test','MEMOBASE_SUMMARY_LLM_MODEL':'test'},timeout=60)
        self.assertEqual(hints,[{'source':'s','memo':'plays viola','topic':'hobby','sub_topic':'music'}])
        self.assertEqual(len(requests),2)
        class Engine:
            def profile_proposals(self,bank,sources,fields,*,hints):
                return [{'source':'s','field':'music.instrument','value':'альте',
                         'kind':'stated_fact','evidence':'Я играю на альте'}]
            def verify_profile_hint_alignment(self,*args): return {0}
            def verify_profile_proposals(self,*args): return {0}
            def verify_profile_hypotheses(self,*args): return set()
        fields=[{'field':'music.instrument','value_type':'string','purpose':'fact',
                 'allowed_values':[],'accept_hypothesis':False}]
        self.assertEqual(normalize_hints(Engine(),'bank',
            [{'id':'s','text':sources[0]['text']}],fields,hints),
            {'s':[{'field':'music.instrument','value':'альте','start':11,'end':16,'kind':'stated_fact'}]})

    def test_isolated_failure_does_not_publish_upstream_secrets(self):
        env=dict(os.environ)
        env.update({'DATABASE_URL':'postgresql://postgres:secret-control-password@127.0.0.1:1/postgres',
                    'REDIS_URL':'redis://127.0.0.1:6379','MEMOBASE_LLM_API_KEY':'secret-control-key'})
        source=[{'id':'one','text':'private-source-text','at':'2026-12-01T09:00:00+07:00'}]
        result=subprocess.run([sys.executable,'-m','services.memory.memobase_bridge','--child'],
            input=json.dumps(source),text=True,capture_output=True,env=env,timeout=30)
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(result.stdout,'')
        self.assertEqual(result.stderr,'')

    def test_native_sources_are_independent_and_bad_responses_fail_closed(self):
        env=patch.dict(os.environ,{'DATABASE_URL':
            f"postgresql://postgres:test-admin@127.0.0.1:{os.environ['TEST_PG_PORT']}/postgres",
            'REDIS_URL':'redis://127.0.0.1:6379','MEMOBASE_LLM_API_KEY':'disposable-test-key'})
        env.start()
        self.addCleanup(env.stop)
        from memobase_server.controllers.modal.chat import entry_summary, extract
        from memobase_server.models.utils import Promise
        from services.memory.memobase_control import extract_hints
        sources=[{'id':'one','text':'Я люблю чай.','at':'2026-12-01T09:00:00+07:00'},
                 {'id':'two','text':'Я люблю кофе.','at':'2026-12-02T09:00:00+07:00'}]
        summary=AsyncMock(side_effect=[Promise.resolve('first'),Promise.resolve('second')])
        extraction=AsyncMock(side_effect=[Promise.resolve({'fact_contents':['чай'],
            'fact_attributes':[{'topic':'preference','sub_topic':'drink'}]}),
            Promise.resolve({'fact_contents':['кофе'],'fact_attributes':[{'topic':'preference','sub_topic':'drink'}]})])
        with patch.object(entry_summary,'entry_chat_summary',summary),patch.object(extract,'extract_topics',extraction):
            result=asyncio.run(extract_hints(sources))
        self.assertEqual([item['source'] for item in result],['one','two'])
        self.assertEqual([item['memo'] for item in result],['чай','кофе'])
        self.assertEqual([call.args[2][0].messages[0].content for call in summary.call_args_list],
                         [item['text'] for item in sources])
        self.assertTrue(all(not call.args[4].profiles for call in summary.call_args_list))
        with patch.object(entry_summary,'entry_chat_summary',AsyncMock(return_value=Promise.resolve('x'))), \
             patch.object(extract,'extract_topics',AsyncMock(return_value=Promise.resolve(
                 {'fact_contents':['x'],'fact_attributes':[]}))):
            with self.assertRaises(ValueError):
                asyncio.run(extract_hints(sources[:1]))
        never_called=AsyncMock()
        with patch.object(entry_summary,'entry_chat_summary',never_called):
            with self.assertRaises(ValueError):
                asyncio.run(extract_hints([sources[0],sources[0]]))
            with self.assertRaises(ValueError):
                asyncio.run(extract_hints([sources[0],{**sources[1],'at':'invalid'}]))
        never_called.assert_not_awaited()


if __name__=='__main__':
    unittest.main()
