"""Controlled recovery across Memory HTTP, its PostgreSQL and real Hindsight."""
from datetime import datetime, timezone
import os
from uuid import uuid4

import psycopg
import requests

from services.memory.engine_queue import register_outbox, source_state
from services.memory.engine_window_worker import enqueue_window, run_window_once
from services.memory.engine_windows import capture_window, store_window
from services.memory.hindsight import Hindsight

base = 'http://127.0.0.1:8000/v1'
auth = {'Authorization': 'Bearer bootstrap-a'}
engine = Hindsight('http://hindsight:8888')
assert os.environ.get('HINDSIGHT_FENCE_DATABASE_URL')


def post(path, body, key):
    response = requests.post(base + path, json=body, headers=auth | {'Idempotency-Key':key}, timeout=20)
    response.raise_for_status()
    return response.json()


with psycopg.connect('', autocommit=True) as db:
    for persona, stage, forget in (('mira', 'consolidation_submitting', False),
                                    ('literary', 'summary_submitting', True)):
        opened = post('/sessions', {'client_session':'fence-' + persona,
            'select':{'user':'u7','persona':persona,'channel':'web','audience':'private'}}, 'open-' + persona)
        session = opened['session_id']
        fact = post('/sessions/' + session + '/commands', {
            'op':'remember','area':'relation','write_ref':opened['write_ref'],
            'fact':{'field':'synthetic','kind':'stated_fact','value':'window-fence-' + persona},
            'basis':{'inline':{'id':'fence-source-' + persona,'rev':1,'speaker':'u7','origin':'form',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'window-fence-' + persona}}},
            'remember-' + persona)
        while register_outbox(db):
            pass
        row = db.execute('''SELECT job_id,app_id,tenant_id,user_id,persona_id,bank_id
          FROM memory_engine_jobs WHERE source_id=%s''', (fact['source']['id'],)).fetchone()
        assert row, 'source was not registered in engine outbox'
        job, app, tenant, user, actual_persona, source_bank = row
        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE job_id=%s", (job,))
        with db.transaction():
            state,_,epoch,authority=source_state(db,job,with_authority=True)
            assert state=='eligible'
            db.execute('''UPDATE memory_engine_jobs SET policy_epoch=%s,
              scope_grant_generation=%s,speaker_grant_generation=%s WHERE job_id=%s''',
              (epoch,*authority,job))
            window = capture_window(db, (app, tenant, user, actual_persona), source_bank, 1)
            assert enqueue_window(db, window)
        old_bank = db.execute('SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',
                              (window,)).fetchone()[0]
        # The preceding snapshot-retain has already completed at these stages.
        # This fixture does not claim to exercise that earlier stage.
        engine._request('PUT', '/' + old_bank, {})
        db.execute('''UPDATE memory_engine_window_runs SET status=%s,next_attempt=clock_timestamp()
          WHERE window_id=%s''', (stage,window))
        if forget:
            revoked = post('/sessions/' + session + '/commands', {'op':'forget','area':'relation',
                'if_version':fact['stamp']['version'],'target':{'record_id':fact['record_id']}}, 'forget-' + persona)
            context = post('/sessions/' + session + '/context', {'purpose':'direct_answer',
                'query':'window-fence-' + persona,'budget':{'tokens':512,'encoding':'o200k_base'},
                'min_version':revoked['stamp']['version']}, 'context-' + persona)
            assert 'window-fence-' + persona not in context['rendered']
            # A real connection refusal at the fence boundary must not be
            # mistaken for retirement or permit deletion of the old bank.
            fence_url = os.environ['HINDSIGHT_FENCE_DATABASE_URL']
            try:
                os.environ['HINDSIGHT_FENCE_DATABASE_URL'] = 'postgresql://127.0.0.1:1/unavailable?connect_timeout=1'
                assert run_window_once(db, engine)
            finally:
                os.environ['HINDSIGHT_FENCE_DATABASE_URL'] = fence_url
            assert db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',
                              (window,)).fetchone() == ('retiring',)
            with psycopg.connect(fence_url) as hindsight:
                assert hindsight.execute('SELECT 1 FROM public.banks WHERE bank_id=%s',
                                         (old_bank,)).fetchone() == (1,)
                assert not hindsight.execute('''SELECT 1 FROM public.companion_retired_banks
                  WHERE bank_id=%s AND retired_at IS NOT NULL''',(old_bank,)).fetchone()
            db.execute('UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp() WHERE window_id=%s',
                       (window,))
            print('Fence connection refusal preserved retiring state and the old bank')
        assert run_window_once(db, engine)
        status, retry = db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',
                                   (window,)).fetchone()
        assert (status,retry) == ('cleanup',not forget), (status,retry)
        assert run_window_once(db, engine)
        status,new_bank = db.execute('SELECT status,snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',
                                     (window,)).fetchone()
        assert status == ('cleaned' if forget else 'ready'), status
        if not forget:
            retry_window = window
            assert new_bank != old_bank
            # Confirm that the longer retry identifier is accepted by the
            # pinned engine as well as by Memory's fence adapter.
            engine._request('PUT', '/' + new_bank, {})
            engine.delete_bank(new_bank)
        with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
            assert hindsight.execute('SELECT retired_at IS NOT NULL FROM public.companion_retired_banks WHERE bank_id=%s',
                                     (old_bank,)).fetchone() == (True,)
            assert not hindsight.execute('SELECT 1 FROM public.banks WHERE bank_id=%s',(old_bank,)).fetchone()
        print('Memory HTTP and worker recovered', persona, stage, 'revoked' if forget else 'retry')

    # Reuse the allowed synthetic window with distinct banks to exercise
    # missing receipts after each of the three polling stages.
    db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(retry_window,))
    for stage in ('polling','consolidation_polling','summary_polling'):
        old_bank = db.execute('SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',(retry_window,)).fetchone()[0]
        engine._request('PUT','/'+old_bank,{})
        missing = str(uuid4())
        db.execute('''UPDATE memory_engine_window_runs SET status=%s,retain_operation=%s,
          consolidation_operation=%s,summary_operation=%s,lease_id=NULL,lease_until=NULL,
          next_attempt=clock_timestamp() WHERE window_id=%s''',(stage,missing,missing,missing,retry_window))
        assert run_window_once(db,engine)
        assert db.execute('SELECT status,retry_after_cleanup FROM memory_engine_window_runs WHERE window_id=%s',
                          (retry_window,)).fetchone()==('cleanup',True)
        assert run_window_once(db,engine)
        status,new_bank=db.execute('SELECT status,snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',
                                   (retry_window,)).fetchone()
        assert status=='ready' and new_bank!=old_bank
        with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
            assert hindsight.execute('SELECT retired_at IS NOT NULL FROM public.companion_retired_banks WHERE bank_id=%s',
                                     (old_bank,)).fetchone()==(True,)
        print('Memory worker recovered a missing',stage,'receipt through a fenced bank')

    # Normal cleanup must install the same permanent fence even when the
    # previous operation had a known terminal receipt.
    old_bank = db.execute('SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',(retry_window,)).fetchone()[0]
    engine._request('PUT','/'+old_bank,{})
    db.execute("UPDATE memory_engine_window_runs SET status='cleanup',retry_after_cleanup=false,lease_id=NULL,lease_until=NULL,next_attempt=clock_timestamp() WHERE window_id=%s",(retry_window,))
    assert run_window_once(db,engine)
    assert db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(retry_window,)).fetchone()[0]=='cleaned'
    with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
        assert hindsight.execute('SELECT retired_at IS NOT NULL FROM public.companion_retired_banks WHERE bank_id=%s',
                                 (old_bank,)).fetchone()==(True,)
    assert requests.put(engine.root+'/'+old_bank,json={},timeout=20).status_code>=400
    print('Memory worker fenced ordinary snapshot cleanup against late bank recreation')

    opened = post('/sessions', {'client_session':'document-fence',
        'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}}, 'document-open')
    session = opened['session_id']
    fact = post('/sessions/' + session + '/commands', {
        'op':'remember','area':'relation','write_ref':opened['write_ref'],
        'fact':{'field':'synthetic','kind':'stated_fact','value':'document-fence-old'},
        'basis':{'inline':{'id':'document-source','rev':1,'speaker':'u7','origin':'form',
            'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'document-fence-old'}}}, 'document-remember')
    while register_outbox(db):
        pass
    job,bank,document = db.execute('''SELECT job_id,bank_id,document_id FROM memory_engine_jobs
      WHERE source_id=%s''',(fact['source']['id'],)).fetchone()
    engine._request('PUT','/'+bank,{})
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(job,))
    # Simulate a crash before an unknown submission reached Hindsight.
    db.execute("UPDATE memory_engine_jobs SET status='submitting',policy_epoch=%s,next_attempt=clock_timestamp() WHERE job_id=%s",
               (opened['stamp']['policy_epoch'],job))
    forgotten = post('/sessions/' + session + '/commands', {'op':'forget','area':'relation',
        'if_version':fact['stamp']['version'],'target':{'record_id':fact['record_id']}}, 'document-forget')
    from services.memory.engine_worker import run_once
    assert run_once(db,engine)
    assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()[0]=='cleaned'
    def submit(document_id):
        return requests.post(engine.root+'/'+bank+'/memories',timeout=20,json={
            'async':True,'operation_id':str(uuid4()),'items':[{'document_id':document_id,'content':'synthetic'}]})
    assert submit(document).status_code >= 400
    assert submit('doc-neighbor').status_code == 200
    context = post('/sessions/' + session + '/context', {'purpose':'direct_answer','query':'document-fence-old',
        'budget':{'tokens':512,'encoding':'o200k_base'},'min_version':forgotten['stamp']['version']}, 'document-context')
    assert 'document-fence-old' not in context['rendered']
    print('Memory HTTP and worker fenced a lost retain; neighbor remained writable')

    # Repeat the unknown-outcome recovery for source erasure, rather than
    # record erasure: a delayed POST may not recreate the retired document.
    by_source = post('/sessions/' + session + '/commands', {
        'op':'remember','area':'relation','write_ref':opened['write_ref'],
        'fact':{'field':'source-fence','kind':'stated_fact','value':'source-fence-old'},
        'basis':{'inline':{'id':'source-fence-input','rev':1,'speaker':'u7','origin':'form',
            'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'source-fence-old'}}}, 'source-remember')
    while register_outbox(db):
        pass
    source_job,source_bank,source_document = db.execute('''SELECT job_id,bank_id,document_id FROM memory_engine_jobs
      WHERE source_id=%s''',(by_source['source']['id'],)).fetchone()
    engine._request('PUT','/'+source_bank,{})
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(source_job,))
    db.execute("UPDATE memory_engine_jobs SET status='submitting',policy_epoch=%s,next_attempt=clock_timestamp() WHERE job_id=%s",
               (opened['stamp']['policy_epoch'],source_job))
    erased = post('/sessions/' + session + '/commands', {'op':'forget','area':'relation',
        'if_version':by_source['stamp']['version'],'target':{'source':by_source['source']}}, 'source-forget')
    assert run_once(db,engine)
    assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(source_job,)).fetchone()[0]=='cleaned'
    rejected = requests.post(engine.root+'/'+source_bank+'/memories',timeout=20,json={
        'async':True,'operation_id':str(uuid4()),'items':[{'document_id':source_document,'content':'source-fence-old'}]})
    assert rejected.status_code >= 400
    source_context = post('/sessions/' + session + '/context', {'purpose':'direct_answer','query':'source-fence-old',
        'budget':{'tokens':512,'encoding':'o200k_base'},'min_version':erased['stamp']['version']}, 'source-context')
    assert 'source-fence-old' not in source_context['rendered']
    print('Memory HTTP and real Hindsight fenced a lost retain after source erasure')

    # A polling receipt can disappear after Hindsight's retention window.
    # With a still-eligible source the worker must recreate the same operation.
    again = post('/sessions/' + session + '/commands', {
        'op':'remember','area':'relation','write_ref':opened['write_ref'],
        'fact':{'field':'synthetic-retry','kind':'stated_fact','value':'polling-recovery'},
        'basis':{'inline':{'id':'polling-source','rev':1,'speaker':'u7','origin':'form',
            'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'polling-recovery'}}}, 'polling-remember')
    while register_outbox(db):
        pass
    retry_job,retry_bank = db.execute('SELECT job_id,bank_id FROM memory_engine_jobs WHERE source_id=%s',
                                      (again['source']['id'],)).fetchone()
    engine._request('PATCH','/'+retry_bank+'/config',{'updates':{'retain_extraction_mode':'chunks',
                                                                'enable_auto_consolidation':False}})
    assert engine.operation(retry_bank,retry_job)=='not_found'
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(retry_job,))
    db.execute("UPDATE memory_engine_jobs SET status='polling',policy_epoch=%s,next_attempt=clock_timestamp() WHERE job_id=%s",
               (opened['stamp']['policy_epoch'],retry_job))
    with db.transaction():
        state,_,epoch,authority=source_state(db,retry_job,with_authority=True)
        assert state=='eligible'
        db.execute('''UPDATE memory_engine_jobs SET policy_epoch=%s,
          scope_grant_generation=%s,speaker_grant_generation=%s WHERE job_id=%s''',
          (epoch,*authority,retry_job))
    assert run_once(db,engine)
    assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(retry_job,)).fetchone()[0]=='polling'
    assert engine.operation(retry_bank,retry_job) in ('pending','processing','completed')
    print('Memory worker recovered a missing polling receipt with the same Hindsight operation')

    # Hold a real worker's POST *before* it reaches Hindsight, then let a
    # second worker recover its expired lease after the user erases the source.
    # Releasing the original network request afterwards must not recreate it.
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Event, Thread

    delayed = post('/sessions/' + session + '/commands', {
        'op':'remember','area':'relation','write_ref':opened['write_ref'],
        'fact':{'field':'delayed-network','kind':'stated_fact','value':'delayed-network-secret'},
        'basis':{'inline':{'id':'delayed-network-input','rev':1,'speaker':'u7','origin':'form',
            'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'delayed-network-secret'}}}, 'delayed-remember')
    while register_outbox(db):
        pass
    delayed_job, delayed_bank, delayed_document = db.execute('''SELECT job_id,bank_id,document_id
      FROM memory_engine_jobs WHERE source_id=%s''',(delayed['source']['id'],)).fetchone()
    # The preceding missing-receipt exercise intentionally leaves a retain
    # polling. Allow both operations to coexist without changing its state.
    db.execute('''UPDATE applications SET config=jsonb_set(config,'{max_jobs}','10'::jsonb)
      WHERE app_id=(SELECT app_id FROM memory_engine_jobs WHERE job_id=%s)''',(delayed_job,))
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(delayed_job,))
    started, release = Event(), Event()
    upstream_status = []
    worker_errors = []

    class DelayingProxy(BaseHTTPRequestHandler):
        def forward(self):
            content = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            if self.command == 'POST' and self.path.endswith('/memories'):
                started.set()
                if not release.wait(30):
                    self.send_error(504)
                    return
            response = requests.request(self.command, 'http://hindsight:8888' + self.path,
                data=content, headers={'Content-Type':'application/json'}, timeout=20)
            if self.command == 'POST' and self.path.endswith('/memories'):
                upstream_status.append(response.status_code)
            self.send_response(response.status_code)
            self.send_header('Content-Type', response.headers.get('Content-Type', 'application/json'))
            self.send_header('Content-Length', str(len(response.content)))
            self.end_headers()
            self.wfile.write(response.content)

        do_PUT = forward
        do_POST = forward
        def log_message(self, *args):
            pass

    proxy = ThreadingHTTPServer(('127.0.0.1',0), DelayingProxy)
    proxy_thread = Thread(target=proxy.serve_forever, daemon=True)
    proxy_thread.start()
    def original_worker():
        try:
            with psycopg.connect('',autocommit=True) as worker_db:
                assert run_once(worker_db,Hindsight('http://127.0.0.1:' + str(proxy.server_port)))
        except BaseException as exc:
            worker_errors.append(exc)
    original = Thread(target=original_worker,daemon=True)
    original.start()
    try:
        assert started.wait(20), 'retain did not reach the network gate'
        erased = post('/sessions/' + session + '/commands', {'op':'forget','area':'relation',
            'if_version':delayed['stamp']['version'],'target':{'source':delayed['source']}}, 'delayed-forget')
        db.execute("UPDATE memory_engine_jobs SET lease_until=clock_timestamp()-interval '1 second',next_attempt=clock_timestamp() WHERE job_id=%s",(delayed_job,))
        assert run_once(db,engine)
        assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(delayed_job,)).fetchone()[0]=='cleaned'
        release.set()
        original.join(30)
        assert not original.is_alive() and not worker_errors, worker_errors
        assert len(upstream_status)==1 and upstream_status[0]>=400, upstream_status
        assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(delayed_job,)).fetchone()[0]=='cleaned'
        with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
            assert hindsight.execute('''SELECT retired_at IS NOT NULL FROM public.companion_retired_documents
              WHERE bank_id=%s AND document_id=%s''',(delayed_bank,delayed_document)).fetchone()==(True,)
        context = post('/sessions/' + session + '/context', {'purpose':'direct_answer','query':'delayed-network-secret',
            'budget':{'tokens':512,'encoding':'o200k_base'},'min_version':erased['stamp']['version']}, 'delayed-context')
        assert 'delayed-network-secret' not in context['rendered']
        print('Memory fenced an actual delayed network POST after source erasure and lease recovery')
    finally:
        release.set()
        original.join(30)
        proxy.shutdown()
        proxy.server_close()
        proxy_thread.join(5)

    # Hold the original non-idempotent window submission on the wire. A new
    # worker must fence and clean the bank after revocation before that old
    # request arrives, for both consolidation and mental-model creation.
    for stage, endpoint in (('retained','consolidate'), ('consolidated','mental-models')):
        marker = 'delayed-window-' + endpoint
        opened = post('/sessions', {'client_session':marker,
            'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}}, marker+'-open')
        session = opened['session_id']
        fact = post('/sessions/'+session+'/commands', {
            'op':'remember','area':'relation','write_ref':opened['write_ref'],
            'fact':{'field':'delayed-window','kind':'stated_fact','value':marker},
            'basis':{'inline':{'id':marker+'-source','rev':1,'speaker':'u7','origin':'form',
                'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':marker}}}, marker+'-remember')
        while register_outbox(db):
            pass
        job,app,tenant,user,persona,source_bank = db.execute('''SELECT job_id,app_id,tenant_id,user_id,persona_id,bank_id
          FROM memory_engine_jobs WHERE source_id=%s''',(fact['source']['id'],)).fetchone()
        db.execute("UPDATE memory_engine_jobs SET status='published' WHERE job_id=%s",(job,))
        with db.transaction():
            state,_,epoch,authority=source_state(db,job,with_authority=True)
            assert state=='eligible'
            db.execute('''UPDATE memory_engine_jobs SET policy_epoch=%s,scope_grant_generation=%s,
              speaker_grant_generation=%s WHERE job_id=%s''',(epoch,*authority,job))
            window=store_window(db,(app,tenant,user,persona),source_bank,[(job,1)],epoch)
            assert enqueue_window(db,window)
        bank=db.execute('SELECT snapshot_bank FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()[0]
        engine._request('PUT','/'+bank,{})
        db.execute("UPDATE memory_engine_window_runs SET next_attempt=clock_timestamp()+interval '1 day' WHERE window_id<>%s",(window,))
        db.execute("UPDATE memory_engine_window_runs SET status=%s,next_attempt=clock_timestamp() WHERE window_id=%s",(stage,window))
        started,release=Event(),Event()
        upstream_status,worker_errors=[],[]

        class WindowProxy(BaseHTTPRequestHandler):
            def do_POST(self):
                content=self.rfile.read(int(self.headers.get('Content-Length','0')))
                assert self.path.endswith('/'+endpoint),self.path
                started.set()
                if not release.wait(60):
                    self.send_error(504)
                    return
                response=requests.post('http://hindsight:8888'+self.path,data=content,
                    headers={'Content-Type':'application/json'},timeout=20)
                upstream_status.append(response.status_code)
                self.send_response(response.status_code)
                self.send_header('Content-Type',response.headers.get('Content-Type','application/json'))
                self.send_header('Content-Length',str(len(response.content)))
                self.end_headers()
                self.wfile.write(response.content)
            def log_message(self,*args):
                pass

        proxy=ThreadingHTTPServer(('127.0.0.1',0),WindowProxy)
        proxy_thread=Thread(target=proxy.serve_forever,daemon=True)
        proxy_thread.start()
        def original_window_worker():
            try:
                with psycopg.connect('',autocommit=True) as worker_db:
                    assert run_window_once(worker_db,Hindsight('http://127.0.0.1:'+str(proxy.server_port)))
            except BaseException as exc:
                worker_errors.append(exc)
        original=Thread(target=original_window_worker,daemon=True)
        original.start()
        try:
            assert started.wait(20), 'window submission did not reach the network gate'
            erased=post('/sessions/'+session+'/commands',{'op':'forget','area':'relation',
                'if_version':fact['stamp']['version'],'target':{'source':fact['source']}},marker+'-forget')
            db.execute("UPDATE memory_engine_window_runs SET lease_until=clock_timestamp()-interval '1 second',next_attempt=clock_timestamp() WHERE window_id=%s",(window,))
            assert run_window_once(db,engine)
            assert db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()==('cleanup',)
            assert run_window_once(db,engine)
            assert db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()==('cleaned',)
            release.set()
            original.join(30)
            assert not original.is_alive() and not worker_errors,worker_errors
            assert len(upstream_status)==1 and upstream_status[0]>=400,upstream_status
            assert db.execute('SELECT status FROM memory_engine_window_runs WHERE window_id=%s',(window,)).fetchone()==('cleaned',)
            with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
                assert hindsight.execute('SELECT retired_at IS NOT NULL FROM public.companion_retired_banks WHERE bank_id=%s',(bank,)).fetchone()==(True,)
                assert not hindsight.execute('SELECT 1 FROM public.banks WHERE bank_id=%s',(bank,)).fetchone()
            context=post('/sessions/'+session+'/context',{'purpose':'direct_answer','query':marker,
                'budget':{'tokens':512,'encoding':'o200k_base'},'min_version':erased['stamp']['version']},marker+'-context')
            assert marker not in context['rendered']
            print('Memory fenced delayed',endpoint,'after source erasure and lease recovery')
        finally:
            release.set()
            original.join(30)
            proxy.shutdown()
            proxy.server_close()
            proxy_thread.join(5)
