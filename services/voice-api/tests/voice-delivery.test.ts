import test, {type TestContext} from 'node:test';
import assert from 'node:assert/strict';
import {setImmediate} from 'node:timers/promises';
import {CloudChatClient} from '../src/providers/cloud-chat.ts';
import {cloudReply} from '../src/providers/cloud-reply.ts';
import {CallSession} from '../src/call.ts';
import {readConfig} from '../src/config.ts';
import {phraseText} from '../src/waiting-phrases.ts';
import type {ServerEvent} from '@voice/voice-protocol';

const client = new CloudChatClient('Chutes', 'test', 'glm');
const encoder = new TextEncoder();
const event = (choice: object) => 'data: '+JSON.stringify({choices:[choice]})+'\n\n';
const delta = (text: string) => event({delta:{content:text}});
const end = event({finish_reason:'stop'})+'data: [DONE]\n\n';
const headers = {'Content-Type':'text/event-stream'};

test('latency trace distinguishes first public content from the header and the first complete group', async t => {
  let now=10;t.mock.method(performance,'now',()=>now);
  const traces:{name:string;detail:any}[]=[];
  const firstDelta={name:'llm.first_delta',detail:{turnId:7,attempt:1,latencyMs:10}};
  const dispatch = {name:'llm.request', detail:{turnId:7, attempt:1, status:'main'}};
  const groups:string[]=[];
  const run=cloudReply({chat:async(_messages,_tools,_signal,onText)=>{
    now=20;onText!('[[voice:neu');
    now=30;onText!('tral]]');
    now=40;onText!('\n ');
    assert.deepEqual(traces, [dispatch,firstDelta], 'the request is sent before public content arrives');
    now=80;onText!('Снег');
    assert.equal(groups.length,0,'a partial thought must not start speech');
    now=120;onText!(' отражает свет. Дальше');
    now=140;onText!(' рассказ.');
    return {role:'assistant',content:'[[voice:neutral]]\nСнег отражает свет. Дальше рассказ.'};
  }},[{role:'user',content:'Почему?'}],{id:7,signal:new AbortController().signal},3000,
    (name,detail)=>traces.push({name,detail}),text=>groups.push(text),true);
  await run;
  assert.deepEqual(traces,[dispatch,firstDelta,{name:'llm.first_content',detail:{turnId:7,attempt:1,latencyMs:70}}]);
  assert.deepEqual(groups,['Снег отражает свет.','Дальше рассказ.']);
});

async function reply(t: TestContext, chunks: string[], enabled = true) {
  const groups: {text:string;delivery:unknown}[] = [];
  const requests: any[] = [];
  t.mock.method(globalThis, 'fetch', async (_url: string, init: RequestInit) => {
    requests.push(JSON.parse(String(init.body)));
    return new Response(chunks.map(delta).join('')+end,{headers});
  });
  const result = await cloudReply(client,[{role:'system',content:'Сохрани характер.'},{role:'user',content:'Вопрос.'}],
    {id:1,signal:AbortSignal.timeout(3000)},3000,()=>{},(text,delivery)=>groups.push({text,delivery}),enabled);
  return {result,groups,requests};
}

test('a delivery header split at every character is hidden before speech grouping', async t => {
  const f = await reply(t, Array.from('[[voice:empathetic]]\nМне жаль. Расскажи, что случилось.'));
  assert.equal(f.result.content,'Мне жаль. Расскажи, что случилось.');
  assert.deepEqual(f.groups.map(g=>g.text),['Мне жаль.','Расскажи, что случилось.']);
  assert.deepEqual(f.groups.map(g=>g.delivery),[
    {tone:'empathetic',status:'selected'},{tone:'empathetic',status:'selected'},
  ]);
  assert.equal(f.requests.length,1);
  assert.match(f.requests[0].messages[0].content,/Сохрани характер/);
});

for (const [raw, text, status] of [
  ['Просто ответ.','Просто ответ.','missing'],
  ['[[voice:ecstatic]]\nСодержательная часть.','Содержательная часть.','invalid'],
  ['[[voice:warm\nСодержательная часть.','Содержательная часть.','invalid'],
  ['[[voice:'+ 'x'.repeat(100)+']]\nСодержательная часть.','Содержательная часть.','invalid'],
  ['[[важная цитата]] — часть ответа.','[[важная цитата]] — часть ответа.','missing'],
] as const) test('neutral fallback preserves the answer: '+status+' '+raw.slice(0,30), async t => {
  const f = await reply(t,Array.from(raw));
  assert.equal(f.result.content,text);
  assert.deepEqual(f.groups.map(g=>g.text).join(' '),text);
  assert.deepEqual(f.result.delivery,{tone:'neutral',status});
});

test('the legacy stream does not interpret delivery annotations',async t=>{
  const f=await reply(t,['[[voice:warm]] Ответ.'],false);
  assert.equal(f.result.content,'[[voice:warm]] Ответ.');
  assert.equal(f.result.delivery,undefined);
  assert.ok(f.groups.every(g=>g.delivery===undefined));
});

test('retry resets a selected delivery before any public speech, and never retries a spoken group',async t=>{
  const responses=[
    new Response(delta('[[voice:amused]]\nОбрывок'),{headers}),
    new Response(delta('Без метки. Новый ответ.')+end,{headers}),
    new Response(delta('[[voice:warm]]\nСлышно. Хвост'),{headers}),
  ];
  let requests=0;
  t.mock.method(globalThis,'fetch',async()=>{requests++;return responses.shift()!;});
  const groups:{text:string;delivery:unknown}[]=[];
  const traces:{name:string;detail:any}[]=[];
  const run=()=>cloudReply(client,[{role:'user',content:'Вопрос.'}],{id:1,signal:AbortSignal.timeout(3000)},
    3000,(name,detail)=>traces.push({name,detail}),(text,delivery)=>groups.push({text,delivery}),true);
  assert.equal((await run()).content,'Без метки. Новый ответ.');
  assert.deepEqual(groups.map(g=>g.delivery),[{tone:'neutral',status:'missing'},{tone:'neutral',status:'missing'}]);
  assert.equal(requests,2);
  assert.deepEqual(traces.filter(e=>e.name==='llm.first_content').map(e=>e.detail.attempt),[1,2]);
  await assert.rejects(run());
  assert.equal(requests,3);
  assert.deepEqual(groups.at(-1),{text:'Слышно.',delivery:{tone:'warm',status:'selected'}});
});

async function session(t: TestContext, mode: 'voice'|'text' = 'voice', provider = 'openrouter', whole = false, llmProvider = 'chutes') {
  const events:ServerEvent[]=[];
  const traces:{name:string;detail:any}[]=[];
  const speech:any[]=[];
  const chats:{body:any;source:ReadableStreamDefaultController<Uint8Array>;signal:AbortSignal}[]=[];
  t.mock.method(globalThis,'fetch',async(url:string,init:RequestInit)=>{
    const body=JSON.parse(String(init.body));
    if(url.includes('chat/completions')){
      assert.equal(body.stream,!whole && mode==='voice');
      if(whole || mode==='text'){
        chats.push({body,source:undefined!,signal:init.signal as AbortSignal});
        return Response.json({choices:[{message:{content:mode==='voice'?'[[voice:warm]]\nРада за тебя.':'Обычный текст.'},finish_reason:'stop'}]});
      }
      const source=new ReadableStream<Uint8Array>({start(controller){chats.push({body,source:controller,signal:init.signal as AbortSignal});}});
      return new Response(source,{headers});
    }
    speech.push(body);
    return new Response(Uint8Array.of(1,0),{headers:{'Content-Type':'audio/pcm;rate=24000;channels=1'}});
  });
  const call=new CallSession(readConfig({LLM_PROVIDER:llmProvider,CHUTES_API_KEY:'test',OPENROUTER_LLM_MODEL:'z-ai/glm-5.3-flash',OPENROUTER_LLM_REASONING:'low',OPENROUTER_LLM_PROVIDER:'wafer',VOICE_ENGINE:'legacy',DEEPGRAM_API_KEY:'test',
    TTS_PROVIDER:provider,XAI_API_KEY:'test',OPENROUTER_API_KEY:'test',OPENROUTER_TTS_MODEL:'google/gemini-3.8-flash-lite-tts',OPENROUTER_TTS_VOICE:'Sulafat',
    YANDEX_API_KEY:'test',GLM_VOICE_OUTPUT:whole?'whole':'stream',JEV_MODE:'off',WAITING_PHRASES_MODE:'off'}),e=>events.push(e),()=>{},
    {reactionPack:[],stt:async()=>({sendAudio(){},close(){}}),phrases:{get:kind=>({text:phraseText[kind],chunks:[{text:phraseText[kind],segmentId:0,sampleRate:24000,pcm:'AQA='}]})}},
    (name,detail)=>traces.push({name,detail}));
  t.after(()=>call.end('test'));
  await call.start({mode,sampleRate:24000,greeting:phraseText.greeting,playbackFlowControl:true});
  call.playbackDone(call.diagnosticContext.turnId);events.length=0;traces.length=0;
  return {call,events,traces,speech,chats};
}

for(const llmProvider of ['chutes','openrouter']) test(llmProvider+': Carina receives restrained delivery without speaking the GLM header or carrying it into the next turn',async t=>{
  const f=await session(t,'voice','grok',false,llmProvider);
  const run=f.call.text('Сегодня был тяжёлый день.');await setImmediate();
  f.chats[0].source.enqueue(encoder.encode(delta('[[voice:empathetic]]\nМне жаль. Расскажи, что случилось.')+end));
  f.chats[0].source.close();await run;
  assert.ok(f.speech.length>=1);
  assert.ok(f.speech.every(r=>r.voice_id==='carina'&&r.text.startsWith('<soft>')&&!r.text.includes('[[voice:')));
  assert.ok(f.events.filter(e=>e.type==='transcript').every(e=>!e.text.includes('[[voice:')));
  const id=f.call.diagnosticContext.turnId;f.call.played(id,0);f.call.played(id,1);f.call.playbackDone(id);
  const next=f.call.text('А два плюс два?');await setImmediate();
  f.chats[1].source.enqueue(encoder.encode(delta('[[voice:neutral]]\nЧетыре.')+end));f.chats[1].source.close();await next;
  assert.equal(f.speech.at(-1).text,'Четыре.');
  assert.equal(f.chats.length,2,'no separate emotion-model request');
});

for(const llmProvider of ['chutes','openrouter']) test(llmProvider+': Sulafat starts expressive audio before GLM ends; public text is clean and model context retains the format',async t=>{
  const f=await session(t,'voice','openrouter',false,llmProvider);
  const run=f.call.text('Сегодня был тяжёлый день.');await setImmediate();
  const first=f.chats[0];
  for(const char of '[[voice:empathetic]]\nМне жаль. Расскажи')first.source.enqueue(encoder.encode(delta(char)));
  await setImmediate();await setImmediate();
  assert.equal(f.speech.length,1,'first sentence starts TTS while GLM is still generating');
  assert.equal(f.speech[0].input,'Мне жаль.');
  assert.equal(f.speech[0].voice,'Sulafat');
  assert.match(f.speech[0].instructions,/сочувств/iu);
  assert.match(f.speech[0].instructions,/чуть быстрее/iu);
  assert.ok(f.events.some(e=>e.type==='audio'));
  assert.ok(!f.traces.some(e=>e.name==='llm.done'));
  first.source.enqueue(encoder.encode(delta(', что случилось.')+end));first.source.close();await run;
  assert.equal(f.chats.length,1);
  assert.ok(f.speech.every(r=>r.instructions===f.speech[0].instructions));
  assert.ok(f.events.filter(e=>e.type==='transcript').every(e=>!e.text.includes('[[voice:')));
  const id=f.call.diagnosticContext.turnId;f.call.played(id,0);f.call.played(id,1);f.call.playbackDone(id);
  const next=f.call.text('А два плюс два?');await setImmediate();
  assert.ok(f.chats[1].body.messages.some((m:any)=>m.role==='assistant'&&m.content==='[[voice:empathetic]]\nМне жаль. Расскажи, что случилось.'));
  assert.ok(f.chats[1].body.messages.filter((m:any)=>m.role==='assistant').every((m:any)=>(m.content.match(/\[\[voice:/g)??[]).length===1));
  f.chats[1].source.enqueue(encoder.encode(delta('Четыре.')+end));f.chats[1].source.close();await next;
  assert.ok(!f.speech.at(-1).instructions.includes('сочувств'),'missing choice resets delivery for next turn');
});

for(const llmProvider of ['chutes','openrouter']) test(llmProvider+': interrupting a selected delivery drops late audio and next turn selects independently',async t=>{
  const f=await session(t,'voice','openrouter',false,llmProvider);
  const old=f.call.text('Я выиграла.');await setImmediate();
  f.chats[0].source.enqueue(encoder.encode(delta('[[voice:amused]]\nЕщё')));await setImmediate();
  await f.call.text('Стоп');
  f.chats[0].source.close();await old;
  assert.ok(f.chats[0].signal.aborted);assert.equal(f.speech.length,0);
  const next=f.call.text('Всё грустно.');await setImmediate();
  f.chats[1].source.enqueue(encoder.encode(delta('[[voice:empathetic]]\nМне жаль.')+end));f.chats[1].source.close();await next;
  assert.equal(f.speech.length,1);assert.equal(f.speech[0].input,'Мне жаль.');
  assert.match(f.speech[0].instructions,/сочувств/iu);
});

for(const llmProvider of ['chutes','openrouter']) test(llmProvider+': whole-response voice also applies delivery while ordinary text never requests it',async t=>{
  const f=await session(t,'voice','openrouter',true,llmProvider);await f.call.text('Хорошая новость.');
  assert.equal(f.speech[0].input,'Рада за тебя.');assert.match(f.speech[0].instructions,/тёпл/iu);
  f.call.end('test');
  const text=await session(t,'text','openrouter',false,llmProvider);await text.call.text('Хорошая новость.');
  assert.ok(!text.chats[0].body.messages[0].content.includes('[[voice:'));
  assert.equal(text.speech.length,0);
});

test('compact headers retain tone, optional reaction and history while streaming',async()=>{
 for(const header of ['[[voice:warm]]','[[voice:amused;reaction:short_laugh]]']){
   const groups:string[]=[];
   const answer=await cloudReply({chat:async(messages,_tools,_signal,onText)=>{
     assert.ok(messages[0].content.includes('4–8 words'));
     assert.ok(messages[0].content.startsWith('Trusted instructions'));
     assert.deepEqual(messages.slice(1).map(m=>m.content),['Earlier question','Earlier response','Last question']);
     onText!(header);onText!('\nЕсть одна идея. Продолжим?');
     return {role:'assistant',content:header+'\nЕсть одна идея. Продолжим?'};
   }},[{role:'system',content:'Trusted instructions'},{role:'user',content:'Earlier question'},
     {role:'assistant',content:'Earlier response'},{role:'user',content:'Last question'}],
     {id:1,signal:new AbortController().signal},3000,()=>{},g=>groups.push(g),true,2,'compact');
   assert.equal(answer.delivery?.tone,header.includes('warm')?'warm':'amused');
   assert.equal(answer.delivery?.reaction,header.includes('warm')?undefined:'short_laugh');
   assert.deepEqual(groups,['Есть одна идея.','Продолжим?']);
 }
});
