import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer,request } from 'node:http';
import { prepareMistralSpeech } from '../src/providers/mistral-http-tts.ts';
import test from 'node:test';
import { WebSocketServer, type WebSocket } from 'ws';
import { openMistralSpeech, mistralSpeechControls } from '../src/providers/mistral-tts.ts';
import { ttsProvider } from '../src/providers/tts.ts';
import { readConfig } from '../src/config.ts';
import { CallSession } from '../src/call.ts';
import { phraseText } from '../src/waiting-phrases.ts';
import { getVoiceCapabilities } from '../src/voice-capabilities.ts';
import { createVoiceBehavior } from '../src/voice-behavior.ts';
import { sharedTtsBudget } from '../src/providers/tts-budget.ts';
import type { SpeechOptions } from '../src/providers/types.ts';

async function fixture(t: {after: (callback: () => void) => void}, onFlush: (ws: WebSocket) => void, confirm = (session: Record<string, unknown>) => session) {
  const server = new WebSocketServer({host:'127.0.0.1', port:0});
  t.after(() => {
    for (const ws of server.clients) ws.terminate();
    server.close();
  });
  const messages: unknown[] = [];
  let closed = Promise.resolve();
  server.on('connection', (ws, req) => {
    assert.equal(req.url, '/speech?model=voxtral-mini-tts-3-0');
    assert.equal(req.headers.authorization, 'Bearer test-token');
    closed = once(ws, 'close').then(() => {});
    ws.send(JSON.stringify({type:'session.created'}));
    ws.on('message', raw => {
      const event = JSON.parse(raw.toString());
      messages.push(event);
      if (event.type === 'session.update') ws.send(JSON.stringify({type:'session.updated', session:confirm(event.session)}));
      if (event.type === 'input_text.flush') onFlush(ws);
    });
  });
  await once(server, 'listening');
  const address = server.address();
  assert(address && typeof address !== 'string');
  const controller = new AbortController();
  const group = 'mistral-test:' + address.port;
  const options: SpeechOptions = {
    key:'test-token', model:'voxtral-mini-tts-3-0', voice:'voice_3132', url:`ws://127.0.0.1:${address.port}/speech`,
    quota:{group, maxConcurrent:1}, signal:controller.signal, onAudio:() => {}, onSegmentEnd:() => {},
  };
  return {options, controller, group, messages, waitForClose:() => closed};
}

const delta = (ws: WebSocket, audio_data: string) => ws.send(JSON.stringify({type:'speech.audio.delta', audio_data}));
const done = (ws: WebSocket) => ws.send(JSON.stringify({type:'speech.audio.done'}));
const floatPcm = (...samples: number[]) => {
  const buffer = Buffer.alloc(samples.length * 4);
  samples.forEach((value, i) => buffer.writeFloatLE(value, i * 4));
  return buffer;
};

const sampleWav = Buffer.from('524946462800000057415645666d74201000000001000100c05d000080bb0000020010006461746104000000004000c0', 'hex');

for(const mode of ['send','cancel','interrupt','failure'] as const)test('preconnected Tatiana '+mode+' respects quota and sends at most once',{timeout:3000},async t=>{
  const bodies:string[]=[];
  const server=createServer(async (req,res)=>{
    let text='';
    for await(const part of req)text+=part;
    bodies.push(text);
    if(mode==='interrupt'){controller.abort();return;}
    if(mode==='failure'){res.writeHead(500);res.end();return;}
    res.setHeader('content-type','text/event-stream');
    res.end(audioEvents()+'data: {"type":"speech.audio.done"}\n\n');
  });
  server.listen(0,'127.0.0.1');
  t.after(()=>{server.closeAllConnections();server.close();});
  await once(server,'listening');
  const addr=server.address();assert(addr&&typeof addr!=='string');
  const controller=new AbortController(),signal=controller.signal;
  const group='endpoint:https://test:'+addr.port;
  const lease=await sharedTtsBudget.acquire({group,kind:'useful',owner:'other',signal:new AbortController().signal});
  t.after(()=>lease.release());
  const connected=once(server,'connection');
  const pending=request({host:'127.0.0.1',port:addr.port,method:'POST'});
  const outcomes:string[]=[];
  if(mode==='send')t.mock.timers.enable({apis:['setTimeout']});
  prepareMistralSpeech(signal,()=>pending,5000,s=>outcomes.push(s));
  if(mode==='send')t.mock.timers.tick(3374);
  let duplicate=false;
  prepareMistralSpeech(signal,()=>{duplicate=true;return pending;});
  const [socket]=await connected;
  const fallback=t.mock.method(globalThis,'fetch',async()=>{throw Error('unexpected retry');});
  const chunks:Buffer[]=[];
  const speech=await ttsProvider(readConfig({TTS_PROVIDER:'mistral'})).openSpeech({
    key:'test',model:'voxtral-mini-tts-3-0',voice:'voice_3132',url:'https://test:'+addr.port,signal,
    quota:{group,maxConcurrent:1},conversationReply:true,onSegmentEnd(){},
    onAudio(chunk){chunks.push(Buffer.from(chunk.pcm,'base64'));}
  });
  speech.append('Как дела?');
  const done=speech.finish();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(duplicate,false);
  assert.equal(socket.bytesRead,0);
  assert.equal(pending.headersSent,false);
  assert.equal(pending.hasHeader('authorization'),false);
  if(mode==='cancel'){
    controller.abort();await assert.rejects(done);
    assert.equal(pending.destroyed,true);assert.equal(bodies.length,0);
  }else{
    lease.release();
    if(mode==='interrupt'){await assert.rejects(done);assert.equal(chunks.length,0);}
    else if(mode==='failure')await assert.rejects(done,/HTTP 500/);
    else {await done;assert.deepEqual(Buffer.concat(chunks),sampleWav.subarray(44));}
    assert.equal(bodies.length,1);assert.match(JSON.parse(bodies[0]).input,/Как дела/);
  }
  assert.deepEqual(outcomes,[mode==='cancel'?'cancelled':'used']);
  assert.equal(fallback.mock.calls.length,0);
});

for(const ttl of [2500,5000])test('preparation expiry '+ttl+'ms returns to ordinary dispatch without an extra synthesis',async t=>{
  t.mock.timers.enable({apis:['setTimeout']});
  const c=new AbortController();
  const pending=new (await import('node:events')).EventEmitter();
  let closed=0;
  const create=()=>Object.assign(pending,{destroy(){closed++;}}) as unknown as ReturnType<typeof request>;
  const outcomes:string[]=[];
  prepareMistralSpeech(c.signal,create,ttl,s=>outcomes.push(s));
  t.mock.timers.tick(ttl-1);assert.equal(closed,0);
  t.mock.timers.tick(1);
  pending.emit('close');
  assert.deepEqual(outcomes,['expired']);
  assert.equal(closed,1);
  const real=t.mock.method(globalThis,'fetch',async()=>new Response(audioEvents()+'data: {"type":"speech.audio.done"}\n\n',
    {headers:{'content-type':'text/event-stream'}}));
  const speech=await ttsProvider(readConfig({TTS_PROVIDER:'mistral'})).openSpeech({
    key:'test',model:'voxtral-mini-tts-3-0',voice:'voice_3132',url:'https://test',signal:c.signal,
    conversationReply:true,onSegmentEnd(){},onAudio(){}
  });
  speech.append('Ответ.');await speech.finish();
  assert.equal(real.mock.calls.length,1);
});
function audioEvents() {
  const delta = (audio:Buffer) => 'data: '+JSON.stringify({type:'speech.audio.delta', audio_data:audio.toString('base64')})+'\r\n\r\n';
  return delta(sampleWav.subarray(0, 9))+delta(sampleWav.subarray(9, 47))+delta(sampleWav.subarray(47));
}

for (const denied of [0,1]) test(`Tatiana HTTP 403 on segment ${denied} is explicit, never retried and leaves the call usable`, {timeout:3000}, async t=>{
  let requests=0;
  t.mock.method(globalThis,'fetch',async()=>{
    if(requests++===denied)return new Response('private denial text',{status:403,headers:{'content-type':'text/html; private-parameter'}});
    return new Response(audioEvents()+'data: {"type":"speech.audio.done"}\n\n',{headers:{'Content-Type':'text/event-stream'}});
  });
  const config=readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',TTS_PROVIDER:'mistral',
    MISTRAL_API_KEY:'test',MISTRAL_TTS_VOICE:'voice_3132',VOICE_ENGINE:'legacy',DEEPGRAM_API_KEY:'test',
    WAITING_PHRASES_MODE:'off',MISTRAL_TTS_PRECONNECT:'0'});
  const events:any[]=[],traces:any[]=[];
  let first=true;
  const call=new CallSession(config,e=>events.push(e),()=>{},{
    stt:async()=>({sendAudio(){},close(){}}),
    phrases:{get:kind=>({text:phraseText[kind],chunks:[{text:phraseText[kind],pcm:'AQA=',sampleRate:24000,segmentId:0}]})},
    llm:{chat:async(_messages,_tools,_signal,onText)=>{
      let content='[[voice:warm]]\nДавай продолжим разговор.';
      if(first && denied===1){
        first=false;
        onText?.('[[voice:warm]]\nЗвучит здорово! ');
        await new Promise(resolve=>setImmediate(resolve));
        onText?.('Расскажи подробнее.');
        content='[[voice:warm]]\nЗвучит здорово! Расскажи подробнее.';
      }else onText?.(content);
      return {role:'assistant',content};
    }},
  },(name,detail)=>traces.push({name,detail}));
  t.after(()=>call.end('test'));
  await call.start({mode:'voice',sampleRate:24000});
  call.playbackDone(call.diagnosticContext.turnId);
  events.length=0;
  await call.text('Я добралась до дома.');
  assert.equal(requests,denied+1);
  const errors=events.filter(e=>e.type==='error');
  assert.equal(errors.length,1);
  assert.match(errors[0].message,/Mistral.*403/);
  assert.equal(errors[0].message.includes('продолжение'),denied===1);
  if(denied)assert.ok(events.some(e=>e.type==='transcript'&&e.final&&e.text.includes('Расскажи подробнее.')));
  assert.ok(traces.some(e=>e.name==='tts.headers'&&e.detail.segmentId===denied&&e.detail.status===403&&e.detail.mode==='html'));
  assert.deepEqual(traces.filter(e=>e.name==='tts.failure').map(e=>e.detail.reason),['forbidden']);
  assert.doesNotMatch(JSON.stringify({events,traces}),/private/);
  events.length=0;
  await call.text('О чём мы говорили?');
  assert.equal(requests,denied+2);
  assert.ok(events.some(e=>e.type==='audio_end'));
  assert.ok(!events.some(e=>e.type==='error'||e.type==='ended'));
});

test('Tatiana live replies keep happy without automatic acceleration and emit PCM before finish', {timeout:3000}, async t => {
  const f = await fixture(t, ws => { delta(ws, floatPcm(.5).toString('base64')); done(ws); });
  const fetcher = t.mock.method(globalThis, 'fetch', async (_url:string, init:RequestInit) => {
    assert.deepEqual(JSON.parse(String(init.body)), {
      model:'voxtral-mini-tts-3-0', voice_id:'voice_3132', stream:true, response_format:'wav', expressiveness:3,
      input:'[emotion="happy"]Рада за тебя! Это отличная новость.',
    });
    const bytes = audioEvents()+'data: {"type":"speech.audio.done"}\r\n\r\n';
    const body = new ReadableStream<Uint8Array>({start(controller) {
      for (let i=0; i<bytes.length; i+=19) controller.enqueue(Buffer.from(bytes.slice(i, i+19)));
      controller.close();
    }});
    return new Response(body, {headers:{'Content-Type':'text/event-stream'}});
  });
  const segments:string[] = [];
  const chunks:Buffer[] = [];
  let end!: () => void;
  const first = new Promise<void>(resolve => { end = resolve; });
  const speech = await ttsProvider(readConfig({TTS_PROVIDER:'mistral'})).openSpeech({
    ...f.options, conversationReply:true, tone:'happy', pace:'fast',
    onAudio(chunk) { assert.equal(chunk.sampleRate, 24000); chunks.push(Buffer.from(chunk.pcm, 'base64')); },
    onSegmentEnd(_id, text) { segments.push(text); end(); },
  });
  speech.append('Рада за тебя!');
  speech.append('Это отличная новость.');
  await Promise.race([first,speech.done]);
  assert.equal(fetcher.mock.calls.length, 1);
  assert.deepEqual(Buffer.concat(chunks), sampleWav.subarray(44));
  assert.deepEqual(segments, ['Рада за тебя! Это отличная новость.']);
  await speech.finish();
});

test('Tatiana interruption cancels the HTTP stream and drops queued reply text', {timeout:3000}, async t => {
  const f = await fixture(t, ws => { delta(ws, floatPcm(.5).toString('base64')); done(ws); });
  let requestedSignal:AbortSignal|null|undefined;
  let cancelCount = 0;
  const fetcher = t.mock.method(globalThis, 'fetch', async (_url:string, init:RequestInit) => {
    requestedSignal = init.signal;
    return new Response(new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(Buffer.from(audioEvents())); },
      cancel() { cancelCount++; },
    }), {headers:{'Content-Type':'text/event-stream'}});
  });
  let started!: () => void;
  const first = new Promise<void>(resolve => { started = resolve; });
  const speech = await ttsProvider(readConfig({TTS_PROVIDER:'mistral'})).openSpeech({
    ...f.options, conversationReply:true, onAudio:started,
    onSegmentEnd() { assert.fail('interrupted segment must not finish'); },
  });
  speech.append('Первая часть ответа.');
  await Promise.race([first,speech.done]);
  speech.append('Оставшаяся часть.');
  const finished = speech.finish();
  f.controller.abort();
  await assert.rejects(finished, {name:'AbortError'});
  assert.equal(fetcher.mock.calls.length, 1);
  assert.equal(requestedSignal?.aborted, true);
  assert.equal(cancelCount, 1);
});

test('Mistral converts split Float32 samples to ordered PCM16 groups on one socket', {timeout:3000}, async t => {
  const wire = floatPcm(0.5, -0.5, 1.25, -1.25);
  const f = await fixture(t, ws => {
    delta(ws, wire.subarray(0, 3).toString('base64'));
    delta(ws, wire.subarray(3).toString('base64'));
    done(ws);
  });
  const segments: string[] = [];
  const pcm: Array<{id:number; samples:number[]}> = [];
  let firstEnded!: () => void;
  const first = new Promise<void>(resolve => { firstEnded = resolve; });
  const speech = await openMistralSpeech({
    ...f.options,
    onAudio:({pcm:chunk, sampleRate, segmentId}) => {
      assert.equal(sampleRate, 24000);
      const buffer = Buffer.from(chunk, 'base64');
      const samples = Array.from({length:buffer.length / 2}, (_, i) => buffer.readInt16LE(i * 2));
      pcm.push({id:segmentId, samples});
    },
    onSegmentEnd:(id, value) => { segments.push(`${id}:${value}`); if (id === 0) firstEnded(); },
  });
  speech.append('Привет [laugh].');
  await first;
  const samples = [16384, -16384, 32767, -32768];
  assert.deepEqual(pcm.flatMap(chunk => chunk.samples), samples);
  assert.ok(pcm.every(chunk => chunk.id === 0));
  speech.append('Дальше.');
  await speech.finish();
  assert.deepEqual(segments, ['0:Привет [laugh].', '1:Дальше.']);
  assert.deepEqual(pcm.filter(chunk => chunk.id === 1).flatMap(chunk => chunk.samples), samples);
  assert.deepEqual(f.messages, [
    {type:'session.update', session:{voice:'voice_3132', streaming_mode:'responsive', response_format:'pcm'}},
    {type:'input_text.append', text:'Привет laugh.'}, {type:'input_text.flush'},
    {type:'input_text.append', text:'Дальше.'}, {type:'input_text.flush'},
  ]);
  await f.waitForClose();
  assert.equal(sharedTtsBudget.state(f.group).running, 0);
});

test('Mistral abort discards audio waiting behind backpressure and queued text', {timeout:3000}, async t => {
  const f = await fixture(t, ws => {
    delta(ws, floatPcm(0.5).toString('base64'));
    delta(ws, floatPcm(-0.5).toString('base64'));
    done(ws);
  });
  let unblock!: () => void;
  let arrived!: () => void;
  const waiting = new Promise<void>(resolve => { unblock = resolve; });
  const first = new Promise<void>(resolve => { arrived = resolve; });
  const pcm: string[] = [];
  const speech = await openMistralSpeech({
    ...f.options,
    onAudio:async chunk => { pcm.push(chunk.pcm); arrived(); await waiting; },
    onSegmentEnd:() => assert.fail('cancelled audio completed'),
  });
  speech.append('Привет.');
  speech.append('Не отправлять.');
  await first;
  f.controller.abort();
  unblock();
  await assert.rejects(speech.done, {name:'AbortError'});
  await f.waitForClose();
  assert.deepEqual(pcm, ['AEA=']);
  assert.equal(f.messages.length, 3);
  assert.equal(sharedTtsBudget.state(f.group).running, 0);
});

test('Mistral rejects malformed Float32 audio without forwarding it', {timeout:3000}, async t => {
  const f = await fixture(t, ws => { delta(ws, floatPcm(0.5, NaN).toString('base64')); done(ws); });
  const received: string[] = [];
  const speech = await openMistralSpeech({...f.options, onAudio:chunk => { received.push(chunk.pcm); }});
  speech.append('Привет.');
  await assert.rejects(speech.finish(), /invalid audio stream/);
  assert.deepEqual(received, []);
  await f.waitForClose();
});

test('Mistral rejects a connection that ends before its group has completed', {timeout:3000}, async t => {
  const f = await fixture(t, ws => { ws.close(); });
  const speech = await openMistralSpeech(f.options);
  speech.append('Привет.');
  await assert.rejects(speech.finish(), /closed before synthesis finished/);
  await f.waitForClose();
});

test('Mistral records a provider policy rejection without logging remote text', {timeout:3000}, async t => {
  const f = await fixture(t, ws => { ws.close(4403, 'remote reason'); });
  const traces: unknown[] = [];
  const speech = await openMistralSpeech({
    ...f.options,
    trace:(name, detail) => { if (name === 'tts.mistral_close') traces.push(detail); },
  });
  speech.append('Привет.');
  await assert.rejects(speech.finish(), /rejected by provider policy/);
  assert.deepEqual(traces, [{code:4403, policyRejection:true}]);
  await f.waitForClose();
});

test('Tatiana applies the resolved tone inline without an extra WebSocket exchange', {timeout:3000}, async t => {
  const turn = await fixture(t, ws => { delta(ws, floatPcm(0.5).toString('base64')); done(ws); });
  const emitted: string[] = [];
  const speech = await openMistralSpeech({
    ...turn.options,
    delivery:{requested:'curious',allowed:'curious',applied:'mistral.curious',
      recipeVersion:getVoiceCapabilities({provider:'mistral',model:turn.options.model,voice:turn.options.voice,language:'auto'}).toneRecipes.curious!.version},
    onAudio:chunk => { emitted.push(chunk.text); },
  });
  const text = 'Что тебе в этом понравилось [laugh]?';
  speech.append(text);
  await speech.finish();
  assert.deepEqual(emitted, [text]);
  assert.deepEqual(turn.messages.slice(1), [
    {type:'input_text.append',text:'[emotion=curious]Что тебе в этом понравилось laugh?'},
    {type:'input_text.flush'},
  ]);
});

for(const tone of ['happy','surprised','playful'] as const)test(`Tatiana streams ${tone} on the existing append/flush`,{timeout:3000},async t=>{
  const f=await fixture(t,ws=>{delta(ws,floatPcm(.5).toString('base64'));done(ws);});
  const speech=await openMistralSpeech({...f.options,tone});
  speech.append('Какая новость!');await speech.finish();
  assert.deepEqual(f.messages,[
    {type:'session.update',session:{voice:'voice_3132',streaming_mode:'responsive',response_format:'pcm',expressiveness:4}},
    {type:'input_text.append',text:`[emotion=${tone}]Какая новость!`},
    {type:'input_text.flush'},
  ]);
});

for(const variant of ['neutral','empathetic','unknown','restricted'] as const)test(`Mistral keeps default strength for ${variant}`,{timeout:3000},async t=>{
  const f=await fixture(t,ws=>{delta(ws,floatPcm(.5).toString('base64'));done(ws);});
  const identity={provider:'mistral',model:f.options.model,voice:f.options.voice,language:'auto'};
  const speech=await openMistralSpeech({...f.options,
    voice:variant==='unknown'?'future':f.options.voice,
    tone:variant==='empathetic'?'empathetic':variant==='neutral'?'neutral':'happy',
    ...(variant==='restricted'?{behavior:createVoiceBehavior({instructions:'Formal.',voice:identity,behavior:{version:1,allowedTones:['neutral']}})}:{}),
  });
  speech.append('Понимаю.');await speech.finish();
  const update=f.messages[0] as {session:Record<string,unknown>};
  assert.equal(update.session.expressiveness,undefined,'unknown identity, neutral and policy clamp do not inherit a stronger setting');
});

test('Mistral does not silently accept an ignored expressiveness setting',{timeout:3000},async t=>{
  const f=await fixture(t,()=>assert.fail('unconfirmed configuration must not send text'),session=>({...session,expressiveness:2}));
  await assert.rejects(openMistralSpeech({...f.options,tone:'happy'}),/invalid audio stream/);
  await f.waitForClose();
  assert.equal(f.messages.length,1);
  assert.equal(sharedTtsBudget.state(f.group).running,0);
});


for(const restricted of [false,true])test(`Mistral reapplies policy-limited pace on every flushed group; restricted=${restricted}`,{timeout:3000},async t=>{
 const f=await fixture(t,ws=>{delta(ws,floatPcm(.5).toString('base64'));done(ws);});
 const behavior=createVoiceBehavior({instructions:'An engaged companion.',voice:{provider:'mistral',model:f.options.model,voice:f.options.voice,language:'auto'},
  behavior:{version:1,allowedTones:['neutral','happy'],allowedPaces:restricted?['normal']:['normal','fast','slow']}});
 const traces:any[]=[];
 const speech=await openMistralSpeech({...f.options,tone:'happy',pace:'fast',behavior,trace:(event,detail)=>traces.push({event,detail})});
 speech.append('Какая новость [pace=slow]!');speech.append('Поздравляю!');await speech.finish();
 const texts=(f.messages as any[]).filter(e=>e.type==='input_text.append').map(e=>e.text);
 assert.deepEqual(texts,[`[emotion=happy]${restricted?'':'[pace=fast]'}Какая новость pace=slow!`,`[emotion=happy]${restricted?'':'[pace=fast]'}Поздравляю!`]);
 assert.ok(traces.some(e=>e.event==='tts.mistral_controls'&&e.detail.requestedPace==='fast'&&e.detail.appliedPace===(restricted?'normal':'fast')));
});

test('offline Tatiana chuckle uses its own confirmed strength, not a tone inferred from text',{timeout:3000},async t=>{
 const f=await fixture(t,ws=>{delta(ws,floatPcm(.5).toString('base64'));done(ws);});
 const nativeRecipe=getVoiceCapabilities({provider:'mistral',model:f.options.model,voice:f.options.voice,language:'auto'}).offlineEffectRecipes.short_laugh!;
 const speech=await openMistralSpeech({...f.options,nativeRecipe});speech.append('Ха.');await speech.finish();
 assert.equal((f.messages[0] as any).session.expressiveness,4);
 assert.equal((f.messages[1] as any).text,'[chuckle]');
});

test('Tatiana joins ready answer text before flush and starts before finish', {timeout:3000}, async t => {
  const f = await fixture(t, ws => { delta(ws, floatPcm(.5).toString('base64')); done(ws); });
  const segments: string[] = [];
  let endFirst!: () => void;
  const firstEnded = new Promise<void>(resolve => { endFirst = resolve; });
  const reply = await openMistralSpeech({
    ...f.options, conversationReply:true, tone:'happy', pace:'fast',
    onSegmentEnd:(id, text) => { segments.push(text); if (id === 0) endFirst(); },
  });
  reply.append('Вот это новость!');
  reply.append('Рада за тебя!');
  await firstEnded;
  reply.append('Как отметишь?');
  await reply.finish();
  assert.deepEqual(f.messages, [
    {type:'session.update', session:{voice:'voice_3132', streaming_mode:'responsive', response_format:'pcm', expressiveness:3}},
    {type:'input_text.append', text:'[emotion=happy]Вот это новость! Рада за тебя!'},
    {type:'input_text.flush'},
    {type:'input_text.append', text:'[emotion=happy]Как отметишь?'},
    {type:'input_text.flush'},
  ]);
  assert.deepEqual(segments, ['Вот это новость! Рада за тебя!', 'Как отметишь?']);
  await f.waitForClose();
  assert.equal(sharedTtsBudget.state(f.group).running, 0);
});

for (const tone of [undefined, 'neutral', 'empathetic'] as const) test(
  `Tatiana conversation uses strength three for ${tone ?? 'a missing tone'}`, {timeout:3000}, async t => {
    const f = await fixture(t, ws => { delta(ws, floatPcm(.5).toString('base64')); done(ws); });
    const reply = await openMistralSpeech({...f.options, conversationReply:true, tone});
    reply.append('Я тебя слышу.');
    await reply.finish();
    assert.deepEqual(f.messages, [
      {type:'session.update', session:{voice:'voice_3132', streaming_mode:'responsive', response_format:'pcm', expressiveness:3}},
      {type:'input_text.append', text:(tone === 'empathetic' ? '[emotion=warm]' : '')+'Я тебя слышу.'},
      {type:'input_text.flush'},
    ]);
  },
);

test('Tatiana honors a neutral-only role even in a live reply', {timeout:3000}, async t => {
  const f = await fixture(t, ws => { delta(ws, floatPcm(.5).toString('base64')); done(ws); });
  const behavior = createVoiceBehavior({instructions:'Formal.', voice:{
    provider:'mistral', model:f.options.model, voice:f.options.voice, language:'auto',
  }, behavior:{version:1, allowedTones:['neutral']}});
  const reply = await openMistralSpeech({...f.options, conversationReply:true, behavior, tone:'happy', pace:'fast'});
  reply.append('Понимаю.');
  await reply.finish();
  assert.deepEqual(f.messages, [
    {type:'session.update', session:{voice:'voice_3132', streaming_mode:'responsive', response_format:'pcm'}},
    {type:'input_text.append', text:'Понимаю.'},
    {type:'input_text.flush'},
  ]);
});

test('Tatiana drops a ready conversation group if the call is interrupted before dispatch', {timeout:3000}, async t => {
  const f = await fixture(t, () => assert.fail('cancelled group was sent'));
  const reply = await openMistralSpeech({...f.options, conversationReply:true});
  reply.append('Привет!');
  reply.append('Как ты?');
  f.controller.abort();
  await assert.rejects(reply.done, {name:'AbortError'});
  await f.waitForClose();
  assert.equal(f.messages.length, 1);
  assert.equal(sharedTtsBudget.state(f.group).running, 0);
});

test('Tatiana can use three shared slots without raising the other provider budgets',async t=>{
  const f=await fixture(t,()=>{});
  const config=readConfig({TTS_PROVIDER:'mistral',TTS_QUOTA_GROUP:'tatiana-pilot',
    MISTRAL_TTS_MAX_CONCURRENT:'3',GROK_TTS_MAX_CONCURRENT:'4'});
  const tatiana=ttsProvider(config);
  assert.equal(ttsProvider({...config,TTS_PROVIDER:'grok'}).budget.maxConcurrent,4);
  assert.equal(ttsProvider({...config,TTS_PROVIDER:'openrouter'}).budget.maxConcurrent,1);
  assert.equal(tatiana.budget.maxConcurrent,3);
  const account='account:tatiana-pilot';
  let release!:()=>void;
  const held=new Promise<void>(resolve=>{release=resolve;});
  const fetcher=t.mock.method(globalThis,'fetch',async()=>{
    await held;
    return new Response(audioEvents()+'data: {"type":"speech.audio.done"}\r\n\r\n',
      {headers:{'Content-Type':'text/event-stream'}});
  });
  const requests=['a','b','c','d'].map(async owner=>{
    const speech=await tatiana.openSpeech({...f.options,conversationReply:true,owner});
    speech.append('Проверка голоса.');
    await speech.finish();
  });
  const settled=Promise.allSettled(requests);
  try{
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(fetcher.mock.callCount(),3);
    assert.deepEqual(sharedTtsBudget.state(account),{running:3,queued:1});
  }finally{release();await settled;}
  await Promise.all(requests);
  assert.equal(fetcher.mock.callCount(),4);
  assert.deepEqual(sharedTtsBudget.state(account),{running:0,queued:0});
});

test('Tatiana admission distinguishes HTTP 500 from two expired neighbours and recovers without retries',async t=>{
  const f=await fixture(t,()=>{});
  t.mock.timers.enable({apis:['setTimeout']});
  let calls=0,release!:()=>void;
  const slow=new Promise<void>(resolve=>{release=resolve;});
  t.mock.method(globalThis,'fetch',async()=>{
    calls++;
    if(calls===1)return new Response('',{status:500});
    if(calls===2)await slow;
    return new Response(audioEvents()+'data: {"type":"speech.audio.done"}\r\n\r\n',
      {headers:{'Content-Type':'text/event-stream'}});
  });
  const errors:string[]=[],ended:string[]=[];
  const account='account:admission';
  async function speak(owner:string){
    const speech=await ttsProvider(readConfig({TTS_PROVIDER:'mistral',TTS_QUOTA_GROUP:'admission'})).openSpeech({
      ...f.options,conversationReply:true,owner,onSegmentEnd:()=>ended.push(owner),
      trace:(name,d)=>{
        if(name==='tts.headers'&&d?.status===500)errors.push(owner+' http_500');
        if(name==='tts.budget'&&d?.phase==='rejected')errors.push(owner+' '+d.reason);
      },
    });
    speech.append('Проверка голоса.');await speech.finish();
  }
  await assert.rejects(speak('solo'),/HTTP 500/);
  const a=speak('a');
  const rejected=['b','c'].map(owner=>assert.rejects(speak(owner),/queue_timeout/));
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(sharedTtsBudget.state(account),{running:1,queued:2});
  t.mock.timers.tick(1501);await Promise.all(rejected);
  assert.deepEqual(errors,['solo http_500','b queue_timeout','c queue_timeout']);
  t.mock.timers.tick(2165);release();await a;await speak('next');
  assert.equal(calls,3);
  assert.deepEqual(ended,['a','next']);
  assert.deepEqual(sharedTtsBudget.state(account),{running:0,queued:0});
});

test('failed Tatiana preparation reports once and releases the turn for a new connection',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const c=new AbortController(),outcomes:string[]=[];
 const {EventEmitter}=await import('node:events');
 const pending=Object.assign(new EventEmitter(),{destroy(){}}) as unknown as ReturnType<typeof request>;
 prepareMistralSpeech(c.signal,()=>pending,5000,s=>outcomes.push(s));
 pending.emit('error',new Error('socket'));
 prepareMistralSpeech(c.signal,()=>{throw new Error('connect');},5000,s=>outcomes.push(s));
 c.abort();t.mock.timers.tick(5001);
 assert.deepEqual(outcomes,['failed','failed']);
 assert.throws(()=>readConfig({MISTRAL_TTS_PRECONNECT_MS:'5001'}));
});

const tatianaReply:SpeechOptions={
  key:'test', model:'voxtral-mini-tts-3-0', voice:'voice_3132', url:'https://test', conversationReply:true,
  signal:new AbortController().signal, onAudio(){}, onSegmentEnd(){},
};

for(const [tone,afterLaugh,tags] of [
  ['warm',false,'[emotion=warm]'], ['curious',false,'[emotion=curious]'],
  ['neutral',false,''], ['empathetic',false,'[emotion=warm]'],
  ['amused',false,'[emotion=amused]'], ['amused',true,'[emotion=warm]'],
  ['playful',true,'[emotion=warm]'], ['playful',false,'[emotion=playful]'],
  ['happy',false,'[emotion=happy]'], ['surprised',false,'[emotion=surprised]'],
] as const)test(`Tatiana reply ${tone}, dispatched laugh=${afterLaugh}`,()=>{
  const controls=mistralSpeechControls({...tatianaReply,tone,pace:'fast',afterLaugh});
  assert.equal(controls.expressiveness,3);
  assert.equal(controls.render('Правда?'),tags+'Правда?');
  assert.equal(controls.pace.requested,'fast');
  assert.equal(controls.pace.applied,'normal');
  assert.equal(controls.pace.reason,'delivery');
});

test('Tatiana keeps explicit offline pace and strength independent of automatic delivery',()=>{
  const manual=mistralSpeechControls({...tatianaReply,conversationReply:false,pace:'fast',nativeRecipe:{id:'mistral.happy',version:3}});
  assert.equal(manual.expressiveness,4);
  assert.equal(manual.render('Ура!'),'[emotion=happy][pace=fast]Ура!');
});

test('After laughter Tatiana keeps an allowed slow pace, respects roles and leaves offline recipes intact',()=>{
  const options={...tatianaReply,tone:'amused',pace:'slow',afterLaugh:true} as const;
  const behavior=createVoiceBehavior({instructions:'Companion.',voice:{provider:'mistral',model:options.model,voice:options.voice,language:'ru'},
     behavior:{version:1,allowedTones:['neutral','amused'],allowedPaces:['normal','slow']}});
  assert.equal(mistralSpeechControls({...options,behavior}).render('Да.'),'[pace=slow]Да.');
  const offline=mistralSpeechControls({...options,conversationReply:false,nativeRecipe:{id:'mistral.chuckle',version:2},pace:'normal'});
  assert.equal(offline.render(''), '[chuckle]');
  assert.equal(offline.expressiveness,4);
  const unknown=mistralSpeechControls({...options,voice:'other'});
  assert.equal(unknown.expressiveness,undefined);
  assert.equal(unknown.render('Да.'),'Да.');
});

test('Tatiana reports the actual warm delivery after a laugh on the HTTP route',async t=>{
  const events:any[]=[];
  const request=t.mock.method(globalThis,'fetch',async()=>new Response(audioEvents()+'data: {"type":"speech.audio.done"}\n\n',
    {headers:{'content-type':'text/event-stream'}}));
  const speech=await ttsProvider(readConfig({TTS_PROVIDER:'mistral'})).openSpeech({
    ...tatianaReply,afterLaugh:true,tone:'amused',pace:'fast',
    trace:(event,detail)=>events.push({event,detail}),onDelivery:(_id,delivery)=>assert.equal(delivery.applied,'mistral.warm'),
  });
  speech.append('В сугробе — это оригинально.');await speech.finish();
  assert.equal(request.mock.calls.length,1);
  const body=JSON.parse(String(request.mock.calls[0].arguments[1]?.body));
  assert.equal(body.expressiveness,3);
  assert.equal(body.input,'[emotion="warm"]В сугробе — это оригинально.');
  const detail=events.find(e=>e.event==='tts.delivery').detail;
  assert.equal(detail.requestedTone,'amused');assert.equal(detail.recipe,'mistral.warm');
  assert.equal(detail.fallbackReason,'after_laugh');
});
