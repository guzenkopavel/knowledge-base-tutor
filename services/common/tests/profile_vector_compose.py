"""Real local encoder and Compose HTTP test for authorized profile search."""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[3]


def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        return sock.getsockname()[1]


def main():
    encoder_port,model_port,memory_port,profile_port=port(),port(),port(),port()
    with tempfile.TemporaryDirectory(prefix='profile-vector-') as tmp:
        routes=Path(tmp)/'routes.json'
        routes.write_text(json.dumps({'a':{'studio':'bootstrap-a'},'c':{'studio':'bootstrap-c'}}))
        env=os.environ.copy()
        env.update(POSTGRES_PASSWORD='test-admin',MEMORY_DB_PASSWORD='test-memory',
            USER_PROFILE_DB_PASSWORD='test-user',AGENT_PROFILE_DB_PASSWORD='test-agent',
            HINDSIGHT_DB_PASSWORD='test-hindsight',PAYLOAD_SECRET='disposable-testing-secret-32-bytes-or-longer',
            HINDSIGHT_DATABASE_URL='postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight',
            HINDSIGHT_LLM_BASE_URL='http://invalid',HINDSIGHT_LLM_MODEL='unused',HINDSIGHT_LLM_API_KEY='unused',
            HINDSIGHT_EMBEDDINGS_BASE_URL='http://invalid',HINDSIGHT_EMBEDDINGS_MODEL='unused',
            HINDSIGHT_EMBEDDINGS_DIMENSIONS='384',HINDSIGHT_EMBEDDINGS_API_KEY='unused',
            MEMORY_PORT=str(memory_port),USER_PROFILE_PORT=str(profile_port),
            MEMORY_PROFILE_ROUTES_FILE=str(routes),
            MEMORY_EMBEDDINGS_URL=f'http://host.docker.internal:{encoder_port}/v1/embeddings',
            MEMORY_EMBEDDINGS_KEY='test-key',PILOT_GATEWAY_TOKEN='test-key',OPENROUTER_API_KEY='unused')
        compose=['docker','compose','--project-directory',str(ROOT),'-f',str(ROOT/'compose.yaml'),
                 '-p','profile-vector-'+str(os.getpid())]
        def run(*args,**kwargs):
            return subprocess.run([*compose,*args],env=env,check=True,**kwargs)
        def post(port_number,app,path,body,key=None):
            headers={'Authorization':'Bearer bootstrap-'+app,'Content-Type':'application/json'}
            if key: headers['Idempotency-Key']=key
            request=urllib.request.Request(f'http://127.0.0.1:{port_number}/v1'+path,headers=headers,
                data=json.dumps(body,ensure_ascii=False).encode())
            with urllib.request.urlopen(request,timeout=60) as response: return json.load(response)
        relay=None
        gate=threading.Event()
        arrived=threading.Event()
        release=threading.Event()
        class Proxy(BaseHTTPRequestHandler):
            def log_message(self,*args): pass
            def do_POST(self):
                body=self.rfile.read(int(self.headers['Content-Length']))
                request=urllib.request.Request(f'http://127.0.0.1:{model_port}'+self.path,data=body,
                    headers={'Content-Type':'application/json','Authorization':self.headers.get('Authorization','')})
                with urllib.request.urlopen(request,timeout=60) as response:
                    result=response.read()
                if gate.is_set():
                    gate.clear()
                    arrived.set()
                    if not release.wait(30): raise TimeoutError('test did not release embedding response')
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.send_header('Content-Length',str(len(result)))
                self.end_headers()
                self.wfile.write(result)
        proxy=ThreadingHTTPServer(('0.0.0.0',encoder_port),Proxy)
        thread=threading.Thread(target=proxy.serve_forever,daemon=True)
        thread.start()
        try:
            with open(Path(tmp)/'encoder.log','w') as log:
                relay=subprocess.Popen(['uv','run','--offline','--script',
                    str(ROOT/'KnowledgeBase/discovery/experiments/memory-services/pilot_gateway.py'),
                    '--port',str(model_port)],env=env,stdout=log,stderr=log)
                for _ in range(120):
                    if relay.poll() is not None: raise RuntimeError('encoder stopped')
                    try:
                        with socket.create_connection(('127.0.0.1',model_port),timeout=.5): break
                    except OSError: time.sleep(1)
                else: raise RuntimeError('encoder unavailable')
                run('up','-d','--build','--wait','--wait-timeout','180','memory','user-profile',
                    stdout=subprocess.DEVNULL)
                for service in ('memory','user-profile'):
                    with (ROOT/'services/common/tests/seed_bootstrap.py').open('rb') as fixture:
                        run('exec','-T',service,'python','-',stdin=fixture,stdout=subprocess.DEVNULL)
                setup='''import psycopg
with psycopg.connect('') as db:
 db.execute("""UPDATE applications SET config_revision=2,
 config=config || '{"profile_integration":true,"embeddings":{"enabled":true,"profile_enabled":false,
 "model_revision":"minilm","dimensions":384,"min_similarity":0.15}}'::jsonb WHERE app_id IN ('a','c')""")
'''
                run('exec','-T','memory','python','-c',setup,stdout=subprocess.DEVNULL)
                claims={}
                for app,value in [('a','Я играю на скрипке'),('c','Я люблю подводное плавание')]:
                    claims[app]=post(profile_port,app,'/users/u7/claims',{'expected_profile_version':0,
                        'input':{'fact':{'field':'human.interest','value':value,'kind':'stated_preference'},
                                 'basis':{'type':'setting','form_id':'initial'}}},'claim')
                opened={app:post(memory_port,app,'/sessions',{'client_session':'same',
                    'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}},'open')
                    for app in ('a','c')}
                query={'purpose':'direct_answer','lookup':{'query':'Какой инструмент для музыки?'},
                       'filters':{'area':'profile'}}
                path='/sessions/'+opened['a']['session_id']+'/recall'
                assert post(memory_port,'a',path,query)['hits']==[], 'lexical baseline unexpectedly matched'
                enable='''import psycopg
with psycopg.connect('') as db:
 db.execute("""UPDATE applications SET config_revision=3,
 config=jsonb_set(config,'{embeddings,profile_enabled}','true'::jsonb) WHERE app_id IN ('a','c')""")
'''
                run('exec','-T','memory','python','-c',enable,stdout=subprocess.DEVNULL)
                hits=post(memory_port,'a',path,query)['hits']
                assert len(hits)==1 and 'скрипке' in hits[0]['text'] and 'плавание' not in hits[0]['text'],hits
                foreign=post(memory_port,'c','/sessions/'+opened['c']['session_id']+'/recall',query)['hits']
                assert all('скрипке' not in hit['text'] for hit in foreign),foreign
                gate.set()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending=pool.submit(post,memory_port,'a',path,query)
                    try:
                        assert arrived.wait(30), 'embedding request did not reach the gate'
                        revised=post(profile_port,'a','/users/u7/claims/'+claims['a']['claim_id']+'/changes',
                            {'action':'replace','expected_profile_version':1,'expected_revision':1,
                             'input':{'fact':{'field':'human.interest','value':'Я играю на виолончели',
                                      'kind':'stated_preference'},'basis':{'type':'setting','form_id':'revised'}}},'revise')
                    finally:
                        release.set()
                    try:
                        pending.result(timeout=30)
                        raise AssertionError('stale semantic query unexpectedly succeeded')
                    except urllib.error.HTTPError as exc:
                        assert exc.code==409 and 'скрипке' not in exc.read().decode(),exc.code
                hits=post(memory_port,'a',path,query)['hits']
                assert len(hits)==1 and 'виолончели' in hits[0]['text'] and 'скрипке' not in hits[0]['text'],hits
                arrived.clear()
                release.clear()
                gate.set()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending=pool.submit(post,memory_port,'a',path,query)
                    try:
                        assert arrived.wait(30), 'second embedding request did not reach the gate'
                        post(profile_port,'a','/users/u7/claims/'+claims['a']['claim_id']+'/changes',
                            {'action':'forget','expected_profile_version':revised['profile_version'],
                             'expected_revision':revised['revision']},'forget')
                    finally:
                        release.set()
                    try:
                        pending.result(timeout=30)
                        raise AssertionError('forgotten semantic query unexpectedly succeeded')
                    except urllib.error.HTTPError as exc:
                        assert exc.code==409 and 'виолончели' not in exc.read().decode(),exc.code
                assert post(memory_port,'a',path,query)['hits']==[]
                # Two optional profile blocks compete for a constrained packet.
                # The relevant one is inserted second by the owner.
                name=post(profile_port,'a','/users/u7/claims',{'expected_profile_version':3,
                    'input':{'fact':{'field':'human.name','value':'Мария','kind':'stated_fact'},
                             'basis':{'type':'setting','form_id':'name'}}},'name')
                interest=post(profile_port,'a','/users/u7/claims',{'expected_profile_version':name['profile_version'],
                    'input':{'fact':{'field':'human.interest','value':'Я играю на скрипке',
                                     'kind':'stated_preference'},'basis':{'type':'setting','form_id':'new-interest'}}},'new-interest')
                import math
                texts=['Какой инструмент для музыки?',
                    json.dumps({'field':'human.name','value':'Мария','qualifier':{}},ensure_ascii=False,separators=(',',':')),
                    json.dumps({'field':'human.interest','value':'Я играю на скрипке','qualifier':{}},ensure_ascii=False,separators=(',',':'))]
                request=urllib.request.Request(f'http://127.0.0.1:{model_port}/v1/embeddings',
                    headers={'Content-Type':'application/json','Authorization':'Bearer test-key'},
                    data=json.dumps({'input':texts,'model':'minilm','dimensions':384}).encode())
                with urllib.request.urlopen(request,timeout=60) as response:
                    vectors=[x['embedding'] for x in json.load(response)['data']]
                def cosine(a,b): return sum(x*y for x,y in zip(a,b))/(math.hypot(*a)*math.hypot(*b))
                irrelevant,relevant=cosine(vectors[0],vectors[1]),cosine(vectors[0],vectors[2])
                assert 0 <= irrelevant < relevant <= 1,(irrelevant,relevant)
                threshold=(irrelevant+relevant)/2
                configure='''import psycopg,sys
with psycopg.connect('') as db:
 db.execute("""UPDATE applications SET config_revision=4,
 config=jsonb_set(config,'{embeddings,min_similarity}',to_jsonb(%s::double precision)) WHERE app_id='a'""",(float(sys.argv[1]),))
'''
                run('exec','-T','memory','python','-c',configure,str(threshold),stdout=subprocess.DEVNULL)
                context_path='/sessions/'+opened['a']['session_id']+'/context'
                context={'purpose':'direct_answer','turn_id':'priority','query':texts[0],
                         'budget':{'tokens':2048,'encoding':'o200k_base'}}
                full=post(memory_port,'a',context_path,context)
                profile_blocks=[b for b in full['blocks'] if b['area']=='profile']
                assert [b['evidence'][0]['ref']['id'] for b in profile_blocks]==[interest['claim_id'],name['claim_id']],profile_blocks
                historical=post(memory_port,'a',context_path,context | {
                    'turn_id':'historical-priority',
                    'view':{'mode':'known','known_at':full['clock']['as_of']}})
                historical_blocks=[b['evidence'][0]['ref']['id'] for b in historical['blocks'] if b['area']=='profile']
                assert historical_blocks==[interest['claim_id'],name['claim_id']],historical_blocks
                historical_continued=post(memory_port,'a',context_path,context | {
                    'turn_id':'historical-priority',
                    'view':{'mode':'known','known_at':full['clock']['as_of']},
                    'anchor_packet_id':historical['packet_id']})
                assert [b['evidence'][0]['ref']['id'] for b in historical_continued['blocks']
                        if b['area']=='profile']==historical_blocks
                limited=post(memory_port,'a',context_path,context | {
                    'budget':{'tokens':full['used_tokens']-1,'encoding':'o200k_base'}})
                selected=[b['evidence'][0]['ref']['id'] for b in limited['blocks'] if b['area']=='profile']
                assert selected==[interest['claim_id']],selected
                continued=post(memory_port,'a',context_path,context | {'anchor_packet_id':limited['packet_id'],
                    'budget':{'tokens':full['used_tokens']-1,'encoding':'o200k_base'}})
                assert [b['evidence'][0]['ref']['id'] for b in continued['blocks'] if b['area']=='profile']==selected
                # A packet must not contain a profile value revised while its
                # ranking request is in flight, even after the provider returns.
                arrived.clear(); release.clear(); gate.set()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending=pool.submit(post,memory_port,'a',context_path,context | {'turn_id':'context-race'})
                    try:
                        assert arrived.wait(30), 'context embedding request did not reach the gate'
                        changed=post(profile_port,'a','/users/u7/claims/'+interest['claim_id']+'/changes',
                            {'action':'replace','expected_profile_version':interest['profile_version'],
                             'expected_revision':interest['revision'],'input':{
                                 'fact':{'field':'human.interest','value':'Я играю на фортепиано',
                                         'kind':'stated_preference'},
                                 'basis':{'type':'setting','form_id':'context-revised'}}},'context-revise')
                    finally:
                        release.set()
                    try:
                        pending.result(timeout=30)
                        raise AssertionError('context with a revised profile unexpectedly succeeded')
                    except urllib.error.HTTPError as exc:
                        assert exc.code==409 and 'скрипке' not in exc.read().decode(),exc.code
                fresh=post(memory_port,'a',context_path,context | {'turn_id':'context-fresh'})
                assert 'фортепиано' in fresh['rendered'] and 'скрипке' not in fresh['rendered'],fresh
                stale_request={'turn_id':'priority','packet_id':limited['packet_id']}
                try:
                    post(memory_port,'a','/sessions/'+opened['a']['session_id']+'/turn-inputs',stale_request)
                    raise AssertionError('old packet unexpectedly remained valid')
                except urllib.error.HTTPError as exc:
                    assert exc.code==409 and 'скрипке' not in exc.read().decode(),exc.code
                arrived.clear(); release.clear(); gate.set()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending=pool.submit(post,memory_port,'a',context_path,context | {'turn_id':'context-forget'})
                    try:
                        assert arrived.wait(30), 'forget context embedding request did not reach the gate'
                        post(profile_port,'a','/users/u7/claims/'+interest['claim_id']+'/changes',
                            {'action':'forget','expected_profile_version':changed['profile_version'],
                             'expected_revision':changed['revision']},'context-forget')
                    finally:
                        release.set()
                    try:
                        pending.result(timeout=30)
                        raise AssertionError('context with a forgotten profile unexpectedly succeeded')
                    except urllib.error.HTTPError as exc:
                        assert exc.code==409 and 'фортепиано' not in exc.read().decode(),exc.code
                after_forget=post(memory_port,'a',context_path,context | {'turn_id':'context-after-forget'})
                assert 'фортепиано' not in after_forget['rendered'],after_forget
                print('Compose context: semantic profile priority and anchored continuation under budget: OK')
                print('Compose context: in-flight profile correction and forgetting reject stale packets: OK')
                print('Compose profile semantic search: real encoder, two applications, in-flight correction and forget: OK')
        finally:
            release.set()
            subprocess.run([*compose,'down','-v','--remove-orphans'],env=env,stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,check=False)
            if relay:
                relay.terminate()
                try: relay.wait(timeout=10)
                except subprocess.TimeoutExpired: relay.kill(); relay.wait()
            proxy.shutdown()
            proxy.server_close()
            thread.join()


if __name__=='__main__': main()
