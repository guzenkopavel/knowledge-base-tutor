"""Measure a small synthetic single-client Memory HTTP workload in Compose.

This is an operational baseline, not a load test or a latency commitment.
"""
from datetime import datetime, timezone
import json
import math
import os
import time
import urllib.error
import urllib.request


BASE='http://127.0.0.1:'+os.environ['MEMORY_PORT']+'/v1'


def post(path,body,key=None):
    headers={'Authorization':'Bearer bootstrap-a','Content-Type':'application/json'}
    if key:
        headers['Idempotency-Key']=key
    request=urllib.request.Request(BASE+path,data=json.dumps(body).encode(),headers=headers,method='POST')
    try:
        with urllib.request.urlopen(request,timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        # Inputs on this disposable benchmark are synthetic. Preserve the
        # service error instead of hiding it behind the generic HTTP status.
        detail = error.read(4096).decode('utf-8', errors='replace')
        raise RuntimeError(f'benchmark {path.rsplit("/", 1)[-1]}: HTTP {error.code}: {detail}') from error


session=post('/sessions',{'client_session':'latency-synthetic',
    'select':{'user':'u7','persona':'mira','channel':'web','audience':'private'}},'latency-open')
path='/sessions/'+session['session_id']
for index in range(20):
    post(path+'/commands',{'op':'remember','area':'relation','write_ref':session['write_ref'],
        'fact':{'field':'latencyfield'+str(index),'kind':'stated_fact','value':'benchmarkword '+str(index)},
        'basis':{'inline':{'id':'latency-source-'+str(index),'rev':1,'speaker':'u7','origin':'form',
            'at':datetime.now(timezone.utc).isoformat(),'modality':'text','text':'benchmarkword '+str(index)}}},
        'latency-write-'+str(index))

queries={'recall':('/recall',{'purpose':'direct_answer','lookup':{'query':'benchmarkword'},'limit':10}),
         'context':('/context',{'purpose':'direct_answer','query':'benchmarkword',
                                 'budget':{'tokens':512,'encoding':'o200k_base'}})}
result={}
for name,(endpoint,body) in queries.items():
    elapsed=[]
    for number in range(110):
        started=time.perf_counter()
        response=post(path+endpoint,body)
        duration=(time.perf_counter()-started)*1000
        if name=='recall':
            assert response['hits'], 'synthetic recall returned no results'
        else:
            assert 'benchmarkword' in response['rendered'], 'synthetic context omitted its source'
        if number>=10:
            elapsed.append(duration)
    elapsed.sort()
    result[name]={'samples':len(elapsed),'warmup':10,
                  'p50_ms':round(elapsed[math.ceil(len(elapsed)*.50)-1],2),
                  'p95_ms':round(elapsed[math.ceil(len(elapsed)*.95)-1],2)}
print(json.dumps({'scenario':'sequential synthetic Memory HTTP; 20 facts; lexical search',
                  'single_client':True,'result':result},ensure_ascii=False))
