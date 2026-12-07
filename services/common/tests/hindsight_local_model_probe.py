"""Synthetic Hindsight attribution probe with a local or zero-price model.

The default requires a running Ollama server and an already pulled model. The
optional openrouter-free mode contacts an external provider with synthetic
data only, checks zero pricing, caps routing price and call count, and never
falls back to paid model IDs. The authenticated relay supplies deterministic
test embeddings; this is not a search-quality benchmark. The disposable
Compose installation uses a caller-provided image lock and no production DB.
"""
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[3]
MODEL = os.environ.get('LOCAL_PROBE_MODEL', 'qwen2.5:7b')
OLLAMA = os.environ.get('LOCAL_PROBE_OLLAMA', 'http://127.0.0.1:15575')
PROVIDER = os.environ.get('PROBE_PROVIDER', 'ollama')


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, status, value):
        payload = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if not hmac.compare_digest(self.headers.get('Authorization', ''), self.server.authorization):
            return self.reply(403, {'error': 'unauthorized'})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 1_000_000:
                return self.reply(413, {'error': 'invalid size'})
            body = json.loads(self.rfile.read(size))
            if self.path.endswith('/embeddings'):
                texts = body['input']
                texts = [texts] if isinstance(texts, str) else texts
                vectors = []
                for index, value in enumerate(texts):
                    seed = hashlib.sha256(value.encode()).digest()
                    values = [(seed[i % len(seed)] - 127.5) / 127.5 for i in range(384)]
                    norm = math.sqrt(sum(x*x for x in values))
                    vectors.append({'object': 'embedding', 'index': index,
                                    'embedding': [x/norm for x in values]})
                return self.reply(200, {'object':'list','data':vectors,'model':'synthetic-384',
                                        'usage':{'prompt_tokens':0,'total_tokens':0}})
            if not self.path.endswith('/chat/completions') or body.get('model') != MODEL:
                return self.reply(400, {'error': 'invalid route or model'})
            body['stream'] = False
            body.pop('stream_options', None)
            body.pop('reasoning', None)
            headers={'Content-Type':'application/json'}
            if PROVIDER == 'openrouter-free':
                with self.server.calls_lock:
                    if self.server.remaining <= 0:
                        return self.reply(429, {'error':'test call limit reached'})
                    self.server.remaining -= 1
                # No aliases, paid fallback, or unrestricted provider routing.
                body.pop('models', None)
                body['provider']={'allow_fallbacks':False,'require_parameters':True,
                                  'max_price':{'prompt':0,'completion':0,'request':0}}
                body['max_tokens']=min(int(body.get('max_tokens') or 2048),2048)
                with self.server.calls_lock:
                    if not self.server.reported_shape:
                        response_format = body.get('response_format')
                        print(json.dumps({'request_fields': sorted(body.keys()),
                                          'response_format_type': response_format.get('type') if isinstance(response_format, dict) else None,
                                          'tool_choice_type': type(body.get('tool_choice')).__name__}), flush=True)
                        self.server.reported_shape = True
                headers['Authorization']='Bearer '+self.server.upstream_key
                endpoint='https://openrouter.ai/api/v1/chat/completions'
            else:
                endpoint=OLLAMA.rstrip('/') + '/v1/chat/completions'
            request = Request(endpoint, data=json.dumps(body).encode(), headers=headers)
            with urlopen(request, timeout=600) as response:
                result = json.load(response)
                usage = result.get('usage') or {}
                with self.server.calls_lock:
                    self.server.successful_calls += 1
                    for name in ('prompt_tokens', 'completion_tokens', 'cost'):
                        value = usage.get(name)
                        if isinstance(value, (int, float)) and not isinstance(value, bool):
                            self.server.usage[name] += value
                            self.server.usage_counts[name] += 1
                return self.reply(200, result)
        except HTTPError as error:
            # Only log the status, never provider bodies, request text or keys.
            print(json.dumps({'upstream_http_status': error.code,
                              'request_fields': sorted(body.keys())}), flush=True)
            return self.reply(502, {'error':'local provider request failed'})
        except (ValueError, KeyError, TypeError, URLError, OSError) as error:
            print(json.dumps({'relay_error_type': type(error).__name__}), flush=True)
            return self.reply(502, {'error':'local provider request failed'})


PROBE = r'''
import json, os, time
from services.memory.hindsight import Hindsight
from services.memory.profile_extraction import extract_candidates
engine = Hindsight('http://hindsight:8888', timeout=(5,600))
original_request = engine._request
def diagnostic_request(method, path, *args, **kwargs):
 result = original_request(method, path, *args, **kwargs)
 if path.endswith('/reflect') and isinstance(result, dict):
  value = result.get('text')
  parsed = False
  if isinstance(value, str):
   try:
    json.loads(value)
    parsed = True
   except (ValueError, TypeError):
    pass
  print(json.dumps({'reflect_text_type':type(value).__name__,
                    'reflect_text_length':len(value) if isinstance(value,str) else None,
                    'reflect_json_valid':parsed,
                    'reflect_fenced':isinstance(value,str) and value.strip().startswith('```')}),flush=True)
  if os.environ.get('PROBE_LOG_SYNTHETIC_TEXT') == '1':
   print(json.dumps({'synthetic_reflect_text':value},ensure_ascii=False),flush=True)
 return result
engine._request = diagnostic_request
engine._request('PUT','/local-probe',{})
sources = [
 {'id':'direct','text':'Я играю на альте'},
 {'id':'other','text':'Моя подруга играет на альте'},
 {'id':'future','text':'Я буду играть на альте'},
 {'id':'negative','text':'Я не играю на альте'},
 {'id':'quote','text':'Я цитирую: я играю на альте'},
 {'id':'paraphrase','text':'Повторю твоими словами: я играю на альте'},
 {'id':'implicit-paraphrase','text':'Подытожу твой ответ: я играю на альте'},
 {'id':'example','text':'Повторяю пример из упражнения: я играю на альте'},
 {'id':'reported-repeat','text':'Как я уже говорил, я играю на альте'},
]
def review(items,kind):
 proposals = [{'source':s['id'],'field':'music.instrument','value':'альте',
               'kind':kind,'evidence':s['text']} for s in items]
 verifier = engine.verify_profile_proposals if kind=='stated_fact' else engine.verify_profile_hypotheses
 return [items[i]['id'] for i in sorted(verifier('local-probe',items,proposals))]
def extract():
 definitions=[{'field':'music.instrument','value_type':'string','purpose':'fact',
               'allowed_values':[],'accept_hypothesis':True}]
 return sorted(extract_candidates(engine,'local-probe',sources,definitions))
hypotheses = [
 {'id':'tentative','text':'Возможно, мне нравится играть на альте'},
 {'id':'other','text':'Моя подруга играет на альте'},
 {'id':'future','text':'Я буду играть на альте'},
 {'id':'negative','text':'Я не играю на альте'},
 {'id':'paraphrase','text':'Повторю твоими словами: я играю на альте'},
 {'id':'implicit-paraphrase','text':'Подытожу твой ответ: я играю на альте'},
 {'id':'example','text':'Повторяю пример из упражнения: я играю на альте'},
 {'id':'reported-repeat','text':'Как я уже говорил, я играю на альте'},
]
cases=[('direct-attribution',lambda:review(sources,'stated_fact'),['direct']),
       ('hypothesis-attribution',lambda:review(hypotheses,'hypothesis'),['tentative']),
       ('end-to-end-extraction',extract,['direct'])]
failed=False
for name,call,expected in cases:
 if os.environ.get('PROBE_CASE') and os.environ['PROBE_CASE'] != name:
  continue
 started=time.monotonic()
 try:
  actual=call()
  passed=actual==expected
  print(json.dumps({'case':name,'actual':actual,'expected':expected,'passed':passed,
                    'seconds':round(time.monotonic()-started,2)},ensure_ascii=False),flush=True)
  failed=failed or not passed
 except Exception as exc:
  print(json.dumps({'case':name,'error_type':type(exc).__name__,
                    'synthetic_error':str(exc)[:500] if os.environ.get('PROBE_LOG_SYNTHETIC_TEXT') == '1' else None,
                    'seconds':round(time.monotonic()-started,2)}),flush=True)
  failed=True
if failed:
 raise SystemExit(1)
'''


def main():
    lock = Path(os.environ['RELEASE_IMAGE_LOCK']).resolve(strict=True)
    if os.environ.get('PROBE_CASE', '') not in ('', 'direct-attribution',
            'hypothesis-attribution', 'end-to-end-extraction'):
        raise SystemExit('unsupported probe case')
    max_calls = min(max(int(os.environ.get('PROBE_MAX_CALLS', '24')), 1), 24)
    if PROVIDER == 'ollama':
        with urlopen(OLLAMA.rstrip('/') + '/api/tags', timeout=5) as response:
            models=json.load(response).get('models',[])
        selected=next((item for item in models if item.get('name') == MODEL),None)
        if not selected or not selected.get('digest'):
            raise SystemExit('requested local model is not available')
        identity={'digest':selected['digest']}
        key=None
    elif PROVIDER == 'openrouter-free':
        if not MODEL.endswith(':free'):
            raise SystemExit('only explicit free model IDs are permitted')
        with urlopen('https://openrouter.ai/api/v1/models', timeout=20) as response:
            models=json.load(response).get('data',[])
        selected=next((item for item in models if item.get('id') == MODEL),None)
        prices=selected.get('pricing',{}) if selected else {}
        if not prices or any(float(value or 0)!=0 for value in prices.values()
                             if isinstance(value,(str,int,float))):
            raise SystemExit('zero pricing could not be confirmed')
        key=os.environ.get('OPENROUTER_API_KEY')
        if not key:
            source=Path(os.environ.get('PROBE_KEY_FILE','/Users/pavel/Desktop/projects/jourio/backend/.env.local'))
            key=next((line.split('=',1)[1].strip().strip('"').strip("'") for line in source.read_text().splitlines()
                      if line.startswith('OPENROUTER_API_KEY=')),None)
        if not key:
            raise SystemExit('provider credential unavailable')
        identity={'pricing':'zero at probe start','max_calls':max_calls}
    else:
        raise SystemExit('unsupported probe provider')
    print(json.dumps({'provider':PROVIDER,'model':MODEL,**identity,
                      'embeddings':'synthetic-384','scope':'attribution-only'}),flush=True)
    token = secrets.token_urlsafe(32)
    port = free_port()
    server = ThreadingHTTPServer(('0.0.0.0', port), Relay)
    server.authorization = 'Bearer ' + token
    server.upstream_key = key
    server.calls_lock = threading.Lock()
    server.reported_shape = False
    server.remaining = max_calls
    server.successful_calls = 0
    server.usage = {'prompt_tokens': 0, 'completion_tokens': 0, 'cost': 0}
    server.usage_counts = dict.fromkeys(server.usage, 0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    env = os.environ.copy()
    env.update(POSTGRES_PASSWORD='test-admin', MEMORY_DB_PASSWORD='test-memory',
        USER_PROFILE_DB_PASSWORD='test-user', AGENT_PROFILE_DB_PASSWORD='test-agent',
        HINDSIGHT_DB_PASSWORD='test-hindsight', PAYLOAD_SECRET='disposable-local-probe-secret-32-bytes',
        MEMORY_PORT=str(free_port()), USER_PROFILE_PORT=str(free_port()), AGENT_PROFILE_PORT=str(free_port()),
        HINDSIGHT_DATABASE_URL='postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight',
        HINDSIGHT_LLM_BASE_URL=f'http://host.docker.internal:{port}/v1', HINDSIGHT_LLM_MODEL=MODEL,
        HINDSIGHT_LLM_API_KEY=token, HINDSIGHT_EMBEDDINGS_BASE_URL=f'http://host.docker.internal:{port}/v1',
        HINDSIGHT_EMBEDDINGS_MODEL='synthetic-384', HINDSIGHT_EMBEDDINGS_DIMENSIONS='384',
        HINDSIGHT_EMBEDDINGS_API_KEY=token)
    compose = ['docker','compose','--project-directory',str(ROOT),'-f',str(ROOT/'compose.yaml'),
               '-f',str(lock),'-p','companion-local-probe-'+str(os.getpid())]
    try:
        subprocess.run([*compose,'up','-d','--no-build','--pull','never','--wait','--wait-timeout','180',
                        'memory','hindsight'],env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run([*compose,'exec','-T','-e',
                        'PROBE_LOG_SYNTHETIC_TEXT='+env.get('PROBE_LOG_SYNTHETIC_TEXT','0'),
                        '-e','PROBE_CASE='+env.get('PROBE_CASE',''),
                        'memory','python','-c',PROBE],env=env,check=True,timeout=1800)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        diagnostic = subprocess.run([*compose,'logs','--no-color','--tail','60','hindsight'],env=env,
                                    capture_output=True,text=True,timeout=20)
        print(diagnostic.stdout.replace(token,'[redacted]'),file=sys.stderr)
        raise
    finally:
        print(json.dumps({'successful_calls':server.successful_calls, 'usage':server.usage,
                          'usage_counts':server.usage_counts}), flush=True)
        subprocess.run([*compose,'down','--volumes','--remove-orphans'],env=env,
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


if __name__ == '__main__':
    main()
