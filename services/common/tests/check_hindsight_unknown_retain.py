"""Real engine: forgetting a source or record fences an unknown retain POST."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from threading import Event, Thread

import psycopg
import requests

from services.memory.engine_queue import register_outbox
from services.memory.engine_worker import run_once
from services.memory.hindsight import Hindsight

BASE='http://127.0.0.1:8000/v1'
AUTH={'Authorization':'Bearer bootstrap-a'}
TARGET=os.environ.get('UNKNOWN_RETAIN_FORGET_TARGET','source')
if TARGET not in ('source','record'):
    raise ValueError('unknown retain target')
PREFIX='unknown' if TARGET=='source' else 'unknown-record'


def post(path, body, key):
    result=requests.post(BASE+path,json=body,headers=AUTH | {'Idempotency-Key':key},timeout=30)
    result.raise_for_status()
    return result.json()


opened=post('/sessions',{'client_session':PREFIX+'-retain-race',
    'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}},PREFIX+'-open')
path='/sessions/'+opened['session_id']
fact=post(path+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
    'fact':{'field':'unknown_retain','kind':'stated_fact','value':'synthetic-late-retain'},
    'basis':{'inline':{'id':PREFIX+'-retain-source','rev':1,'speaker':'u7','origin':'form',
    'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'synthetic-late-retain'}}},PREFIX+'-write')
engine=Hindsight('http://hindsight:8888')
started=Event()
release=Event()
late_outcome=[]


class DelayedProxy(BaseHTTPRequestHandler):
    """Hold a real request after receiving its body and before forwarding it."""
    def forward(self):
        body=self.rfile.read(int(self.headers.get('Content-Length','0')))
        if self.command == 'POST' and self.path.endswith('/memories'):
            started.set()
            if not release.wait(90):
                self.send_error(504)
                return
        try:
            result=requests.request(self.command,'http://hindsight:8888'+self.path,
                data=body,headers={'Content-Type':'application/json'},timeout=60)
            if self.command == 'POST' and self.path.endswith('/memories'):
                late_outcome.append(result.status_code)
            self.send_response(result.status_code)
            self.send_header('Content-Type',result.headers.get('Content-Type','application/json'))
            self.send_header('Content-Length',str(len(result.content)))
            self.end_headers()
            self.wfile.write(result.content)
        except (requests.RequestException,BrokenPipeError,ConnectionResetError):
            pass
    do_PUT=forward
    do_POST=forward
    def log_message(self,*_args):
        pass


proxy=ThreadingHTTPServer(('127.0.0.1',0),DelayedProxy)
Thread(target=proxy.serve_forever,daemon=True).start()


def first_worker():
    with psycopg.connect('',autocommit=True) as connection:
        return run_once(connection,Hindsight(f'http://127.0.0.1:{proxy.server_port}'))


with psycopg.connect('',autocommit=True) as db:
    while register_outbox(db):
        pass
    job,bank,document,operation=db.execute('''SELECT job_id,bank_id,document_id,operation_id
      FROM memory_engine_jobs WHERE source_id=%s''',(fact['source']['id'],)).fetchone()
    db.execute("UPDATE memory_engine_jobs SET next_attempt=clock_timestamp()+interval '1 day' WHERE job_id<>%s",(job,))
    db.execute('UPDATE memory_engine_jobs SET next_attempt=clock_timestamp() WHERE job_id=%s',(job,))
    with ThreadPoolExecutor(max_workers=1) as executor:
        future=executor.submit(first_worker)
        try:
            assert started.wait(60), 'proxy did not receive the retain request'
            assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()==('submitting',)
            target={'source':fact['source']} if TARGET=='source' else {'record_id':fact['record_id']}
            forgotten=post(path+'/commands',{'op':'forget','area':'relation',
                'if_version':fact['stamp']['version'],'target':target},PREFIX+'-forget')
            # Simulate lease expiry while the received HTTP request is held in transit.
            db.execute("UPDATE memory_engine_jobs SET lease_until=clock_timestamp()-interval '1 second', next_attempt=clock_timestamp() WHERE job_id=%s",(job,))
            assert engine.operation(bank,operation)=='not_found'
            assert run_once(db,engine)
            assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()==('cleaned',)
            release.set()
            assert future.result(timeout=60)
        finally:
            release.set()
    assert db.execute('SELECT status FROM memory_engine_jobs WHERE job_id=%s',(job,)).fetchone()==('cleaned',)
    assert len(late_outcome)==1 and isinstance(late_outcome[0],int) and late_outcome[0]>=400, late_outcome
    assert engine.operation(bank,operation)=='not_found', 'late submission bypassed document fence'
    with psycopg.connect(os.environ['HINDSIGHT_FENCE_DATABASE_URL']) as hindsight:
        assert hindsight.execute('''SELECT 1 FROM public.companion_retired_documents
          WHERE bank_id=%s AND document_id=%s''',(bank,document)).fetchone()
    context=post(path+'/context',{'purpose':'direct_answer','query':'synthetic-late-retain',
        'budget':{'tokens':512,'encoding':'o200k_base'},'min_version':forgotten['stamp']['version']},PREFIX+'-context')
    assert 'synthetic-late-retain' not in context['rendered']
proxy.shutdown()
proxy.server_close()
print('Memory HTTP and real Hindsight fenced a late unknown retain after '+TARGET+' forgetting')
