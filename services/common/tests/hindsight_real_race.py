"""Disposable integration experiment: revoke an HTTP fact during real Hindsight retain.

Uses only synthetic data. The local relay gates a real OpenRouter request, so
the revocation is committed after retain reaches the model and before it ends.
"""
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
PROJECT = 'companion-real-race-' + str(os.getpid())


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def wait_worker(worker, timeout, control):
    deadline = time.monotonic() + timeout
    while True:
        if (control / 'limit-exhausted').exists():
            raise RuntimeError('test model call limit exhausted')
        if (control / 'provider-payment-required').exists():
            raise RuntimeError('model provider returned HTTP 402')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(worker.args, timeout)
        try:
            return worker.communicate(timeout=min(5, remaining))
        except subprocess.TimeoutExpired:
            pass


def request(url, body, token, key=None):
    headers = {'Authorization':'Bearer ' + token, 'Content-Type':'application/json'}
    if key:
        headers['Idempotency-Key'] = key
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=45) as response:
        return json.load(response)


def main():
    env = os.environ.copy()
    # Real consolidation and summary calls can take longer than a fixed
    # four-minute budget. Keep the default bounded, while allowing an
    # explicitly longer integration run on a slower model provider.
    worker_timeout = int(env.get('HINDSIGHT_RACE_WORKER_TIMEOUT', '240'))
    forget_target = env.get('HINDSIGHT_RACE_FORGET_TARGET', 'record')
    race_stage = env.get('HINDSIGHT_RACE_STAGE', 'summary')
    if (env.get('HINDSIGHT_SKIP_EXTRACTION_PROBE') == '1'
            and (env.get('PROFILE_EXTRACT_PROBE_ONLY') == '1' or env.get('PROFILE_NORMALIZE_PROBE') == '1')):
        raise ValueError('cannot skip a requested profile extraction probe')
    if forget_target not in ('record', 'source'):
        raise ValueError('invalid HINDSIGHT_RACE_FORGET_TARGET')
    if race_stage not in ('summary', 'consolidation'):
        raise ValueError('invalid HINDSIGHT_RACE_STAGE')
    if not 1 <= worker_timeout <= 1800:
        raise ValueError('invalid HINDSIGHT_RACE_WORKER_TIMEOUT')
    source = Path(env.get('JOURIO_ENV_FILE','/Users/pavel/Desktop/projects/jourio/backend/.env.local'))
    if not env.get('OPENROUTER_API_KEY') and source.is_file():
        for line in source.read_text().splitlines():
            if line.startswith('OPENROUTER_API_KEY='):
                env['OPENROUTER_API_KEY'] = line.split('=',1)[1].strip().strip('"').strip("'")
                break
    if not env.get('OPENROUTER_API_KEY'):
        raise RuntimeError('test model credential is unavailable')
    token, port, memory_port = secrets.token_urlsafe(24), free_port(), free_port()
    env.update(POSTGRES_PASSWORD='test-admin', MEMORY_DB_PASSWORD='test-memory',
        USER_PROFILE_DB_PASSWORD='test-user', AGENT_PROFILE_DB_PASSWORD='test-agent',
        PAYLOAD_SECRET='disposable-testing-secret-32-bytes-or-longer',
        HINDSIGHT_DB_PASSWORD='test-hindsight', MEMORY_PORT=str(memory_port),
        HINDSIGHT_DATABASE_URL='postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight',
        HINDSIGHT_LLM_BASE_URL=f'http://host.docker.internal:{port}/retain/v1',
        HINDSIGHT_LLM_MODEL=env.get('HINDSIGHT_RACE_MODEL', 'google/gemini-3.5-flash'), HINDSIGHT_LLM_API_KEY=token,
        HINDSIGHT_EMBEDDINGS_BASE_URL=f'http://host.docker.internal:{port}/retain/v1',
        HINDSIGHT_EMBEDDINGS_MODEL='minilm', HINDSIGHT_EMBEDDINGS_DIMENSIONS='384',
        HINDSIGHT_EMBEDDINGS_API_KEY=token, PILOT_GATEWAY_TOKEN=token,
        MEMORY_EMBEDDINGS_URL=f'http://host.docker.internal:{port}/retain/v1/embeddings',
        MEMORY_EMBEDDINGS_KEY=token)
    compose = ['docker','compose','--project-directory',str(ROOT),'-f',str(ROOT/'compose.yaml'),'-p',PROJECT]
    def call(*args, **kw):
        if args[:3] == ('exec','-T','memory'):
            args = ('exec','-T','-e','HINDSIGHT_FENCE_DATABASE_URL='+env['HINDSIGHT_DATABASE_URL'],*args[2:])
        return subprocess.run([*compose,*args],env=env,check=True,**kw)
    relay = None
    worker = None
    with tempfile.TemporaryDirectory(prefix='companion-race-') as directory:
        control = Path(directory)
        if env.get('HINDSIGHT_REFLECT_NO_REASONING') == '1':
            env['HINDSIGHT_REFLECT_LLM_EXTRA_BODY'] = json.dumps({'reasoning': {'enabled': False}})
            env['PILOT_PRESERVE_REASONING'] = '1'
        release_lock = env.get('RELEASE_IMAGE_LOCK')
        if release_lock:
            lock = control / 'images.json'
            subprocess.run(['python3', str(ROOT/'deploy/lock-images.py'), str(lock)], env=env, check=True)
            subprocess.run(['python3', str(ROOT/'deploy/lock-images.py'), '--verify', str(lock)], env=env, check=True)
            subprocess.run(['python3', str(ROOT/'services/common/release_image_lock.py'), release_lock, str(lock),
                            '--service', 'postgres', '--service', 'hindsight', '--service', 'memory',
                            '--service', 'migrate-memory', '--service', 'migrate-hindsight-fence'], env=env, check=True)
            compose[-2:-2] = ['-f', str(lock)]
        try:
            with open(control/'relay.log','w') as log:
                relay = subprocess.Popen(['uv','run','--offline','--script',str(ROOT/'services/common/tests/hindsight_gate.py'),
                    '--port',str(port),'--control',directory,'--gateway',
                    str(ROOT/'KnowledgeBase/discovery/experiments/memory-services/pilot_gateway.py')],
                    env=env,stdout=log,stderr=log,start_new_session=True)
                for _ in range(120):
                    if relay.poll() is not None:
                        raise RuntimeError('test model relay stopped during startup')
                    try:
                        with socket.create_connection(('127.0.0.1',port),timeout=.3):
                            break
                    except OSError:
                        time.sleep(1)
                else:
                    raise RuntimeError('test model relay did not start')
                flags = ('--no-build','--pull','never') if release_lock else ('--build',)
                call('up','-d',*flags,'--wait','--wait-timeout','180','memory','hindsight',stdout=subprocess.DEVNULL)
                call('run','--rm','--no-deps','-T','migrate-hindsight-fence',stdout=subprocess.DEVNULL)
                with open(ROOT/'services/common/tests/seed_bootstrap.py','rb') as fixture:
                    call('exec','-T','memory','python','-',stdin=fixture,stdout=subprocess.DEVNULL)
                configure = '''import psycopg
with psycopg.connect('') as db:
 db.execute("UPDATE applications SET config=jsonb_set(config,'{semantic_search}','true') WHERE app_id='a'")
 db.execute("UPDATE applications SET config=jsonb_set(config,'{consolidation}',jsonb_build_object('enabled',true)) WHERE app_id='a'")
 db.execute("UPDATE applications SET config=jsonb_set(config,'{embeddings}',%s::jsonb) WHERE app_id='a'",
  ('{"enabled":true,"model_revision":"minilm","dimensions":384,"fresh_corrections_enabled":true}',))
'''
                call('exec','-T','memory','python','-c',configure,stdout=subprocess.DEVNULL)
                base = f'http://127.0.0.1:{memory_port}/v1/'
                auth = 'bootstrap-a'
                opened = request(base+'sessions',{'client_session':'real-retain-race',
                    'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}},auth,'open')
                session = opened['session_id']
                from datetime import datetime, timezone
                fact = request(base+f'sessions/{session}/commands',{'op':'remember','area':'relation',
                    'write_ref':opened['write_ref'],'fact':{'field':'mascot','kind':'stated_fact','value':'Амбра-47'},
                    'basis':{'inline':{'id':'synthetic-mascot','rev':1,'speaker':'u7','origin':'form',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text',
                    'text':'Талисман кружка — янтарная улитка Амбра-47.'}}},auth,'remember')
                script = '''import time, psycopg, requests
from services.memory.engine_worker import run_once
from services.memory.hindsight import Hindsight
engine=Hindsight('http://hindsight:8888')
with psycopg.connect('',autocommit=True) as db:
 for i in range(240):
  run_once(db,engine)
  row=db.execute("SELECT status,job_id,bank_id,document_id FROM memory_engine_jobs WHERE source_id=%s",(SOURCE,)).fetchone()
  if row and row[0]=='cleanup':
   status,job,bank,document=row
   assert engine.operation(bank,job)=='completed', 'retain did not complete successfully'
   response=requests.post(engine.root+'/'+bank+'/memories/recall',json={'query':'Амбра-47','max_tokens':1500},timeout=90)
   response.raise_for_status()
   assert any(hit.get('document_id')==document for hit in response.json()['results']), 'raw engine fact was not found'
   for _ in range(180):
    run_once(db,engine)
    if db.execute("SELECT status FROM memory_engine_jobs WHERE job_id=%s",(job,)).fetchone()[0]=='cleaned': break
    time.sleep(1)
   else: raise RuntimeError('late document cleanup did not finish')
   response=requests.post(engine.root+'/'+bank+'/memories/recall',json={'query':'Амбра-47','max_tokens':1500},timeout=90)
   response.raise_for_status()
   assert all(hit.get('document_id')!=document for hit in response.json()['results']), 'raw engine fact survived cleanup'
   print('completed, raw fact observed, cleaned',flush=True)
   break
  if row and row[0]=='cleaned': raise RuntimeError('cleanup occurred before raw verification')
  time.sleep(1)
 else: raise RuntimeError('worker did not finish the late operation')
'''.replace('SOURCE',repr(fact['source']['id']))
                (control/'armed').touch()
                worker = subprocess.Popen([*compose,'exec','-T','-e','HINDSIGHT_FENCE_DATABASE_URL='+env['HINDSIGHT_DATABASE_URL'],'memory','python','-c',script],
                                           env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                for _ in range(180):
                    if (control/'started').exists():
                        break
                    if (control/'provider-payment-required').exists():
                        raise RuntimeError('model provider returned HTTP 402')
                    if worker.poll() is not None or relay.poll() is not None:
                        raise RuntimeError('worker or relay stopped before retain reached the model')
                    time.sleep(1)
                else:
                    raise RuntimeError('retain did not reach the model')
                query = ("import psycopg; c=psycopg.connect(''); "
                         "print(c.execute('SELECT status FROM memory_engine_jobs WHERE source_id=%s',(%r,)).fetchone()[0])"
                         % ('%s', fact['source']['id']))
                state = call('exec','-T','memory','python','-c',query,capture_output=True,text=True).stdout.strip()
                if state not in ('submitting','polling'):
                    raise RuntimeError('model gate did not correspond to an active retain')
                independent = request(base+f'sessions/{session}/commands',{'op':'remember','area':'relation',
                    'write_ref':opened['write_ref'],'fact':{'field':'instrument','kind':'stated_fact','value':'гитара'},
                    'basis':{'inline':{'id':'synthetic-instrument','rev':1,'speaker':'u7','origin':'form',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text',
                    'text':'Я играю на гитаре.'}}},auth,'instrument')
                target = {'record_id':fact['record_id']} if forget_target == 'record' else {'source':fact['source']}
                forgotten = request(base+f'sessions/{session}/commands',{'op':'forget','area':'relation',
                    'if_version':independent['stamp']['version'],'target':target},auth,'forget')
                retain_revocation_ack = time.monotonic()
                body = {'purpose':'direct_answer','query':'Амбра-47','budget':{'tokens':512,'encoding':'o200k_base'},
                        'min_version':forgotten['stamp']['version']}
                assert 'Амбра-47' not in request(base+f'sessions/{session}/context',body,auth)['rendered']
                (control/'release').touch()
                output,error = wait_worker(worker, worker_timeout, control)
                if worker.returncode or 'cleaned' not in output:
                    raise RuntimeError('worker did not complete late retain and cleanup: ' + error[-1000:])
                print(f'retain revocation acknowledgement to observed cleanup: '
                      f'{time.monotonic() - retain_revocation_ack:.3f} seconds', flush=True)
                assert 'Амбра-47' not in request(base+f'sessions/{session}/context',body,auth)['rendered']
                independent_packet = request(base+f'sessions/{session}/context',
                    {'purpose':'direct_answer','query':'гитара','budget':{'tokens':512,'encoding':'o200k_base'}},auth)
                assert 'гитар' in independent_packet['rendered'], 'independent fact did not survive revocation'
                print('late retain and cleanup verified for '+forget_target+'; independent fact preserved', flush=True)
                publish = '''import time, psycopg
from services.memory.engine_worker import run_once
from services.memory.hindsight import Hindsight
with psycopg.connect('',autocommit=True) as db:
 for i in range(180):
  run_once(db,Hindsight('http://hindsight:8888'))
  row=db.execute("SELECT status FROM memory_engine_jobs WHERE source_id=%s",(SOURCE,)).fetchone()
  if row and row[0]=='published': break
  time.sleep(1)
 else: raise RuntimeError('independent source was not indexed')
'''.replace('SOURCE',repr(independent['source']['id']))
                call('exec','-T','memory','python','-c',publish,timeout=200,stdout=subprocess.DEVNULL)
                search = {'purpose':'direct_answer','lookup':{'query':'шестиструнный музыкальный инструмент'}}
                found = request(base+f'sessions/{session}/recall',search,auth)
                assert any('гитар' in hit['text'] for hit in found['hits']), 'semantic search did not resolve local source'
                other = request(base+'sessions',{'client_session':'real-retain-race',
                    'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}},'bootstrap-b','open')
                assert not request(base+f"sessions/{other['session_id']}/recall",search,'bootstrap-b')['hits']
                packet = request(base+f'sessions/{session}/context',{'purpose':'direct_answer',
                    'query':'шестиструнный музыкальный инструмент','budget':{'tokens':512,'encoding':'o200k_base'}},auth)
                assert 'гитар' in packet['rendered']
                snapshot = '''import time, psycopg
from services.memory.engine_windows import capture_window
from services.memory.engine_window_worker import enqueue_window,run_window_once
from services.memory.hindsight import Hindsight
with psycopg.connect('',autocommit=True) as db:
 with db.transaction():
  app,tenant,user,persona,bank=db.execute("SELECT app_id,tenant_id,user_id,persona_id,bank_id FROM memory_engine_jobs WHERE source_id=%s",(SOURCE,)).fetchone()
  window=capture_window(db,(app,tenant,user,persona),bank)
  assert window and enqueue_window(db,window)
 for i in range(180):
  run_window_once(db,Hindsight('http://hindsight:8888'))
  row=db.execute("SELECT status,snapshot_bank,consolidation_operation,summary_operation FROM memory_engine_window_runs WHERE window_id=%s",(window,)).fetchone()
  if row[0]=='summarized':
   assert Hindsight('http://hindsight:8888').operation(row[1],row[2])=='completed'
   assert Hindsight('http://hindsight:8888').operation(row[1],row[3])=='completed'
   assert Hindsight('http://hindsight:8888').summary(row[1])
   print(window,flush=True)
   break
  time.sleep(1)
 else: raise RuntimeError('snapshot summary did not complete')
'''.replace('SOURCE',repr(independent['source']['id']))
                window = call('exec','-T','memory','python','-c',snapshot,timeout=200,capture_output=True,text=True).stdout.strip()
                assert window.startswith('window-')
                print('semantic search and authorized summary verified', flush=True)
                if env.get('HINDSIGHT_SKIP_EXTRACTION_PROBE') != '1':
                    extract_probe = '''import psycopg
from services.memory.hindsight import Hindsight
from services.memory.profile_extraction import extract_candidates
with psycopg.connect('') as db:
 bank=db.execute("SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s",(WINDOW,)).fetchone()[0]
fields=[{'field':'music.instrument','value_type':'string','purpose':'fact','allowed_values':[],
         'accept_hypothesis':False,'action_axis':None}]
engine = Hindsight('http://hindsight:8888')
original_request = engine._request
def instrumented_request(method, path, body):
 value = original_request(method, path, body)
 if path.endswith('/reflect') and isinstance(value, dict) and isinstance(value.get('text'), str):
  text = value['text'].strip()
  import json, sys
  try: json.loads(text); shape = 'valid-json'
  except json.JSONDecodeError:
   shape = 'fenced' if text.startswith('```') else ('object-prefix' if text.startswith('{') else 'other')
  print('DIAGNOSTIC_REFLECT_SHAPE=' + shape, file=sys.stderr, flush=True)
  if shape == 'fenced':
   print('DIAGNOSTIC_FENCE=' + json.dumps({'closed':text.endswith('```'),
         'count':text.count('```'),'header_newline':chr(10) in text[:16],
         'newline_before_close':text.endswith(chr(10)+'```'),'length':len(text)},sort_keys=True),
         file=sys.stderr,flush=True)
 return value
engine._request = instrumented_request
result=extract_candidates(engine,bank,[
 {'id':'synthetic-source','text':'Я играю на гитаре.'},
 {'id':'negative','text':'Я не играю на гитаре.'},
 {'id':'quote','text':'Он сказал: «Я играю на гитаре».'},
 {'id':'other','text':'Я видел, что коллега играет на гитаре.'},
 {'id':'past','text':'Раньше я играл на гитаре.'}],fields)
assert ('synthetic-source' in result and result['synthetic-source'][0]['field']=='music.instrument'
        and result['synthetic-source'][0]['kind']=='stated_fact'), 'direct fact missing'
assert set(result)=={'synthetic-source'}, 'unsupported source promoted'
print('real profile candidate extracted',flush=True)
'''.replace('WINDOW',repr(window))
                    # The relay writes only call IDs, routes and provider usage;
                    # measure this operation separately from startup and retain.
                    usage_log=control/'relay.log'
                    offset=usage_log.stat().st_size
                    extraction_started=time.monotonic()
                    extraction_error = None
                    try:
                        extracted = call('exec','-T','memory','python','-c',extract_probe,timeout=180,
                                         capture_output=True,text=True).stdout.strip()
                    except subprocess.CalledProcessError as error:
                        extracted = None
                        extraction_error = error
                    elapsed=time.monotonic()-extraction_started
                    with usage_log.open('rb') as usage_file:
                        usage_file.seek(offset)
                        events=[json.loads(line) for line in usage_file if line.startswith(b'{')]
                    starts=[item for item in events if item.get('event')=='start']
                    responses=[item for item in events if item.get('event')=='response']
                    usage=[item.get('usage') for item in responses]
                    costs=[u.get('cost') if isinstance(u,dict) else None for u in usage]
                    complete=(bool(starts) and len(starts)==len(responses)
                              and all(isinstance(cost,(int,float)) and not isinstance(cost,bool) for cost in costs))
                    print(json.dumps({'profile_extraction_measurement':{
                        'model':env['HINDSIGHT_LLM_MODEL'],'synthetic_sources':5,'fields':1,
                        'elapsed_seconds':round(elapsed,3),'model_calls_started':len(starts),
                        'model_calls_completed':len(responses),
                        'prompt_tokens':sum(u.get('prompt_tokens',0) for u in usage if isinstance(u,dict)),
                        'completion_tokens':sum(u.get('completion_tokens',0) for u in usage if isinstance(u,dict)),
                        'reported_cost_usd':round(sum(costs),8) if complete else None,
                        'cost_complete':complete}},ensure_ascii=False),flush=True)
                    if extraction_error is not None:
                        safe_diagnostics = ('direct fact missing', 'unsupported source promoted')
                        matched = next((name for name in safe_diagnostics if name in extraction_error.stderr), None)
                        if matched is None:
                            import re
                            names = re.findall(r'^([A-Za-z][A-Za-z0-9_.]*(?:Error|Exception))(?::|$)',
                                               extraction_error.stderr, flags=re.MULTILINE)
                            frame = re.findall(r'File "[^"]*/services/memory/hindsight.py", line (\d+), in ([A-Za-z_]+)', extraction_error.stderr)
                            location = (' at ' + frame[-1][1] + ':' + frame[-1][0]) if frame else ''
                            shapes = re.findall(r'^DIAGNOSTIC_REFLECT_SHAPE=(valid-json|fenced|object-prefix|other)$', extraction_error.stderr, re.MULTILINE)
                            fences = re.findall(r'^DIAGNOSTIC_FENCE=(\{[^\n]+\})$', extraction_error.stderr, re.MULTILINE)
                            matched = 'extraction process failed: ' + (names[-1] if names else 'unknown error') + location + ('; reflect=' + ','.join(shapes) if shapes else '') + ('; fence=' + ','.join(fences) if fences else '')
                        raise RuntimeError(matched) from None
                    assert extracted == 'real profile candidate extracted'
                    print('real profile extraction verified', flush=True)
                    if env.get('PROFILE_NORMALIZE_PROBE') == '1':
                        normalized_probe = '''import psycopg
from services.memory.hindsight import Hindsight
from services.memory.profile_extraction import extract_candidates, normalize_candidates
with psycopg.connect('') as db:
 bank=db.execute("SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s",(WINDOW,)).fetchone()[0]
fields=[{'field':'communication.length','value_type':'string','purpose':'preference',
         'allowed_values':['brief','detailed'],'accept_hypothesis':False,'action_axis':None}]
sources=[{'id':'positive','text':'Я предпочитаю короткие ответы.'},
         {'id':'negative','text':'Я не предпочитаю короткие ответы.'}]
result=extract_candidates(Hindsight('http://hindsight:8888'),bank,sources,fields)
assert set(result)=={'positive'}, 'normalization source missing or unsafe'
facts=normalize_candidates(sources[0]['text'],result['positive'],fields)
assert len(facts)==1 and facts[0]['value']=='brief' and facts[0]['kind']=='stated_preference', 'normalization did not match'
print('real enum normalization verified',flush=True)
'''.replace('WINDOW',repr(window))
                        result = call('exec','-T','memory','python','-c',normalized_probe,timeout=180,
                                      capture_output=True,text=True).stdout.strip()
                        assert result == 'real enum normalization verified'
                        print(result, flush=True)
                    if env.get('PROFILE_EXTRACT_PROBE_ONLY') == '1':
                        if env.get('HINDSIGHT_REFLECT_NO_REASONING') == '1':
                            if 'PILOT_REFLECT_REASONING_DISABLED' not in (control/'relay.log').read_text():
                                raise RuntimeError('reflect reasoning setting was not observed at relay')
                            print('Hindsight reflect disabled reasoning reached provider relay', flush=True)
                        print('real profile candidate extracted', flush=True)
                        return
                summary_packet = request(base+f'sessions/{session}/context',{'purpose':'direct_answer',
                    'query':'музыкальный инструмент','budget':{'tokens':2048,'encoding':'o200k_base'}},auth)
                assert any(block['kind']=='summary' for block in summary_packet['blocks']), 'authorized summary missing'
                current_version = forgotten['stamp']['version']
                if env.get('HINDSIGHT_RACE_CORRECTION') == '1':
                    corrected = request(base+f'sessions/{session}/commands',{'op':'revise','area':'relation',
                        'write_ref':opened['write_ref'],'record_id':independent['record_id'],
                        'if_version':current_version,'fact':{'field':'instrument','kind':'stated_fact','value':'альт'},
                        'basis':{'inline':{'id':'synthetic-correction','rev':1,'speaker':'u7','origin':'form',
                        'at':datetime.now(timezone.utc).isoformat(),'modality':'text',
                        'text':'Исправляю: я играю на альте.'}}},auth,'correct-instrument')
                    current_version = corrected['stamp']['version']
                    revised_packet = request(base+f'sessions/{session}/context',{'purpose':'direct_answer',
                        'query':'музыкальный инструмент','budget':{'tokens':2048,'encoding':'o200k_base'},
                        'min_version':current_version},auth)
                    print('correction_context='+json.dumps(revised_packet,ensure_ascii=False),flush=True)
                    exact_packet = request(base+f'sessions/{session}/context',{'purpose':'direct_answer',
                        'query':'альт','budget':{'tokens':2048,'encoding':'o200k_base'},
                        'min_version':current_version},auth)
                    print('correction_exact_context='+json.dumps(exact_packet,ensure_ascii=False),flush=True)
                    changes_packet = request(base+f'sessions/{session}/context',{'purpose':'direct_answer',
                        'view':{'mode':'changes','since_version':forgotten['stamp']['version']},
                        'budget':{'tokens':2048,'encoding':'o200k_base'},'min_version':current_version},auth)
                    print('correction_changes_context='+json.dumps(changes_packet,ensure_ascii=False),flush=True)
                    assert 'гитар' not in revised_packet['rendered'], 'old summary leaked corrected fact'
                    assert 'альт' in revised_packet['rendered'], 'correction missing from topical context before indexing'
                    for packet in (exact_packet, changes_packet):
                        assert 'альт' in packet['rendered'], 'correction missing in immediate context'
                        assert 'гитар' not in packet['rendered'], 'old summary leaked corrected fact'
                    print('immediate exact and changes correction; old summary exclusion verified',flush=True)
                removed = request(base+f'sessions/{session}/commands',{'op':'forget','area':'relation',
                    'if_version':current_version,'target':{'record_id':independent['record_id']}},auth,'forget-instrument')
                after_forget = request(base+f'sessions/{session}/context',{'purpose':'direct_answer',
                    'query':'гитара','budget':{'tokens':512,'encoding':'o200k_base'},
                    'min_version':removed['stamp']['version']},auth)['rendered']
                assert 'гитар' not in after_forget and 'альт' not in after_forget
                if env.get('HINDSIGHT_RACE_CORRECTION') == '1':
                    after_exact = request(base+f'sessions/{session}/context',{'purpose':'direct_answer',
                        'query':'альт','budget':{'tokens':512,'encoding':'o200k_base'},
                        'min_version':removed['stamp']['version']},auth)['rendered']
                    assert 'альт' not in after_exact and 'гитар' not in after_exact
                    print('forgotten correction excluded from exact context',flush=True)
                clean_snapshot = '''import psycopg
from services.memory.engine_window_worker import run_window_once
from services.memory.hindsight import Hindsight
with psycopg.connect('',autocommit=True) as db:
 db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s",(WINDOW,))
 engine=Hindsight('http://hindsight:8888')
 assert run_window_once(db,engine)
 status,bank=db.execute("SELECT status,snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s",(WINDOW,)).fetchone()
 assert status=='cleaned',status
 assert engine._request('GET','/'+bank+'/stats') is None
'''.replace('WINDOW',repr(window))
                call('exec','-T','memory','python','-c',clean_snapshot,timeout=60,stdout=subprocess.DEVNULL)
                # Revoke the isolated window while a real consolidation or
                # summary model call is held in flight.
                race = request(base+f'sessions/{session}/commands',{'op':'remember','area':'relation',
                    'write_ref':opened['write_ref'],'fact':{'field':'club','kind':'stated_fact','value':'Лазурь-82'},
                    'basis':{'inline':{'id':'synthetic-club','rev':1,'speaker':'u7','origin':'form',
                    'at':datetime.now(timezone.utc).isoformat(),'modality':'text',
                    'text':'Название клуба: Лазурь-82.'}}},auth,'club')
                call('exec','-T','memory','python','-c',
                    publish.replace(repr(independent['source']['id']),repr(race['source']['id'])),
                    timeout=200,stdout=subprocess.DEVNULL)
                prepare = '''import sys, time, psycopg
from services.memory.engine_windows import capture_window
from services.memory.engine_window_worker import enqueue_window,run_window_once
from services.memory.hindsight import Hindsight
with psycopg.connect('',autocommit=True) as db:
 with db.transaction():
  app,tenant,user,persona,bank,document=db.execute("SELECT app_id,tenant_id,user_id,persona_id,bank_id,document_id FROM memory_engine_jobs WHERE source_id=%s",(SOURCE,)).fetchone()
  window=capture_window(db,(app,tenant,user,persona),bank)
  assert window and enqueue_window(db,window)
  assert db.execute("""SELECT EXISTS (SELECT 1 FROM memory_engine_window_members m
    JOIN memory_engine_jobs j USING(job_id) WHERE m.window_id=%s AND j.source_id=%s)""",
    (window,SOURCE)).fetchone()[0], 'control source is missing from snapshot manifest'
 for i in range(180):
  run_window_once(db,Hindsight('http://hindsight:8888'))
  row=db.execute("SELECT status,snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s",(window,)).fetchone()
  if row[0]==TARGET:
   engine=Hindsight('http://hindsight:8888')
   assert document in engine.recall_document_ids(row[1],'Лазурь-82'), 'control source is not retrievable in snapshot'
   generic=engine.recall_document_ids(row[1],'Summarize the information in these conversations')
   print('generic_recall_contains_control='+str(document in generic),file=sys.stderr,flush=True)
   print(window,flush=True)
   break
  time.sleep(1)
 else: raise RuntimeError('window did not reach consolidated')
'''.replace('SOURCE',repr(race['source']['id'])).replace('TARGET',repr('consolidated' if race_stage == 'summary' else 'retained'))
                worker = subprocess.Popen([*compose,'exec','-T','-e',
                    'HINDSIGHT_FENCE_DATABASE_URL='+env['HINDSIGHT_DATABASE_URL'],
                    'memory','python','-c',prepare], env=env,stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,text=True)
                prepared_out, prepared_err = wait_worker(worker, 200, control)
                if worker.returncode:
                    raise RuntimeError('snapshot preparation failed: '+prepared_err[-1500:])
                print(prepared_err.strip(),flush=True)
                raced_window = prepared_out.strip()
                assert raced_window.startswith('window-')
                (control/'release').unlink(missing_ok=True)
                (control/'started').unlink(missing_ok=True)
                finish = '''import time, psycopg
from services.memory.engine_window_worker import run_window_once
from services.memory.hindsight import Hindsight
with psycopg.connect('',autocommit=True) as db:
 engine=Hindsight('http://hindsight:8888')
 control_present=None
 summary_preview=''
 for i in range(240):
  run_window_once(db,engine)
  status,bank,operation=db.execute("SELECT status,snapshot_bank,OPERATION FROM memory_engine_window_runs WHERE window_id=%s",(WINDOW,)).fetchone()
  if status=='cleanup':
   assert operation and engine.operation(bank,operation)=='completed', 'summary operation did not complete'
   if SUMMARY:
    summary=engine.summary(bank)
    control_present='Лазурь-82' in summary
    summary_preview=summary[:500]
  if status=='cleaned':
   assert engine._request('GET','/'+bank+'/stats') is None
   print('cleaned', 'control_present='+str(control_present),flush=True)
   if SUMMARY and not control_present:
    print('synthetic_summary_preview='+repr(summary_preview),flush=True)
   break
  time.sleep(1)
 else: raise RuntimeError('late summary was not cleaned')
'''.replace('WINDOW',repr(raced_window)).replace('OPERATION','summary_operation' if race_stage == 'summary' else 'consolidation_operation').replace('SUMMARY',repr(race_stage == 'summary'))
                worker = subprocess.Popen([*compose,'exec','-T','-e','HINDSIGHT_FENCE_DATABASE_URL='+env['HINDSIGHT_DATABASE_URL'],'memory','python','-c',finish],
                    env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                for _ in range(180):
                    if (control/'started').exists():
                        break
                    if worker.poll() is not None or relay.poll() is not None:
                        raise RuntimeError('summary worker stopped before reaching model')
                    time.sleep(1)
                else:
                    raise RuntimeError('summary did not reach model')
                race_target = ({'source': race['source']} if forget_target == 'source'
                               else {'record_id': race['record_id']})
                revoked = request(base+f'sessions/{session}/commands',{'op':'forget','area':'relation',
                    'if_version':race['stamp']['version'],'target':race_target},auth,'forget-club')
                window_revocation_ack = time.monotonic()
                race_query = {'purpose':'direct_answer','query':'Лазурь-82',
                    'budget':{'tokens':1024,'encoding':'o200k_base'},'min_version':revoked['stamp']['version']}
                assert 'Лазурь-82' not in request(base+f'sessions/{session}/context',race_query,auth)['rendered']
                (control/'release').touch()
                print('revoked '+forget_target+' while '+race_stage+' was running; awaiting cleanup', flush=True)
                output,error = wait_worker(worker, worker_timeout, control)
                if worker.returncode or 'cleaned' not in output:
                    raise RuntimeError('late summary cleanup failed: '+error[-1000:])
                print(f'{race_stage} revocation acknowledgement to observed cleanup: '
                      f'{time.monotonic() - window_revocation_ack:.3f} seconds', flush=True)
                assert 'Лазурь-82' not in request(base+f'sessions/{session}/context',race_query,auth)['rendered']
                if race_stage == 'summary' and 'control_present=True' not in output:
                    raise RuntimeError('cleanup completed, but generated summary omitted the synthetic control fact: '+output[-1000:])
                print('Real Hindsight: late deletion during '+race_stage+', semantic isolation, authorized summary and snapshot cleanup: OK')
        finally:
            (control/'release').touch()
            if worker and worker.poll() is None:
                worker.terminate()
            subprocess.run([*compose,'--profile','engine-worker','down','--volumes','--remove-orphans'],
                           env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if relay:
                try:
                    os.killpg(relay.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    relay.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    relay.kill()


if __name__ == '__main__':
    main()
