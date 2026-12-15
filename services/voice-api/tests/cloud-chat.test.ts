import assert from 'node:assert/strict';
import test from 'node:test';
import {setImmediate} from 'node:timers/promises';
import { CloudChatClient } from '../src/providers/cloud-chat.ts';
import {cloudReply} from '../src/providers/cloud-reply.ts';
import {createLlm} from '../src/providers/llm.ts';
import {readConfig} from '../src/config.ts';

const glm = 'dealignai/GLM-5.3-Flash-UNCENSORED-TEE';

test('configured fallback keeps Wafer first and restricts routing to the same GLM on two providers',async t=>{
 let payload:any;
 t.mock.method(globalThis,'fetch',async(_url:string,init:RequestInit)=>{
  payload=JSON.parse(String(init.body));
  return Response.json({provider:'Relace',choices:[{finish_reason:'stop',message:{content:'Ответ.'}}]});
 });
 const client=createLlm(readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',OPENROUTER_LLM_MODEL:'z-ai/glm-5.3-flash',
  OPENROUTER_LLM_REASONING:'low',OPENROUTER_LLM_PROVIDER:'wafer',OPENROUTER_LLM_FALLBACK_PROVIDERS:'relace'}));
 const answer=await client.chat([],[],AbortSignal.timeout(3000));
 assert.equal(answer.content,'Ответ.');assert.equal(payload.model,'z-ai/glm-5.3-flash');assert.deepEqual(payload.reasoning,{effort:'low'});
 assert.deepEqual(payload.provider,{require_parameters:true,order:['wafer','relace'],only:['wafer','relace'],allow_fallbacks:true});
});

test('429 metadata reaches the retry journal without error message, raw body or credentials',async t=>{
 const {CallJournal}=await import('../src/diagnostics.ts');const journal=new CallJournal({});
 t.mock.method(globalThis,'fetch',async()=>Response.json({error:{code:429,message:'Bearer private-provider-secret',metadata:{
  limit_source:'openrouter_rate_limit',provider_name:'Wafer',raw:'private-provider-secret'}}},{status:429,headers:{'retry-after':'2'}}));
 const client=new CloudChatClient('OpenRouter','test','z-ai/glm-5.3-flash','low','wafer');
 await assert.rejects(cloudReply(client,[],{id:1,signal:AbortSignal.timeout(3000)},1000,(event,detail)=>journal.record('server',event,detail)));
 const report=journal.snapshot(),failure=report.events.find((e:any)=>e.event==='llm.failure');
 assert.ok(failure);
 assert.equal(failure.detail.limitSource,'openrouter_rate_limit');assert.equal(failure.detail.provider,'wafer');assert.equal(failure.detail.retryAfterMs,2000);
 assert.ok(!JSON.stringify(report).includes('private-provider-secret'));
});

test('error metadata parsing is bounded and cancellation closes an unfinished error body',async t=>{
 let canceled=false;const controller=new AbortController();
 t.mock.method(globalThis,'fetch',async()=>new Response(new ReadableStream({start(sink){
  sink.enqueue(new TextEncoder().encode('{"error":'));},cancel(){canceled=true;}}),{status:429}));
 const client=new CloudChatClient('OpenRouter','test','z-ai/glm-5.3-flash','low','wafer');
 const result=client.chat([],[],controller.signal);const rejected=assert.rejects(result,{name:'AbortError'});
 await setImmediate();controller.abort();await rejected;assert.equal(canceled,true);
});

test('oversized and stalled error bodies retain HTTP status without delaying or leaking text',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});let canceled=false;
 const large=Response.json({error:{message:'private '.repeat(4000),metadata:{provider_name:'private-provider-secret',limit_source:'private-provider-secret'}}},{status:429});
 const stalled=new Response(new ReadableStream({cancel(){canceled=true;}}),{status:429});
 const responses=[large,stalled];t.mock.method(globalThis,'fetch',async()=>responses.shift()!);
 const client=new CloudChatClient('OpenRouter','test','z-ai/glm-5.3-flash');
 await assert.rejects(client.chat([],[],new AbortController().signal),(error:any)=>error.reason==='http_429'&&error.limitSource==='unknown'&&error.provider==='unknown');
 const pending=assert.rejects(client.chat([],[],new AbortController().signal),/http_429/);
 await setImmediate();t.mock.timers.tick(300);await pending;assert.equal(canceled,true);
});

test('stream reports the actual known provider once without exposing metadata to speech',async t=>{
 const data='data: '+JSON.stringify({provider:'Relace',choices:[{delta:{content:'Ответ.'}}]})+'\n\n'+
  'data: '+JSON.stringify({provider:'Relace',choices:[{finish_reason:'stop'}]})+'\n\ndata: [DONE]\n\n';
 t.mock.method(globalThis,'fetch',async()=>new Response(data,{headers:{'content-type':'text/event-stream'}}));
 const events:any[]=[];const client=createLlm(readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_LLM_PROVIDER:'wafer',
  OPENROUTER_LLM_FALLBACK_PROVIDERS:'relace'}),(event,detail)=>events.push({event,detail}));
 const text:string[]=[];await client.chat([],[],new AbortController().signal,chunk=>text.push(chunk),{stream:true});
 assert.deepEqual(text,['Ответ.']);assert.deepEqual(events,[{event:'llm.provider',detail:{provider:'relace'}}]);
});

test('Chutes requests documented low reasoning for the voice GLM model', async t => {
  let payload: any;
  t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
    assert.equal(url, 'https://llm.chutes.ai/v1/chat/completions');
    assert.equal(new Headers(init.headers).get('authorization'), 'Bearer test-chutes-key');
    payload = JSON.parse(init.body as string);
    return Response.json({
      id: 'chat-test', object: 'chat.completion', created: 0, model: glm,
      choices: [{ index: 0, finish_reason: 'stop', message: { role: 'assistant', content: 'Привет!', reasoning_content: '' } }],
      usage: { prompt_tokens: 8, completion_tokens: 4, total_tokens: 12 },
    });
  });

  const client = new CloudChatClient('Chutes', 'test-chutes-key', glm);
  const answer = await client.chat([{ role: 'user', content: 'Привет.' }], [], AbortSignal.timeout(3000));

  assert.equal(payload.model, glm);
  assert.deepEqual(payload.chat_template_kwargs, { reasoning_effort: 'low', clear_thinking: true });
  assert.equal(answer.content, 'Привет!');
});

test('other Chutes models retain their own thinking switch', async t => {
  let payload: any;
  t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
    payload = JSON.parse(init.body as string);
    return Response.json({ choices: [{ finish_reason: 'stop', message: { role: 'assistant', content: 'Привет!' } }] });
  });

  await new CloudChatClient('Chutes', 'test-key', 'Qwen/Qwen3-32B-TEE')
    .chat([{ role: 'user', content: 'Привет.' }], [], AbortSignal.timeout(3000));

  assert.deepEqual(payload.chat_template_kwargs, { enable_thinking: false });
});

test('OpenRouter retains its provider reasoning configuration', async t => {
  let payload: any;
  t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
    assert.equal(url, 'https://openrouter.ai/api/v1/chat/completions');
    payload = JSON.parse(init.body as string);
    return Response.json({ choices: [{ finish_reason: 'stop', message: { role: 'assistant', content: 'Привет!' } }] });
  });

  await new CloudChatClient('OpenRouter', 'test-key', 'google/gemma-4-31b-it', 'low')
    .chat([{ role: 'user', content: 'Привет.' }], [], AbortSignal.timeout(3000));

  assert.deepEqual(payload.reasoning, { effort: 'low' });
  assert.equal(payload.chat_template_kwargs, undefined);
});

const sse = (choice: object) => 'data: '+JSON.stringify({choices:[choice]})+'\n\n';
const headers = {'Content-Type':'text/event-stream'};
const end = sse({finish_reason:'stop'})+'data: [DONE]\n\n';

test('OpenRouter Wafer streams public content before EOF and retains low reasoning and routing', async t => {
  let sink!: ReadableStreamDefaultController<Uint8Array>;
  let cancelled = false;
  const source = new ReadableStream<Uint8Array>({start(controller){sink=controller;},cancel(){cancelled=true;}});
  t.mock.method(globalThis,'fetch',async(url:string,init:RequestInit)=>{
    assert.equal(url,'https://openrouter.ai/api/v1/chat/completions');
    const body=JSON.parse(String(init.body));
    assert.equal(body.model,'z-ai/glm-5.3-flash');
    assert.equal(body.stream,true);
    assert.deepEqual(body.provider,{sort:'latency',require_parameters:true,only:['wafer']});
    assert.deepEqual(body.reasoning,{effort:'low'});
    return new Response(source,{headers});
  });
  const client=createLlm(readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',
    OPENROUTER_LLM_MODEL:'z-ai/glm-5.3-flash',OPENROUTER_LLM_REASONING:'low',OPENROUTER_LLM_PROVIDER:'wafer'}));
  const controller=new AbortController(), chunks:string[]=[];
  const request=client.chat([],[],controller.signal,text=>chunks.push(text),{stream:true});
  // Observe the rejection immediately, including when a request assertion fails.
  const settled=request.then(value=>({value}),error=>({error}));
  sink.enqueue(new TextEncoder().encode(': keepalive\n\n'+sse({delta:{reasoning:'hidden'}})+sse({delta:{content:'Привет.'}})));
  await setImmediate();
  try {assert.deepEqual(chunks,['Привет.']);}
  finally {controller.abort();await settled;}
  assert.ok(cancelled,'interrupt releases an idle OpenRouter stream');
});

test('OpenRouter retries a transient failure once before speech and never retries a spoken group',async t=>{
  const responses=[new Response(null,{status:503}),new Response(sse({delta:{content:'Ответ.'}})+end,{headers}),
    new Response(sse({delta:{content:'Слышно. Хвост'}}),{headers})];
  const requests:any[]=[], groups:string[]=[];
  t.mock.method(globalThis,'fetch',async(_url:string,init:RequestInit)=>{
    requests.push(JSON.parse(String(init.body)));return responses.shift()!;
  });
  const client=new CloudChatClient('OpenRouter','test','z-ai/glm-5.3-flash','low','wafer');
  const run=()=>cloudReply(client,[{role:'user',content:'Вопрос.'}],{id:1,signal:AbortSignal.timeout(3000)},
    3000,()=>{},text=>groups.push(text));
  assert.equal((await run()).content,'Ответ.');
  assert.deepEqual(groups,['Ответ.']);
  assert.deepEqual(requests[0],requests[1]);
  await assert.rejects(run());
  assert.equal(requests.length,3,'no second attempt after a committed sentence');
});

test('turn summary attributes HTTP headers, actual provider and public content to individual GLM attempts',async t=>{
 const {CallJournal}=await import('../src/diagnostics.ts');
 const journal=new CallJournal({});
 journal.record('server','dialogue.submit',{turnId:7,utteranceId:1});
 const data='data: '+JSON.stringify({provider:'Relace',choices:[{delta:{content:'Ответ.'}}]})+'\n\n'+
   'data: '+JSON.stringify({choices:[{finish_reason:'stop'}]})+'\n\ndata: [DONE]\n\n';
 let calls=0;
 t.mock.method(globalThis,'fetch',async()=>++calls===1?
   Response.json({error:{code:429,metadata:{provider_name:'Wafer'}}},{status:429}):
   new Response(data,{headers:{'content-type':'text/event-stream'}}));
 const client=new CloudChatClient('OpenRouter','test','z-ai/glm-5.3-flash','low','wafer',['relace']);
 await cloudReply(client,[],{id:7,signal:AbortSignal.timeout(3000)},2000,
   (event,detail)=>journal.record('server',event,detail),()=>journal.record('server','llm.first_group',{turnId:7}));
 const r=journal.snapshot().turnsV1.turns[0];
 assert.equal(r.requests,2);
 const [first,second]=r.llmAttempts;
 assert.deepEqual([first.attempt,first.provider,first.status,first.firstContent],[1,'wafer',429,undefined]);
 assert.deepEqual([second.attempt,second.provider,second.status],[2,'relace',200]);
 assert.ok(first.headers!>=first.request&&second.request>=first.headers!);
 assert.ok(second.headers!>=second.request&&second.firstContent!>=second.headers!&&r.at['llm.first_group']>=second.firstContent!);
 assert.equal(journal.snapshot().events.find(e=>e.event==='llm.provider')?.detail.attempt,2);
});
