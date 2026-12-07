import json,os,urllib.request
base='http://127.0.0.1:'+os.environ['MEMORY_PORT']+'/v1'
headers={'Authorization':'Bearer ac02-compose-token','Content-Type':'application/json'}
def post(path,body,key,extra=None):
 r=urllib.request.Request(base+path,data=json.dumps(body).encode(),headers=headers | {'Idempotency-Key':key} | (extra or {}))
 return urllib.request.urlopen(r,timeout=20)
with post('/sessions',{'client_session':'openapi-proxy','select':{'user':'u','persona':'p','channel':'web','audience':'private'}},'open') as r: sid=json.load(r)['session_id']
body={'model':'chat','messages':[{'role':'user','content':'hello'}]}
with post('/gateway/chat/completions',body,'json',{'X-Memory-Session':sid}) as r:
 assert r.headers.get('X-Memory-Request-Id') and r.headers.get_content_type()=='application/json'
 result=json.load(r);assert result['choices'][0]['message']['content']=='hello',result
with post('/gateway/chat/completions',body | {'stream':True},'sse',{'X-Memory-Session':sid}) as r:
 assert r.headers.get('X-Memory-Request-Id') and r.headers.get_content_type()=='text/event-stream'
 data=r.read().decode();frames=[x[6:] for x in data.split('\n\n') if x.startswith('data: ')]
 assert frames[-1]=='[DONE]' and len(frames)>=2,frames
 assert all(json.loads(x)['object']=='chat.completion.chunk' for x in frames[:-1]),frames
print('Gateway JSON and SSE media, receipt header and completion: OK')
