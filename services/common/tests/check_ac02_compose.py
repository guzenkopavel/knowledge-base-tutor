"""AC-02 over the deployed Memory HTTP API and a test-only streaming provider."""
from datetime import datetime, timezone
import hashlib
import psycopg
import requests
from services.common.register import register
from services.memory.register_contact import register_contact

app='ac02-compose'; token='ac02-compose-token'
with psycopg.connect('') as db:
    register(db,{'app_id':app,'config_revision':1,'tenants':['studio'],
        'config':{'memory_mode':'standard'},'credential':{
        'sha256':hashlib.sha256(token.encode()).hexdigest(),'principal':'backend','tenants':['studio'],
        'permissions':['session.open','session.read','event.write','model.proxy','memory.write_explicit','memory.context']}})
    register_contact(db,{'app_id':app,'tenant':'studio','principal':'backend','user':'u','persona':'p','relation':'r',
        'channel':'web','audience':'private','speakers':[{'role':'user','id':'u'},
            {'role':'persona','id':'p'},{'role':'agent','id':'app'}]})
base='http://127.0.0.1:8000/v1'; h={'Authorization':'Bearer '+token}
def post(path,body,key):
    response=requests.post(base+path,headers=h | {'Idempotency-Key':key},json=body,timeout=15)
    assert response.status_code==200,(response.status_code,response.text)
    return response.json()
opened=post('/sessions',{'client_session':'ac02','select':{'user':'u','persona':'p','channel':'web','audience':'private'}},'open')
sid=opened['session_id']; stamp=opened['stamp']; at=datetime.now(timezone.utc).isoformat()
def meta(suffix,role,speaker):
    return {'event_id':'e-'+suffix,'turn_id':'turn','source_id':'s-'+suffix,'source_rev':1,'role':role,
            'speaker':speaker,'origin':'conversation','at':at,'modality':'text'}
write={'write_ref':opened['write_ref'],'policy_epoch':stamp['policy_epoch'],'branch_rev':stamp['branch_rev']}
input_meta=meta('input','user','u'); output_meta=meta('output','persona','p')
body={'model':'chat','stream':True,'messages':[{'role':'user','content':'план репетиции'}],
      'memory':write | {'capture':'selected','inject':'off',
        'inputs':[{'index':0,'selected':True,'meta':input_meta}],
        'output':{'selected':True,'meta':output_meta}}}
response=requests.post(base+'/gateway/chat/completions',headers=h | {'Idempotency-Key':'gateway','X-Memory-Session':sid},
                       json=body,stream=True,timeout=15)
assert response.status_code==200,response.text
assert b'[DONE]' in b''.join(response.iter_content(1))
event=write | {'event':{'meta':input_meta,'data':{'kind':'message','stage':'final_input','text':'план репетиции'}}}
repeat=post('/sessions/'+sid+'/events',event,'direct')
assert (repeat['applied'],repeat['seq'])==('already_present',1),repeat
plan=post('/sessions/'+sid+'/commands',{'op':'remember','area':'relation','write_ref':opened['write_ref'],
    'fact':{'field':'rehearsal','kind':'stated_fact','value':'план'},'basis':{'refs':[repeat['source']]}},'plan')
with psycopg.connect('') as db:
    rows=db.execute('''SELECT source_id,service_id,seq FROM memory_event_sources WHERE session_id=%s
      AND source_id IN ('s-input','s-output') ORDER BY seq''',(sid,)).fetchall()
assert [(r[0],r[2]) for r in rows]==[('s-input',1),('s-output',2)],rows
post('/sessions/'+sid+'/events',write | {'event':{'meta':meta('ack','agent','app'),
    'data':{'kind':'delivery','target':{'authority':'service','id':rows[1][1],'rev':1},
            'confirmed':'shown','prefix_chars':5}}},'ack')
context=post('/sessions/'+sid+'/context',{'purpose':'direct_answer','budget':{'tokens':1024,'encoding':'o200k_base'}},'context')
assert plan['record_id'] in [block.get('record_id') for block in context['blocks']],context
assert 'first' in context['rendered'] and 'firstsecond' not in context['rendered'],context
# A stale captured revision must roll back every other selected input,
# including when a client packet is advanced by the same transaction.
stale_meta=meta('stale-batch','user','u') | {'turn_id':'stale-batch'}
stale_event=write | {'event':{'meta':stale_meta,
    'data':{'kind':'message','stage':'final_input','text':'original'}}}
post('/sessions/'+sid+'/events',stale_event,'stale-original')
post('/sessions/'+sid+'/events',write | {'event':{'meta':stale_meta | {
    'source_rev':2,'event_id':'e-stale-batch-second'},
    'data':{'kind':'message','stage':'final_input','text':'corrected'}}},'stale-corrected')
provider='http://127.0.0.1:19011/calls'
for use_packet in (False,True):
    for reverse, streaming in ((False,False),(True,False),(False,True),(True,True)):
        label=f'{use_packet}-{reverse}-{streaming}'
        fresh_meta=meta('atomic-new-'+label,'user','u') | {'turn_id':'atomic-'+label}
        entries=[({'role':'user','content':'original'},stale_meta),
                 ({'role':'user','content':'must not be persisted'},fresh_meta)]
        if reverse:
            entries.reverse()
        options=write | {'capture':'selected','inject':'off',
            'inputs':[{'index':i,'selected':True,'meta':item_meta}
                      for i,(_,item_meta) in enumerate(entries)]}
        if use_packet:
            packet=post('/sessions/'+sid+'/context',{'purpose':'direct_answer',
                'budget':{'tokens':512,'encoding':'o200k_base'}},'packet-'+label)
            options['client_packet_id']=packet['packet_id']
        before=requests.get(provider,timeout=5).json()['calls']
        refused=requests.post(base+'/gateway/chat/completions',headers=h | {
            'Idempotency-Key':'stale-batch-'+label,'X-Memory-Session':sid},timeout=15,
            json={'model':'chat','stream':streaming,'messages':[message for message,_ in entries],
                  'memory':options})
        assert (refused.status_code,refused.json()['code'])==(409,'stale_context'),refused.text
        assert requests.get(provider,timeout=5).json()['calls']==before
        with psycopg.connect('') as db:
            assert db.execute('''SELECT 1 FROM memory_event_sources
              WHERE session_id=%s AND source_id=%s''',(sid,fresh_meta['source_id'])).fetchone() is None

unknown={'model':'chat','stream':True,'messages':[{'role':'user','content':'truncate'}]}
headers=h | {'Idempotency-Key':'unknown','X-Memory-Session':sid}
response=requests.post(base+'/gateway/chat/completions',headers=headers,json=unknown,stream=True,timeout=15)
assert response.status_code==200,response.text
assert b'[DONE]' not in b''.join(response.iter_content(1))
provider='http://127.0.0.1:19011/calls'
before=requests.get(provider,timeout=5).json()['calls']
retry=requests.post(base+'/gateway/chat/completions',headers=headers,json=unknown,timeout=15)
assert (retry.status_code,retry.json()['code'])==(409,'attempt_unknown'),retry.text
assert requests.get(provider,timeout=5).json()['calls']==before
ambiguous_meta=meta('ambiguous-output','persona','p') | {'turn_id':'ambiguous-turn'}
ambiguous={'model':'chat','stream':True,'messages':[{'role':'user','content':'duplicate-delta'}],
    'memory':write | {'capture':'selected','inject':'off','inputs':[],
        'output':{'selected':True,'meta':ambiguous_meta}}}
ambiguous_headers=h | {'Idempotency-Key':'ambiguous','X-Memory-Session':sid}
response=requests.post(base+'/gateway/chat/completions',headers=ambiguous_headers,json=ambiguous,stream=True,timeout=15)
assert response.status_code==200,response.text
received=b''.join(response.iter_content(1))
assert b'first' in received and b'unexpected-tool' not in received and b'apparently-safe' not in received,received
assert b'[DONE]' not in received,received
with psycopg.connect('') as db:
    assert db.execute("SELECT 1 FROM memory_event_sources WHERE session_id=%s AND source_id='s-ambiguous-output'",(sid,)).fetchone() is None
before=requests.get(provider,timeout=5).json()['calls']
retry=requests.post(base+'/gateway/chat/completions',headers=ambiguous_headers,json=ambiguous,timeout=15)
assert (retry.status_code,retry.json()['code'])==(409,'attempt_unknown'),retry.text
assert requests.get(provider,timeout=5).json()['calls']==before
race_output=meta('race-output','persona','p') | {'turn_id':'race'}
race_body={'model':'chat','stream':True,'messages':[{'role':'user','content':'pause'}],
    'memory':write | {'capture':'selected','inject':'off','inputs':[],
        'output':{'selected':True,'meta':race_output}}}
race=requests.post(base+'/gateway/chat/completions',headers=h | {
    'Idempotency-Key':'race-gateway','X-Memory-Session':sid},json=race_body,stream=True,timeout=20)
assert race.status_code==200,race.text
lines=race.iter_lines(chunk_size=1)
assert b'first' in next(lines)
competing_meta=meta('race-input','user','u') | {'event_id':race_output['event_id'],'turn_id':'race-input'}
post('/sessions/'+sid+'/events',write | {'event':{'meta':competing_meta,
    'data':{'kind':'message','stage':'final_input','text':'другая запись'}}},'race-direct')
requests.get('http://127.0.0.1:19011/release',timeout=5).raise_for_status()
remaining=b'\n'.join(lines)
assert b'second' not in remaining and b'[DONE]' not in remaining,remaining
turn_output=meta('turn-output','persona','p') | {'turn_id':'closing-turn'}
turn_body={'model':'chat','stream':True,'messages':[{'role':'user','content':'pause'}],
    'memory':write | {'capture':'selected','inject':'off','inputs':[],
        'output':{'selected':True,'meta':turn_output}}}
turn_stream=requests.post(base+'/gateway/chat/completions',headers=h | {
    'Idempotency-Key':'turn-gateway','X-Memory-Session':sid},json=turn_body,stream=True,timeout=20)
assert turn_stream.status_code==200,turn_stream.text
lines=turn_stream.iter_lines(chunk_size=1)
assert b'first' in next(lines)
end_meta=meta('turn-end','persona','p') | {'turn_id':'closing-turn'}
post('/sessions/'+sid+'/events',write | {'event':{'meta':end_meta,
    'data':{'kind':'turn_end'}}},'close-turn')
requests.get('http://127.0.0.1:19011/release',timeout=5).raise_for_status()
remaining=b'\n'.join(lines)
assert b'second' not in remaining and b'[DONE]' not in remaining,remaining
closed_revision_meta=meta('closed-revision-output','persona','p') | {'turn_id':'closed-revision-turn'}
post('/sessions/'+sid+'/events',write | {'event':{'meta':closed_revision_meta,
    'data':{'kind':'message','stage':'generated','text':'первый вариант'}}},'closed-revision-initial')
closed_revision_body={'model':'chat','stream':True,'messages':[{'role':'user','content':'pause'}],
    'memory':write | {'capture':'selected','inject':'off','inputs':[],
        'output':{'selected':True,'meta':closed_revision_meta | {
            'source_rev':2,'event_id':'e-closed-revision-second'}}}}
closed_revision_stream=requests.post(base+'/gateway/chat/completions',headers=h | {
    'Idempotency-Key':'closed-revision-gateway','X-Memory-Session':sid},
    json=closed_revision_body,stream=True,timeout=20)
assert closed_revision_stream.status_code==200,closed_revision_stream.text
lines=closed_revision_stream.iter_lines(chunk_size=1)
assert b'first' in next(lines)
post('/sessions/'+sid+'/events',write | {'event':{
    'meta':meta('closed-revision-end','persona','p') | {'turn_id':'closed-revision-turn'},
    'data':{'kind':'turn_end'}}},'closed-revision-end')
requests.get('http://127.0.0.1:19011/release',timeout=5).raise_for_status()
remaining=b'\n'.join(lines)
assert b'second' not in remaining and b'[DONE]' not in remaining,remaining
with psycopg.connect('') as db:
    assert db.execute('''SELECT current_rev FROM memory_event_sources
      WHERE session_id=%s AND source_id='s-closed-revision-output' ''',(sid,)).fetchone()==(1,)
source_meta=meta('revision-output','persona','p') | {'turn_id':'revision-turn'}
post('/sessions/'+sid+'/events',write | {'event':{'meta':source_meta,
    'data':{'kind':'message','stage':'generated','text':'черновик'}}},'revision-initial')
revision_meta=source_meta | {'source_rev':2,'event_id':'e-revision-second'}
revision_body={'model':'chat','stream':True,'messages':[{'role':'user','content':'pause'}],
    'memory':write | {'capture':'selected','inject':'off','inputs':[],
        'output':{'selected':True,'meta':revision_meta}}}
revision_stream=requests.post(base+'/gateway/chat/completions',headers=h | {
    'Idempotency-Key':'revision-gateway','X-Memory-Session':sid},json=revision_body,stream=True,timeout=20)
assert revision_stream.status_code==200,revision_stream.text
lines=revision_stream.iter_lines(chunk_size=1)
assert b'first' in next(lines)
post('/sessions/'+sid+'/events',write | {'event':{'meta':revision_meta,
    'data':{'kind':'message','stage':'generated','text':'другая редакция'}}},'revision-competing')
requests.get('http://127.0.0.1:19011/release',timeout=5).raise_for_status()
remaining=b'\n'.join(lines)
assert b'second' not in remaining and b'[DONE]' not in remaining,remaining
print('Compose AC-02: stale input rolls back the entire batch in HTTP and SSE, with and without a client packet: OK')
print('Compose AC-02: capture, duplicate, fact, partial delivery and unknown retry: OK')
print('Compose AC-02: competing output event ID stops the stream: OK')
print('Compose AC-02: closing the turn stops the stream: OK')
print('Compose AC-02: closing a turn stops a pending output revision: OK')
print('Compose AC-02: competing output revision stops the stream: OK')
print('Compose AC-02: ambiguous provider JSON is not delivered or captured: OK')
