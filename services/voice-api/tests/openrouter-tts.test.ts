import assert from 'node:assert/strict';
import { setImmediate } from 'node:timers/promises';
import test from 'node:test';
import { openSpeech } from '../src/providers/openrouter.ts';
import { ttsProvider } from '../src/providers/tts.ts';
import { readConfig } from '../src/config.ts';
import type { SpeechChunk, SpeechOptions } from '../src/providers/qwen.ts';

const voice = '0123456789abcdef0123456789abcdef';
function options(chunks: SpeechChunk[], ended: number[]): SpeechOptions {
  return {
    key: 'test-openrouter-key', model: 'fish-audio/s3-pro:free', voice,
    url: 'https://openrouter.ai/api/v1/audio/speech', signal: AbortSignal.timeout(3000),
    onAudio: chunk => chunks.push(chunk), onSegmentEnd: id => ended.push(id),
  };
}

test('Sulafat prefers Vertex with AI Studio fallback and keeps direction separate on each segment', async () => {
  const model = 'google/gemini-3.8-flash-lite-tts';
  const tts = ttsProvider(readConfig({ TTS_PROVIDER: 'openrouter', OPENROUTER_TTS_MODEL: model, OPENROUTER_TTS_VOICE: 'Sulafat' }));
  const instructions = 'Говори по-русски, как взрослая собеседница в обычном разговоре. Голос тёплый, спокойный, интонация сдержанная. Говори слитно, чуть быстрее среднего разговорного темпа. На запятых делай едва заметную паузу, между предложениями — короткую, на один вдох. Чётко произноси окончания слов.';
  const lines = ['Да, я здесь.', 'Расскажи подробнее.'];
  const chunks: SpeechChunk[] = [];
  let requests = 0;
  const speech = await openSpeech({ ...options(chunks, []), model, voice: tts.voice, instruction: tts.instruction }, async (_url, init) => {
    assert.deepEqual(JSON.parse(init!.body as string), { model, input: lines[requests++], voice: 'Sulafat', response_format: 'pcm', instructions,
      provider: { order: ['google-vertex/global','google-ai-studio'], allow_fallbacks: true } });
    return new Response(Uint8Array.of(1, 0), { headers: { 'Content-Type': 'audio/pcm;rate=24000;channels=1' } });
  });
  for (const line of lines) speech.append(line);
  await speech.finish();
  assert.equal(requests, lines.length);
  assert.deepEqual(chunks.map(chunk => chunk.text), lines);
});

test('Sulafat finishes each HTTP stream before requesting the next segment on a one-request budget', async t => {
  const chunks: SpeechChunk[] = [], ended: number[] = [];
  const sources: ReadableStreamDefaultController<Uint8Array>[] = [];
  let active=0, maximum=0;
  const speech = await openSpeech({ ...options(chunks, ended), model: 'google/gemini-3.8-flash-lite-tts', voice: 'Sulafat' }, async (_url, init) => {
    if(active)return new Response('in_flight_budget_exhausted',{status:402});
    maximum=Math.max(maximum,++active);
    return new Response(new ReadableStream<Uint8Array>({ start(controller) {
      const id=sources.length;sources.push(controller);controller.enqueue(Uint8Array.of(id+1,0));
      init!.signal!.addEventListener('abort',()=>{try{controller.error(init!.signal!.reason);}catch{}},{once:true});
    } }), { headers: { 'Content-Type': 'audio/pcm;rate=24000;channels=1' } });
  });
  t.after(()=>speech.close());
  for (const text of ['Первая фраза.', 'Вторая фраза.', 'Третья фраза.']) speech.append(text);
  const done=speech.finish();void done.catch(()=>{});
  await setImmediate();
  assert.equal(sources.length,1,'the second request must not collide with the active budget reservation');
  assert.deepEqual(chunks.map(c=>c.segmentId),[0]);
  active--;sources[0].close();await setImmediate();
  assert.equal(sources.length,2);
  assert.deepEqual(ended,[0]);
  active--;sources[1].close();await setImmediate();
  assert.equal(sources.length,3);
  active--;sources[2].close();await done;
  assert.equal(maximum,1);
  assert.deepEqual(chunks.map(c=>c.segmentId),[0,1,2]);
  assert.deepEqual(ended,[0,1,2]);
  assert.deepEqual(chunks.map(c=>Buffer.from(c.pcm,'base64').readInt16LE()),[1,2,3]);
});

test('a failed subsequent request does not start further synthesis or reorder the preceding audio', async t => {
  const chunks: SpeechChunk[] = [], ended: number[] = [];
  let first!: ReadableStreamDefaultController<Uint8Array>, requests=0;
  const speech=await openSpeech({ ...options(chunks, ended), model:'google/gemini-3.8-flash-lite-tts',voice:'Sulafat' },async (_url,init)=>{
    if(requests++>0)return new Response('unavailable',{status:503});
    return new Response(new ReadableStream<Uint8Array>({start(controller){first=controller;controller.enqueue(Uint8Array.of(1,0));
      init!.signal!.addEventListener('abort',()=>{try{controller.error(init!.signal!.reason);}catch{}},{once:true});
    }}),{headers:{'Content-Type':'audio/pcm;rate=24000;channels=1'}});
  });
  t.after(()=>speech.close());
  for(const text of ['Первый ответ.','Второй ответ.','Третий ответ.'])speech.append(text);
  const failed=assert.rejects(speech.finish(),/HTTP 503/);
  await setImmediate();assert.equal(requests,1);
  first.close();await failed;await setImmediate();
  assert.equal(requests,2);
  assert.deepEqual(chunks.map(c=>c.segmentId),[0]);assert.deepEqual(ended,[0]);
});

test('TTS timing separates HTTP and first PCM from time blocked on playback', async t => {
  let now=0;t.mock.method(performance,'now',()=>now);
  const traces: {event:string;detail:Record<string,string|number|boolean>|undefined}[]=[];
  let headers!: (r:Response)=>void, source!: ReadableStreamDefaultController<Uint8Array>, release!:()=>void;
  const blocked=new Promise<void>(resolve=>{release=resolve;});
  const speech=await openSpeech({...options([],[]),model:'google/gemini-3.8-flash-lite-tts',voice:'Sulafat',
    trace:(event,detail)=>traces.push({event,detail}),onAudio:()=>blocked,
  },async()=>new Promise(resolve=>{headers=resolve;}));
  t.after(()=>speech.close());speech.append('Проверка.');const done=speech.finish();void done.catch(()=>{});
  await setImmediate();now=100;
  headers(new Response(new ReadableStream<Uint8Array>({start(controller){source=controller;}}),{headers:{'Content-Type':'audio/pcm;rate=24000;channels=1'}}));
  await setImmediate();now=200;source.enqueue(Uint8Array.of(1,0));await setImmediate();
  assert.deepEqual(traces.filter(t=>t.event!=='tts.budget'),[
    {event:'tts.request',detail:{segmentId:0}},
    {event:'tts.headers',detail:{segmentId:0,status:200,latencyMs:100}},
    {event:'tts.first_pcm',detail:{segmentId:0,latencyMs:200,sampleRate:24000}},
  ]);
  assert.equal(traces.filter(t=>t.event==='tts.budget'&&t.detail?.phase==='dispatch').length,1);
  now=10000;release();source.close();await done;
  assert.deepEqual(traces.find(t=>t.event==='tts.segment_done'),
    {event:'tts.segment_done',detail:{segmentId:0,latencyMs:10000,bytes:2}});
  assert.deepEqual(traces.at(-1),{event:'tts.budget',detail:{segmentId:0,phase:'release',mode:'useful'}});
});

test('OpenRouter streams Fish PCM at its reported 44100 Hz without changing the free model', async () => {
  const chunks: SpeechChunk[] = [];
  const ended: number[] = [];
  const requests: Record<string, any>[] = [];
  const sources: ReadableStreamDefaultController<Uint8Array>[] = [];
  const speech = await openSpeech(options(chunks, ended), async (url, init) => {
    assert.equal(url, 'https://openrouter.ai/api/v1/audio/speech');
    assert.equal(new Headers(init!.headers).get('authorization'), 'Bearer test-openrouter-key');
    requests.push(JSON.parse(init!.body as string));
    return new Response(new ReadableStream<Uint8Array>({
      start(controller) { sources.push(controller); controller.enqueue(Uint8Array.of(1, 0, 2)); },
    }), { headers: { 'Content-Type': 'audio/pcm;rate=44100;channels=1' } });
  });
  speech.append('Привет.');
  speech.append('Проверяем звук.');
  const done = speech.finish();
  void done.catch(() => {});
  await setImmediate();
  assert.equal(chunks.length, 1);
  assert.equal(requests.length, 1);
  assert.deepEqual(ended, []);
  sources[0].enqueue(Uint8Array.of(0, 3, 0));
  sources[0].close();
  await setImmediate();
  assert.equal(requests.length, 2);
  sources[1].enqueue(Uint8Array.of(0, 3, 0));
  sources[1].close();
  await done;
  assert.deepEqual(requests[0], {
    model: 'fish-audio/s3-pro:free', input: 'Привет.', voice, response_format: 'pcm',
    provider: { only: ['fish-audio'], allow_fallbacks: false },
  });
  assert.deepEqual(ended, [0, 1]);
  assert.deepEqual(chunks.map(chunk => chunk.segmentId), [0, 0, 1, 1]);
  assert.ok(chunks.every(chunk => chunk.sampleRate === 44100));
  assert.deepEqual(Buffer.concat(chunks.slice(0, 2).map(chunk => Buffer.from(chunk.pcm, 'base64'))), Buffer.from([1, 0, 2, 0, 3, 0]));
});

test('Qwen Serena uses Together and requires a declared 24 kHz PCM stream', async () => {
  for (const [contentType, valid] of [
    ['audio/pcm;rate=24000;channels=1', true],
    ['audio/pcm', false],
    ['audio/pcm;rate=44100;channels=1', false],
  ] as const) {
    const chunks: SpeechChunk[] = [];
    const model = 'qwen/qwen3-tts-1.7b';
    const speech = await openSpeech({ ...options(chunks, []), model, voice: 'serena', instruction: 'unused' }, async (_url, init) => {
      assert.deepEqual(JSON.parse(init!.body as string), {
        model, input: 'Привет.', voice: 'serena', response_format: 'pcm',
        provider: { only: ['together'], allow_fallbacks: false },
      });
      return new Response(Uint8Array.of(1, 0), { headers: { 'Content-Type': contentType } });
    });
    speech.append('Привет.');
    if (valid) {
      await speech.finish();
      assert.equal(chunks[0].sampleRate, 24000);
    } else {
      await assert.rejects(speech.finish(), /incompatible PCM/);
      assert.deepEqual(chunks, []);
    }
  }
});

test('OpenRouter releases a late HTTP body after the turn is cancelled', async () => {
  const chunks: SpeechChunk[] = [];
  const ended: number[] = [];
  let release!: (response: Response) => void;
  let cancelled = false;
  const speech = await openSpeech(options(chunks, ended), async () => new Promise(resolve => { release = resolve; }));
  speech.append('Поздний ответ.');
  await setImmediate();
  speech.close();
  release(new Response(new ReadableStream({ cancel() { cancelled = true; } }), {
    headers: { 'Content-Type': 'audio/pcm;rate=44100;channels=1' },
  }));
  await assert.rejects(speech.finish(), { name: 'AbortError' });
  assert.ok(cancelled);
  assert.deepEqual(chunks, []);
  assert.deepEqual(ended, []);
});

test('OpenRouter rejects Fish PCM with missing rate, incompatible format or invalid samples', async () => {
  const cases: [() => Response, RegExp][] = [
    [() => new Response(Uint8Array.of(1, 0), { headers: { 'Content-Type': 'audio/pcm' } }), /incompatible PCM/],
    [() => new Response(Uint8Array.of(1, 0), { headers: { 'Content-Type': 'audio/pcm;rate=48000;channels=1' } }), /incompatible PCM/],
    [() => new Response(Uint8Array.of(1, 0), { headers: { 'Content-Type': 'audio/pcm;rate=44100;channels=2' } }), /incompatible PCM/],
    [() => new Response(Uint8Array.of(1), { headers: { 'Content-Type': 'audio/pcm;rate=44100;channels=1' } }), /incomplete PCM/],
    [() => new Response(new Uint8Array(0), { headers: { 'Content-Type': 'audio/pcm;rate=44100;channels=1' } }), /empty or incomplete PCM/],
    [() => new Response('private quota details', { status: 429 }), /OpenRouter TTS: HTTP 429/],
  ];
  for (const [response, expected] of cases) {
    const ended: number[] = [];
    let requests = 0;
    const speech = await openSpeech(options([], ended), async () => { requests++; return response(); });
    speech.append('Проверка.');
    await assert.rejects(speech.finish(), expected);
    assert.deepEqual(ended, []);
    assert.equal(requests, 1);
  }
});
