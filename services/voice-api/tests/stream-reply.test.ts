import test from 'node:test';
import assert from 'node:assert/strict';
import {setImmediate} from 'node:timers/promises';
import {CallSession, type CallDependencies} from '../src/call.ts';
import {readConfig} from '../src/config.ts';
import {SpeechGroups} from '../src/turn.ts';
import {readCloudChatStream} from '../src/providers/cloud-chat-stream.ts';
import {CloudChatClient} from '../src/providers/cloud-chat.ts';
import {groundedInfill} from '../src/providers/convfill.ts';
import {phraseText} from '../src/waiting-phrases.ts';
import {speechQueue} from '../src/providers/speech-queue.ts';
import {afterReactionOpening} from '../src/reaction-opening.ts';
import type {ServerEvent} from '@voice/voice-protocol';

const encoder = new TextEncoder();
const event = (choice: object) => 'data: '+JSON.stringify({choices:[choice]})+'\r\n\r\n';
const headers = {'Content-Type':'text/event-stream'};
const ending = event({finish_reason:'stop'}) + 'data: [DONE]\r\n\r\n';
const delta = (text: string) => event({delta:{content:text}});

test('Chutes emits public content before completion, even with split UTF-8/CRLF and keepalives', async t => {
  let sink!: ReadableStreamDefaultController<Uint8Array>;
  const stream = new ReadableStream<Uint8Array>({start(controller){sink=controller;}});
  t.mock.method(globalThis,'fetch',async (_url:string, req:RequestInit) => {
    assert.equal(JSON.parse(req.body as string).stream,true);
    return new Response(stream,{headers});
  });
  const chunks: string[]=[];
  const request = new CloudChatClient('Chutes','test','glm').chat([],[],new AbortController().signal,text=>chunks.push(text),{stream:true});
  const data = ': keepalive\r\n\r\n'+event({delta:{reasoning_content:'hidden'}})+delta('Первое.');
  for(const byte of encoder.encode(data)) sink.enqueue(Uint8Array.of(byte));
  await setImmediate();
  assert.deepEqual(chunks,['Первое.']);
  sink.enqueue(encoder.encode(delta(' Второе.')+ending)); sink.close();
  assert.equal((await request).content,'Первое. Второе.');
});
test('a cut stream, upstream error, or truncated answer never completes successfully',async () => {
  for(const last of ['',event({finish_reason:'length'}),'data: {"error":{"message":"failed"}}\n\n','data: [DONE]\n\n']){
    await assert.rejects(readCloudChatStream(new Response(delta('Да.')+last,{headers}),new AbortController().signal,()=>{}));
  }
});
test('aborting an idle SSE reader releases the connection',async()=>{
  let cancelled=false;
  const source=new ReadableStream({cancel(){cancelled=true;}});
  const cancel=new AbortController();
  const result=readCloudChatStream(new Response(source,{headers}),cancel.signal,()=>{});
  cancel.abort();await assert.rejects(result);assert.ok(cancelled);
});
test('groups keep decimals, common abbreviations and closing quotes, and bound a punctuation-free answer',()=>{
  const text='В г. Москве было 2.5 градуса. «Уже весна!» Увидимся.';
  const chunks=new SpeechGroups();
  assert.deepEqual([...Array.from(text).flatMap(c=>chunks.push(c)),...chunks.finish()],
    ['В г. Москве было 2.5 градуса.','«Уже весна!» Увидимся.']);
  const plain=new SpeechGroups();
  const groups=[...plain.push('погода '.repeat(700)),...plain.finish()];
  assert.ok(groups.length>1);assert.equal(groups.join(' '),'погода '.repeat(700).slice(0,4000).trim());
});
test('pilot permits only intact Russian content with a neutral lead and rejects a repeated lead',()=>{
  assert.ok(groundedInfill('Смотри, снег белый.','Снег белый.',false));
  assert.ok(!groundedInfill('Смотри, снег белый.','Снег белый.',true));
  for(const text of ['Снег красный.','Не думаю, что снег белый.','Snow is white.','Снег белый. Завтра мороз.'])
    assert.ok(!groundedInfill(text,'Снег белый.',false));
});

function manual<T>(){
  let resolve!: (value:T)=>void;
  const promise=new Promise<T>(done=>{resolve=done;});
  return {promise,resolve};
}
async function voice(talker?: CallDependencies['talker'], deps: Partial<CallDependencies> = {}){
  const events:ServerEvent[]=[];
  const chats:{delta:(s:string)=>void; done:ReturnType<typeof manual<{role:string;content:string}>>; signal:AbortSignal; history:string[]}[]=[];
  const call=new CallSession(readConfig({LLM_PROVIDER:'chutes',VOICE_ENGINE:'legacy',DEEPGRAM_API_KEY:'test',
    TTS_PROVIDER:'yandex',YANDEX_API_KEY:'test',CONVFILL_MODE:talker?'pilot':'off',
    ...(deps.decision && {JEV_MODE:'active',OPENROUTER_API_KEY:'test'})}),e=>events.push(e),()=>{},{
    stt:async()=>({sendAudio(){},close(){}}),
    phrases:{get:kind=>({text:phraseText[kind],chunks:[{text:phraseText[kind],segmentId:0,sampleRate:24000,pcm:'AQA='}]})},
    llm:{chat:async(messages,_tools,signal,onText,options)=>{
      assert.equal(options?.stream,true);
      const done=manual<{role:string;content:string}>();
      chats.push({delta:onText!,done,signal,history:messages.map(m=>m.content)});return done.promise;
    }},
    speech:async options=>speechQueue(options,async(text,id,_signal,onAudio)=>{
      await onAudio({text,pcm:'AQA=',sampleRate:24000,segmentId:id});
      options.onSegmentEnd(id,text);
    }),
    ...(talker?{talker}:{}),
    ...deps,
  });
  await call.start({mode:'voice',sampleRate:24000,greeting:phraseText.greeting,playbackFlowControl:true});
  call.playbackDone(call.diagnosticContext.turnId); events.length=0;
  return {call,events,chats};
}

test('a typed follow-up after stop clears waiting while the new voice reply plays normally', async t => {
  const {call,events,chats}=await voice();
  t.after(()=>call.end('test'));
  await call.text('Стоп');
  assert.ok(events.some(e=>e.type==='conversation'&&e.status==='waiting'));
  const from=events.length;
  const next=call.text('Сколько будет два плюс два?');
  await setImmediate();
  chats[0].delta('Четыре. ');
  chats[0].done.resolve({role:'assistant',content:'Четыре.'});await next;
  assert.ok(events.slice(from).some(e=>e.type==='conversation'&&e.status==='normal'));
  assert.ok(events.slice(from).some(e=>e.type==='audio'&&e.text==='Четыре.'));
});

test('only a standalone recorded opening matches, leaving quotations and substantive continuations intact', () => {
  const clip = 'Ну, слушай.';
  assert.equal(afterReactionOpening('М-м. НУ СЛУШАЙ! Я, Вася, в цирке работаю.', clip), 'Я, Вася, в цирке работаю.');
  assert.equal(afterReactionOpening('Ну слушай, «История» начинается здесь.', clip), '«История» начинается здесь.');
  for (const text of ['«Ну, слушай!» — сказал он.', 'Ну слушай внимательно.', 'А затем я сказал: ну слушай!', 'Ну слушайте!'])
    assert.equal(afterReactionOpening(text, clip), undefined);
});

test('optional introductory ну does not hide a repeated opening or remove its substantive suffix', () => {
  for (const [clip, text, rest] of [
    ['Ну, слушай.', 'Слушай, давай расскажу.', 'давай расскажу.'],
    ['Слушай.', 'Ну, слушай, давай расскажу.', 'давай расскажу.'],
    ['Ну, слушай.', 'М-м. СЛУШАЙ! Давай расскажу.', 'Давай расскажу.'],
    ['Ну, слушай.', 'Слушай.', ''],
    ['Давай сравним.', 'Ну, давай сравним: первый вариант дешевле.', 'первый вариант дешевле.'],
  ]) assert.equal(afterReactionOpening(text, clip), rest);
  for (const text of [
    'Слушай внимательно.', 'Слушай музыку перед сном.', 'Не слушай, это ошибка.',
    'Слушайте, давай расскажу.', '«Слушай, давай расскажу», — сказала она.',
    'М-м. «Слушай!» — сказал он.', 'А затем я сказала: слушай, давай расскажу.',
  ]) assert.equal(afterReactionOpening(text, 'Ну, слушай.'), undefined);
  assert.equal(afterReactionOpening('Давай, первый вариант дешевле.', 'Ну, давай сравним.'), undefined);
});

const storyText = 'Ну, слушай.';
const storyDeps: Partial<CallDependencies> = {
  reactionPack:[{id:'story',text:storyText,when:'История',audio:{text:storyText,pcm:'AQA=',sampleRate:24000,segmentId:-1}}],
  decision:async()=>({type:'choice',choice:'story',confidence:1,suitability:1,cost:undefined}),
};
for (const [lead, rest] of [
  ['М-м. Ну слушай!', 'Я, Вася, в цирке работаю.'],
  ['Хм. Ну слушай!', 'Я, Вася, в цирке работаю.'],
  ['Слушай,', 'давай расскажу.'],
  ['М-м. Слушай,', 'давай расскажу.'],
  ['Слушай.', ''],
  ['Ну слушай!', ''],
]) {
  test('queued Jev clip replaces only the matching streamed opening: '+lead+' '+rest, async t => {
    t.mock.timers.enable({apis:['setTimeout']});
    const text=storyText;
    const {call,events,chats}=await voice(undefined, storyDeps);
    t.after(()=>call.end('test'));
    const turn=call.text('Расскажи о себе.');
    await setImmediate();t.mock.timers.tick(720);await setImmediate();
    const id=call.diagnosticContext.turnId;
    call.played(id,-1);
    const answer=[lead,rest].filter(Boolean).join(' ');
    for (const part of answer.split(/(?<=\s)/)) chats[0].delta(part);
    chats[0].done.resolve({role:'assistant',content:answer});await turn;
    assert.deepEqual(events.flatMap(e=>e.type==='audio'?[e.text]:[]), [text,...(rest?[rest]:[])]);
    assert.deepEqual(events.flatMap(e=>e.type==='transcript'&&e.role==='assistant'?[e.text]:[]), [rest || text]);
    assert.equal(events.filter(e=>e.type==='audio_end').length,1);
    if(rest)call.played(id,0);
    call.playbackDone(id);
    const next=call.text('Продолжай');
    assert.equal(chats[1].history.at(-2),[text,rest].filter(Boolean).join(' '));
    chats[1].delta('Ну слушай! Новая тема.');chats[1].done.resolve({role:'assistant',content:'Ну слушай! Новая тема.'});await next;
    assert.ok(events.some(e=>e.type==='transcript'&&e.text==='Ну слушай! Новая тема.'));
  });
}
test('interruption drops a held hesitation and keeps only the confirmed opening in history', async t => {
  t.mock.timers.enable({apis:['setTimeout']});
  const {call,events,chats}=await voice(undefined,storyDeps);t.after(()=>call.end('test'));
  const old=call.text('Расскажи о себе.');
  await setImmediate();t.mock.timers.tick(720);await setImmediate();
  call.played(call.diagnosticContext.turnId,-1);
  chats[0].delta('Хм. Ну');await setImmediate();
  await call.text('Стоп');
  chats[0].done.resolve({role:'assistant',content:'Хм. Ну слушай!'});await old;
  assert.deepEqual(events.flatMap(e=>e.type==='audio'?[e.text]:[]),[storyText]);
  const next=call.text('Другой вопрос.');
  assert.ok(chats[1].history.some(s=>s.startsWith(storyText)));
  assert.ok(!chats[1].history.some(s=>s.includes('Хм.')));
  chats[1].delta('Новый ответ.');chats[1].done.resolve({role:'assistant',content:'Новый ответ.'});await next;
});
test('first meaningful audio precedes GLM completion, and only acknowledged segments survive interruption',async t=>{
  const {call,events,chats}=await voice();t.after(()=>call.end('test'));
  const a=call.text('Как устроен снег?');
  const id=call.diagnosticContext.turnId;
  chats[0].delta('Это кристаллы. Продолжение');await setImmediate();
  assert.ok(events.some(e=>e.type==='audio'&&e.segmentId===0));
  assert.ok(!events.some(e=>e.type==='audio_end'));
  call.played(id,0);
  chats[0].delta(' '.repeat(1)+'Вторая фраза '.repeat(20)+'. Хвост');await setImmediate();
  assert.ok(events.some(e=>e.type==='audio'&&e.segmentId===1));
  const b=call.text('Зачем?');const next=chats[1];
  assert.ok(chats[0].signal.aborted);assert.ok(next.history.some(h=>h.includes('Это кристаллы.')&&h.includes('прерван')));
  assert.ok(!next.history.some(h=>h.includes('Вторая фраза')));
  chats[0].done.resolve({role:'assistant',content:'Старый хвост'});await a;
  next.delta('Новая тема.'); next.done.resolve({role:'assistant',content:'Новая тема.'});await b;
  assert.equal(events.filter(e=>e.type==='audio_end').length,1);
});
test('a grounded Talker sees only acknowledged reaction text; an invalid candidate falls back to GLM',async t=>{
  let heard='';
  const {call,events,chats}=await voice(async context=>{heard=context.heard;return 'Лишний факт.';});
  t.after(()=>call.end('test'));
  const job=call.text('Подробный вопрос');
  await call.text('Вы здесь?');await setImmediate();
  const id=call.diagnosticContext.turnId;
  assert.ok(events.some(e=>e.type==='segment_end'&&e.segmentId===-1));call.played(id,-1);
  chats[0].delta('Ответ.');chats[0].done.resolve({role:'assistant',content:'Ответ.'});await job;
  assert.ok(heard.length);assert.ok(events.some(e=>e.type==='audio'&&e.text==='Ответ.'));
});
test('interrupt during speculative work discards its late result and all stale audio',async t=>{
  const candidate=manual<string>();
  const {call,events,chats}=await voice(async()=>candidate.promise);t.after(()=>call.end('test'));
  const job=call.text('Вопрос');
  chats[0].delta('Холодно. Дальше');await setImmediate();
  await call.text('Стоп');candidate.resolve('Холодно.');chats[0].done.resolve({role:'assistant',content:'Холодно. Дальше'});await job;
  assert.ok(!events.some(e=>e.type==='audio'));
});

test('Talker failure and its real deadline both release the ordinary GLM sentence',async t=>{
  for (const fail of ['network','timeout']) {
    const {call,events,chats}=await voice(async(_context,_url,signal)=>{
      if(fail==='network')throw new Error('offline');
      await new Promise<void>((_,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));
      throw new Error('unreachable');
    });
    t.after(()=>call.end('test'));
    const request=call.text('Как сегодня?');chats[0].delta('Солнечно.');
    chats[0].done.resolve({role:'assistant',content:'Солнечно.'});await request;
    assert.ok(events.some(e=>e.type==='audio'&&e.text==='Солнечно.'));
    assert.ok(events.some(e=>e.type==='audio_end'));
    assert.ok(!events.some(e=>e.type==='error'));call.end('test');
  }
});

test('accepted infill uses the same synthesizer, transcript and next-turn history',async t=>{
  const {call,events,chats}=await voice(async()=> 'Смотри, снег белый.');t.after(()=>call.end('test'));
  const first=call.text('Какого цвета снег?');
  chats[0].delta('Снег белый.');chats[0].done.resolve({role:'assistant',content:'Снег белый.'});await first;
  const spoken=events.filter(e=>e.type==='audio');
  assert.equal(spoken.length,1);assert.equal(spoken[0].text,'Смотри, снег белый.');
  assert.ok(events.some(e=>e.type==='transcript'&&e.final&&e.text===spoken[0].text));
  const turn=call.diagnosticContext.turnId;call.played(turn,0);call.playbackDone(turn);
  const next=call.text('А трава?');assert.ok(chats[1].history.includes(spoken[0].text));
  chats[1].delta('Зелёная.');chats[1].done.resolve({role:'assistant',content:'Зелёная.'});await next;
});

test('a confirmed reaction is retained when the user replaces a question before GLM has any text',async t=>{
  const {call,events,chats}=await voice();t.after(()=>call.end('test'));
  const first=call.text('Первый вопрос');await call.text('Вы здесь?');await setImmediate();
  const reaction=events.find(e=>e.type==='segment_end'&&e.segmentId===-1);
  assert.ok(reaction?.type==='segment_end');call.played(reaction.turnId,-1);
  const next=call.text('Давай другой вопрос');
  assert.ok(chats[1].history.includes('Первый вопрос'));assert.ok(chats[1].history.includes(reaction.text));
  chats[0].done.resolve({role:'assistant',content:'Старое.'});await first;
  chats[1].delta('Новое.');chats[1].done.resolve({role:'assistant',content:'Новое.'});await next;
});
