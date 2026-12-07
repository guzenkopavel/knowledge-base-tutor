"""Disposable HTTP/Compose search experiment using the fixed Russian corpus and a local encoder."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
CORPUS = ROOT / 'KnowledgeBase/discovery/experiments/memory-services/corpus.json'

def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]

def main():
    data = json.loads(CORPUS.read_text())
    token = secrets.token_urlsafe(24)
    embedding_port, memory_port = port(), port()
    env = os.environ.copy()
    env.update(POSTGRES_PASSWORD='test-admin', MEMORY_DB_PASSWORD='test-memory',
        USER_PROFILE_DB_PASSWORD='test-user', AGENT_PROFILE_DB_PASSWORD='test-agent',
        HINDSIGHT_DB_PASSWORD='test-hindsight', PAYLOAD_SECRET='disposable-testing-secret-32-bytes-or-longer',
        HINDSIGHT_DATABASE_URL='postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight',
        HINDSIGHT_LLM_BASE_URL='http://invalid', HINDSIGHT_LLM_MODEL='unused', HINDSIGHT_LLM_API_KEY='unused',
        HINDSIGHT_EMBEDDINGS_BASE_URL='http://invalid', HINDSIGHT_EMBEDDINGS_MODEL='unused',
        HINDSIGHT_EMBEDDINGS_DIMENSIONS='384', HINDSIGHT_EMBEDDINGS_API_KEY='unused',
        MEMORY_PORT=str(memory_port), MEMORY_EMBEDDINGS_URL=f'http://host.docker.internal:{embedding_port}/v1/embeddings',
        MEMORY_EMBEDDINGS_KEY=token, PILOT_GATEWAY_TOKEN=token, OPENROUTER_API_KEY='unused')
    project = 'corpus-vector-' + str(os.getpid())
    compose = ['docker', 'compose', '--project-directory', str(ROOT), '-f', str(ROOT / 'compose.yaml'), '-p', project]
    def run(*args, **kwargs):
        return subprocess.run([*compose, *args], env=env, check=True, **kwargs)
    base = f'http://127.0.0.1:{memory_port}/v1'
    def post(app, path, body, key=None):
        headers = {'Authorization': 'Bearer bootstrap-' + app, 'Content-Type': 'application/json'}
        if key:
            headers['Idempotency-Key'] = key
        req = urllib.request.Request(base + path, headers=headers,
            data=json.dumps(body, ensure_ascii=False).encode())
        with urllib.request.urlopen(req, timeout=40) as response:
            return json.load(response)
    def get(app, path):
        req = urllib.request.Request(base + path, headers={'Authorization': 'Bearer bootstrap-' + app})
        with urllib.request.urlopen(req, timeout=40) as response:
            return json.load(response)
    relay = None
    with tempfile.TemporaryDirectory(prefix='corpus-vector-') as tmp:
        try:
            locked = os.environ.get('LOCKED_IMAGES') == '1'
            if locked:
                lock = Path(tmp) / 'images.json'
                command = ['python3', str(ROOT / 'deploy/lock-images.py')]
                subprocess.run([*command, str(lock)], env=env, check=True)
                subprocess.run([*command, '--verify', str(lock)], env=env, check=True)
                images = json.loads(lock.read_text())['services']
                print('Image lock IDs:', json.dumps(images, sort_keys=True), flush=True)
                compose += ['-f', str(lock)]
            with open(Path(tmp) / 'encoder.log', 'w') as log:
                relay = subprocess.Popen(['uv', 'run', '--offline', '--script',
                    str(ROOT / 'KnowledgeBase/discovery/experiments/memory-services/pilot_gateway.py'),
                    '--port', str(embedding_port)], env=env, stdout=log, stderr=log)
                for _ in range(120):
                    if relay.poll() is not None:
                        raise RuntimeError('local embedding relay failed')
                    try:
                        with socket.create_connection(('127.0.0.1', embedding_port), timeout=.5):
                            break
                    except OSError:
                        time.sleep(1)
                else:
                    raise RuntimeError('local embedding relay did not start')
                run('up', '-d', *(['--no-build', '--pull', 'never'] if locked else ['--build']),
                    '--wait', '--wait-timeout', '180', 'memory', stdout=subprocess.DEVNULL)
                with (ROOT / 'services/common/tests/seed_bootstrap.py').open('rb') as fixture:
                    run('exec', '-T', 'memory', 'python', '-', stdin=fixture, stdout=subprocess.DEVNULL)
                configure = """import hashlib, psycopg
from services.common.register import register
from services.memory.register_contact import register_contact
with psycopg.connect('') as db:
 db.execute('UPDATE applications SET config=jsonb_set(config, %s, %s::jsonb) WHERE app_id IN (%s,%s)',
  ('{embeddings}', '{"enabled":true,"model_revision":"minilm","dimensions":384}', 'a', 'd'))
 db.execute('UPDATE applications SET config=jsonb_set(config,%s,%s::jsonb) WHERE app_id=%s',
  ('{allowed_memory_policies}', '["standard","read-previous","off"]', 'a'))
 cfg=db.execute('SELECT config FROM applications WHERE app_id=%s',('a',)).fetchone()[0]
 for token,principal,allowed in [('bootstrap-corpus','backend',['studio']),('bootstrap-school','school-backend',['school'])]:
  register(db, {'app_id':'a','config_revision':1,'config':cfg,'tenants':['studio','school'],
   'credential':{'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':principal,
   'permissions':['session.open','session.read','event.write','product.policy','memory.search','memory.context',
    'memory.write_explicit','owner.manage','owner.read'],'tenants':allowed}})
 for tenant,principal,user in [('studio','backend','u8'),('school','school-backend','u7')]:
  register_contact(db,{'app_id':'a','tenant':tenant,'principal':principal,'user':user,'persona':'mira',
   'relation':'corpus-'+tenant+'-'+user,'channel':'web','audience':'private',
   'speakers':[{'role':'user','id':user}]})
 register_contact(db,{'app_id':'a','tenant':'studio','principal':'backend','user':'u7','persona':'mira',
  'relation':'relation-a','channel':'telegram','audience':'private',
  'speakers':[{'role':'user','id':'u7'},{'role':'persona','id':'mira'}]})
"""
                run('exec', '-T', 'memory', 'python', '-c', configure, stdout=subprocess.DEVNULL)
                opened = {}
                for app in ('a', 'd'):
                    opened[app] = post(app, '/sessions', {'client_session': 'corpus-vector',
                        'select': {'user': 'u7', 'persona': 'mira', 'channel': 'web', 'audience': 'private'}}, 'open')
                wanted = ('instrument', 'commute', 'usual')
                sources = {}
                now = datetime.now(timezone.utc).isoformat()
                for item in data['sources']:
                    if item['scope'] != 'mira' or item['id'] not in wanted:
                        continue
                    result = post('a', '/sessions/' + opened['a']['session_id'] + '/commands',
                        {'op': 'remember', 'area': 'relation', 'write_ref': opened['a']['write_ref'],
                         'fact': {'field': item['id'], 'kind': 'stated_fact', 'value': item['text']},
                         'basis': {'inline': {'id': item['id'], 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                           'at': now, 'modality': 'text', 'text': item['text']}}}, item['id'])
                    sources[item['id']] = result['source']
                competitor = 'Какой струнный инструмент я выбрала для ансамбля?'
                foreign = post('d', '/sessions/' + opened['d']['session_id'] + '/commands',
                    {'op': 'remember', 'area': 'relation', 'write_ref': opened['d']['write_ref'],
                     'fact': {'field': 'competitor', 'kind': 'stated_fact', 'value': competitor},
                     'basis': {'inline': {'id': 'competitor', 'rev': 1, 'speaker': 'u7', 'origin': 'form',
                       'at': now, 'modality': 'text', 'text': competitor}}}, 'competitor')
                run('up', '-d', *(['--no-build', '--pull', 'never'] if locked else []),
                    'memory-embedding-worker', stdout=subprocess.DEVNULL)
                if locked:
                    for service in ('postgres', 'memory', 'memory-embedding-worker'):
                        container=run('ps','-q',service,capture_output=True,text=True).stdout.strip()
                        actual=subprocess.run(['docker','inspect','-f','{{.Image}}',container],
                            check=True,capture_output=True,text=True).stdout.strip()
                        assert actual == images[service]['image'], (service, actual, images[service])
                sql = """import psycopg
with psycopg.connect('') as db:
 print(db.execute('SELECT count(*) FROM memory_source_embeddings e JOIN memory_engine_jobs j ON j.job_id=e.job_id WHERE j.app_id IN (%s,%s)', ('a','d')).fetchone()[0])
"""
                for _ in range(90):
                    count = run('exec', '-T', 'memory', 'python', '-c', sql, capture_output=True, text=True).stdout.strip()
                    if count == '4':
                        break
                    time.sleep(1)
                else:
                    raise RuntimeError('embedding worker did not index all sources')
                session = '/sessions/' + opened['a']['session_id']
                observed = {}
                for query in data['queries']:
                    if query['id'] not in ('literal_instrument', 'literal_commute', 'literal_preference',
                        'semantic_instrument', 'semantic_commute', 'semantic_preference', 'unknown_birthplace'):
                        continue
                    result = post('a', session + '/recall', {'purpose': 'direct_answer',
                        'lookup': {'query': query['query']}})
                    observed[query['id']] = [hit['evidence']['ref']['id'] for hit in result['hits']]
                    expected = [sources[name.split('@')[0]]['id'] for name in query['want']]
                    print(json.dumps({'case': query['id'], 'expected_found': all(x in observed[query['id']] for x in expected),
                        'count': len(observed[query['id']]), 'unknown_empty': not observed[query['id']] if not expected else None}), flush=True)
                    if expected:
                        assert all(x in observed[query['id']] for x in expected), query['id']
                for source in sources.values():
                    exact = post('a', session + '/recall', {'purpose': 'direct_answer', 'lookup': {'by_refs': [source]}})
                    assert any(hit['evidence']['ref'] == source for hit in exact['hits']), exact
                packet = post('a', session + '/context', {'purpose': 'direct_answer',
                    'query': competitor, 'turn_id': 'corpus-question',
                    'budget': {'tokens': 2048, 'encoding': 'o200k_base'}})
                assert any(any(e['ref'] == sources['instrument'] for e in block['evidence'])
                           for block in packet['blocks']), packet
                assert not any(any(e['ref'] == foreign['source'] for e in block['evidence'])
                               for block in packet['blocks']), packet
                unknown = next(item['query'] for item in data['queries'] if item['id'] == 'unknown_birthplace')
                empty = post('a', session + '/context', {'purpose': 'direct_answer', 'query': unknown,
                    'turn_id': 'corpus-unknown', 'budget': {'tokens': 2048, 'encoding': 'o200k_base'}})
                assert not empty['blocks'], empty
                assert not post('d', '/sessions/' + opened['d']['session_id'] + '/recall',
                    {'purpose': 'direct_answer', 'lookup': {'by_refs': [sources['instrument']]}})['hits']
                assert foreign['source']['id'] not in observed['semantic_instrument'], observed
                assert not observed['unknown_birthplace'], 'unanswerable query returned unrelated evidence'
                def cutover_event(revision, text):
                    return {'write_ref': opened['a']['write_ref'],
                        'policy_epoch': opened['a']['stamp']['policy_epoch'],
                        'branch_rev': opened['a']['stamp']['branch_rev'],
                        'event': {'meta': {'event_id': 'cutover-event-' + str(revision),
                            'source_id': 'cutover-event', 'source_rev': revision,
                            'turn_id': 'cutover-turn', 'speaker': 'u7', 'role': 'user',
                            'origin': 'conversation', 'at': now, 'modality': 'text'},
                            'data': {'kind': 'message', 'stage': 'final_input', 'text': text}}}
                original = post('a', session + '/events', cutover_event(1, 'Я занимаюсь керамикой'),
                                'cutover-event-1')
                cutoff=run('exec','-T','memory','python','-c',
                    "import psycopg; c=psycopg.connect(''); print(c.execute('SELECT clock_timestamp()').fetchone()[0].isoformat())",
                    capture_output=True,text=True).stdout.strip()
                # Exercise the cutover path over the actual Compose HTTP API.
                # The two version labels intentionally use the same local
                # encoder; this verifies migration, not model quality.
                stage = '''import psycopg
with psycopg.connect('') as db:
 db.execute("""UPDATE applications SET config_revision=config_revision+1,
  config=jsonb_set(config,'{embeddings,staged}',%s::jsonb) WHERE app_id='a'""",
  ('{"model_revision":"minilm-next","dimensions":384}',))
'''
                run('exec','-T','memory','python','-c',stage,stdout=subprocess.DEVNULL)
                staged_count = '''import psycopg
with psycopg.connect('') as db:
 print(db.execute("""SELECT count(*) FROM memory_source_embeddings e JOIN memory_engine_jobs j
   ON j.job_id=e.job_id WHERE j.app_id='a' AND e.model_revision='minilm-next'""").fetchone()[0])
'''
                for _ in range(120):
                    count=run('exec','-T','memory','python','-c',staged_count,capture_output=True,text=True).stdout.strip()
                    if count=='4':
                        break
                    time.sleep(1)
                else:
                    raise RuntimeError('staged index did not reach the expected corpus')
                corrected = post('a', session + '/events', cutover_event(2, 'Я занимаюсь гончарным делом'),
                                 'cutover-event-2')
                # Revoke after the new index has already captured the source.
                # Both the cutover and rollback must reopen current authority,
                # rather than trusting an embedding from either index.
                removed = post('a', session + '/commands', {'op': 'forget', 'area': 'relation',
                    'if_version': corrected['stamp']['version'], 'target': {'source': sources['usual']}},
                    'forget-before-cutover')
                assert removed['stamp']['version'] > corrected['stamp']['version'], removed
                def removed_is_hidden():
                    result = post('a', session + '/recall', {'purpose': 'direct_answer',
                        'lookup': {'by_refs': [sources['usual']]}})
                    assert not result['hits'], result
                    result = post('a', session + '/recall', {'purpose': 'direct_answer',
                        'lookup': {'query': next(q['query'] for q in data['queries']
                                             if q['id'] == 'semantic_preference')}})
                    assert all(hit['evidence']['ref']['id'] != sources['usual']['id']
                               for hit in result['hits']), result
                removed_is_hidden()
                def correction_is_current():
                    result = post('a', session + '/recall', {'purpose': 'direct_answer',
                        'lookup': {'by_refs': [corrected['source']]}})
                    assert [hit['text'] for hit in result['hits']] == ['Я занимаюсь гончарным делом'], result
                    assert corrected['source']['id'] == original['source']['id'], corrected
                    assert corrected['source']['rev'] == 2, corrected
                    historical=post('a',session+'/recall',{'purpose':'direct_answer',
                        'lookup':{'query':'керамикой'},'view':{'mode':'known','known_at':cutoff}})
                    assert [hit['text'] for hit in historical['hits']
                            if hit['evidence']['ref']['id']==original['source']['id']]==['Я занимаюсь керамикой'], historical
                    replay=post('a',session+'/events',cutover_event(1,'Я занимаюсь керамикой'),'cutover-event-1')
                    assert replay==original,(replay,original)
                correction_is_current()
                def semantic_instrument():
                    result=post('a',session+'/recall',{'purpose':'direct_answer','lookup':{'query':competitor}})
                    assert sources['instrument']['id'] in [hit['evidence']['ref']['id'] for hit in result['hits']],result
                    assert foreign['source']['id'] not in [hit['evidence']['ref']['id'] for hit in result['hits']],result
                semantic_instrument()
                for _ in range(120):
                    report=json.loads(run('exec','-T','memory','python','-m','services.memory.embedding_coverage','a',
                        capture_output=True,text=True).stdout)
                    if report['complete_at_observation'] and report['eligible']==3 and report['indexed']==3:
                        break
                    time.sleep(1)
                else:
                    raise AssertionError(('revised staged index did not become complete',report))
                switched=json.loads(run('exec','-T','memory','python','-m','services.memory.embedding_cutover','a','2',
                    capture_output=True,text=True).stdout)
                assert switched['active']['model_revision']=='minilm-next',switched
                semantic_instrument()
                removed_is_hidden()
                correction_is_current()
                rolled=json.loads(run('exec','-T','memory','python','-m','services.memory.embedding_cutover','a',
                    str(switched['config_revision']),capture_output=True,text=True).stdout)
                assert rolled['active']['model_revision']=='minilm',rolled
                semantic_instrument()
                removed_is_hidden()
                correction_is_current()
                neighbor = '''import psycopg
with psycopg.connect('') as db:
 print(db.execute("SELECT config->'embeddings'->>'model_revision' FROM applications WHERE app_id='d'").fetchone()[0])
'''
                assert run('exec','-T','memory','python','-c',neighbor,capture_output=True,text=True).stdout.strip()=='minilm'
                print('Compose semantic model cutover and rollback after correction and revocation: OK',flush=True)
                telegram = post('a', '/sessions', {'client_session': 'corpus-telegram',
                    'select': {'user': 'u7', 'persona': 'mira', 'channel': 'telegram', 'audience': 'private'}}, 'open-telegram')
                telegram_recall = post('a', '/sessions/' + telegram['session_id'] + '/recall',
                    {'purpose': 'direct_answer', 'lookup': {'by_refs': [sources['instrument']]}})
                assert any(hit['evidence']['ref'] == sources['instrument'] for hit in telegram_recall['hits']), telegram_recall
                telegram_event = {'write_ref': telegram['write_ref'], 'policy_epoch': telegram['stamp']['policy_epoch'],
                    'branch_rev': telegram['stamp']['branch_rev'], 'event': {'meta': {'event_id': 'tg-only',
                    'source_id': 'tg-only', 'source_rev': 1, 'turn_id': 'tg-turn', 'speaker': 'u7',
                    'role': 'user', 'origin': 'conversation', 'at': now, 'modality': 'text'},
                    'data': {'kind': 'message', 'stage': 'final_input', 'text': 'Сообщение канала Telegram'}}}
                post('a', '/sessions/' + telegram['session_id'] + '/events', telegram_event, 'tg-only')
                telegram_tail = get('a', '/sessions/' + telegram['session_id'] + '/state')['tail']
                web_tail = get('a', session + '/state')['tail']
                assert [x['event']['meta']['source_id'] for x in telegram_tail] == ['tg-only'], telegram_tail
                assert all(x['event']['meta']['source_id'] != 'tg-only' for x in web_tail), web_tail
                # Reproduce the corpus boundaries with live commit times. The
                # original subject dates are kept, while the knowledge cutoff
                # is sampled between the actual HTTP commits.
                def scoped_open(app, client, user, persona):
                    return post(app, '/sessions', {'client_session':client, 'select':{'user':user,
                        'persona':persona,'channel':'web','audience':'private'}}, 'open-'+client)
                vera = scoped_open('a','corpus-vera','u7','literary')
                other_user = scoped_open('a','corpus-ira','u8','mira')
                other_tenant = scoped_open('school','corpus-school','u7','mira')
                assert other_tenant['scope']['tenant'] == 'school'
                def corpus_source(scope, source_id):
                    return next(x for x in data['sources'] if x['scope']==scope and x['id']==source_id and x['rev']==1)
                def save(app, opened_session, scope, source_id):
                    item=corpus_source(scope,source_id)
                    return post(app,'/sessions/'+opened_session['session_id']+'/commands',
                        {'op':'remember','area':'relation','write_ref':opened_session['write_ref'],
                         'fact':{'field':source_id,'kind':'stated_fact','value':item['text']},
                         'basis':{'inline':{'id':source_id,'rev':1,'speaker':opened_session['scope']['user'],
                          'origin':'form','at':item['at'],'modality':'text','text':item['text']}}},'save-'+scope+'-'+source_id)
                scoped = {'vera':('a',vera,save('a',vera,'vera','locker')),
                          'other_user':('a',other_user,save('a',other_user,'other_user','instrument')),
                          'other_tenant':('school',other_tenant,save('school',other_tenant,'other_tenant','instrument'))}
                for scope,(app,subject,receipt) in scoped.items():
                    path='/sessions/'+subject['session_id']
                    own=post(app,path+'/recall',{'purpose':'direct_answer','lookup':{'by_refs':[receipt['source']]}})
                    assert [hit['text'] for hit in own['hits']]==[corpus_source(scope,'locker' if scope=='vera' else 'instrument')['text']], own
                    foreign_exact=post(app,path+'/recall',{'purpose':'direct_answer','lookup':{'by_refs':[sources['commute' if scope=='vera' else 'instrument']]}})
                    assert not foreign_exact['hits'], (scope,foreign_exact)
                    wrong=post('a',session+'/recall',{'purpose':'direct_answer','lookup':{'by_refs':[receipt['source']]}})
                    assert not wrong['hits'], (scope,wrong)
                old = corpus_source('mira','audition')
                new = next(x for x in data['sources'] if x['scope']=='mira' and x['id']=='audition' and x['rev']==2)
                base_write={'write_ref':opened['a']['write_ref'],'policy_epoch':opened['a']['stamp']['policy_epoch'],
                            'branch_rev':opened['a']['stamp']['branch_rev']}
                def event(item,event_id,revision):
                    return base_write | {'event':{'meta':{'event_id':event_id,'source_id':item['id'],'source_rev':revision,
                        'turn_id':'corpus-audition','speaker':'u7','role':'user','origin':'conversation',
                        'at':item['at'],'modality':'text'},'data':{'kind':'message','stage':'final_input','text':item['text']}}}
                first=post('a',session+'/events',event(old,'audition-1',1),'audition-1')
                cutoff=datetime.now(timezone.utc).isoformat()
                revised=post('a',session+'/events',event(new,'audition-2',2),'audition-2')
                live=post('a',session+'/recall',{'purpose':'direct_answer','lookup':{'query':'прослушивание'}})
                assert [hit['text'] for hit in live['hits'] if hit['evidence']['ref']['id']==first['source']['id']]==[new['text']], live
                past=post('a',session+'/recall',{'purpose':'direct_answer','lookup':{'query':'прослушивание'},
                    'view':{'mode':'known','known_at':cutoff}})
                assert [hit['text'] for hit in past['hits'] if hit['evidence']['ref']['id']==first['source']['id']]==[old['text']], past
                locker=save('a',opened['a'],'mira','locker')
                before_forget=datetime.now(timezone.utc).isoformat()
                forgotten=post('a',session+'/commands',{'op':'forget','area':'relation',
                    'if_version':locker['stamp']['version'],'target':{'source':locker['source']}},'forget-locker')
                old_locker=post('a',session+'/recall',{'purpose':'direct_answer','lookup':{'by_refs':[locker['source']]},
                    'view':{'mode':'known','known_at':before_forget}})
                assert not old_locker['hits'], old_locker
                # A pause must reject both live ingestion and later backfill.
                disabled=post('corpus',session+'/commands',{'op':'set_policy','policy_ref':'read-previous',
                    'if_version':forgotten['stamp']['version']},'corpus-disable')
                pause=corpus_source('mira','pause') | {'at':datetime.now(timezone.utc).isoformat()}
                attempted=event(pause,'pause-1',1)
                def failure(body,key):
                    try:
                        post('a',session+'/events',body,key)
                        raise AssertionError('paused event was accepted')
                    except urllib.error.HTTPError as exc:
                        return exc.code,json.load(exc)['code']
                assert failure(attempted,'pause-live')[1]=='memory_disabled'
                enabled=post('corpus',session+'/commands',{'op':'set_policy','policy_ref':'standard',
                    'if_version':disabled['stamp']['version']},'corpus-enable')
                attempted['write_ref']=enabled['write_ref']
                attempted['policy_epoch']=enabled['stamp']['policy_epoch']
                assert failure(attempted,'pause-backfill')[1]=='stale_context'
                replay=post('a',session+'/recall',{'purpose':'direct_answer','lookup':{'query':'нефритовая флейта'}})
                assert not any('нефритов' in hit['text'] for hit in replay['hits']), replay
                print('Fixed corpus: temporal revisions, pause, revocation and scope boundaries: OK', flush=True)
                print('Fixed corpus semantic subset: local embedding worker, real HTTP and isolation: OK', flush=True)
        finally:
            if relay is not None:
                relay.terminate()
                relay.wait(timeout=15)
            subprocess.run([*compose, '--profile', 'embedding-worker', 'down', '-v', '--remove-orphans'], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

if __name__ == '__main__':
    main()
