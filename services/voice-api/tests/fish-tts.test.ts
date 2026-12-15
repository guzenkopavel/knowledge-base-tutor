import assert from 'node:assert/strict';
import { setImmediate } from 'node:timers/promises';
import test from 'node:test';
import { readConfig } from '../src/config.ts';
import { openSpeech } from '../src/providers/fish.ts';
import type { SpeechChunk, SpeechOptions } from '../src/providers/qwen.ts';
import { ttsProvider } from '../src/providers/tts.ts';

const voiceId = '0123456789abcdef0123456789abcdef';

function options(chunks: SpeechChunk[], ended: number[], signal = AbortSignal.timeout(3000)): SpeechOptions {
  return {
    key: 'test-fish-key', model: 's2.1-pro', voice: voiceId,
    url: 'https://api.fish.audio/v1/tts', signal,
    onAudio: chunk => chunks.push(chunk),
    onSegmentEnd: id => ended.push(id),
  };
}

test('Fish streams complete PCM samples before EOF and serializes utterances with the selected model and voice', async () => {
  const chunks: SpeechChunk[] = [];
  const ended: number[] = [];
  const requests: Record<string, unknown>[] = [];
  const sources: ReadableStreamDefaultController<Uint8Array>[] = [];
  const speech = await openSpeech(options(chunks, ended), async (url, init) => {
    assert.equal(url, 'https://api.fish.audio/v1/tts');
    assert.equal(new Headers(init!.headers).get('authorization'), 'Bearer test-fish-key');
    assert.equal(new Headers(init!.headers).get('model'), 's2.1-pro');
    assert.equal(new Headers(init!.headers).get('content-type'), 'application/json');
    requests.push(JSON.parse(init!.body as string));
    return new Response(new ReadableStream<Uint8Array>({
      start(controller) {
        sources.push(controller);
        controller.enqueue(Uint8Array.of(1, 0, 2));
      },
    }), { headers: { 'Content-Type': 'audio/pcm;rate=24000;channels=1' } });
  });
  speech.append('Привет.');
  speech.append('Проверяем звук.');
  const done = speech.finish();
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
    text: 'Привет.', reference_id: voiceId, format: 'pcm', sample_rate: 24000,
    latency: 'balanced', normalize: false,
    prosody: { speed: 1, volume: 0, normalize_loudness: true },
  });
  assert.deepEqual(requests.map(request => request.text), ['Привет.', 'Проверяем звук.']);
  assert.deepEqual(ended, [0, 1]);
  assert.deepEqual(chunks.map(chunk => chunk.segmentId), [0, 0, 1, 1]);
  assert.ok(chunks.every(chunk => chunk.sampleRate === 24000));
  assert.deepEqual(Buffer.concat(chunks.slice(0, 2).map(chunk => Buffer.from(chunk.pcm, 'base64'))), Buffer.from([1, 0, 2, 0, 3, 0]));
});

test('Fish cancels a late HTTP response after the turn is closed', async () => {
  const chunks: SpeechChunk[] = [];
  const ended: number[] = [];
  let release!: (response: Response) => void;
  let requestSignal!: AbortSignal;
  let cancelled = false;
  const speech = await openSpeech(options(chunks, ended), async (_url, init) => {
    requestSignal = init!.signal!;
    return new Promise<Response>(resolve => { release = resolve; });
  });
  speech.append('Поздний ответ.');
  await setImmediate();
  speech.close();
  release(new Response(new ReadableStream({ cancel() { cancelled = true; } }), {
    headers: { 'Content-Type': 'audio/pcm' },
  }));
  await assert.rejects(speech.finish(), { name: 'AbortError' });
  assert.ok(requestSignal.aborted);
  assert.ok(cancelled);
  assert.deepEqual(chunks, []);
  assert.deepEqual(ended, []);
});

test('Fish drops audio and queued utterances after an interruption during streaming', async () => {
  const chunks: SpeechChunk[] = [];
  const ended: number[] = [];
  let source!: ReadableStreamDefaultController<Uint8Array>;
  let requests = 0;
  const speech = await openSpeech(options(chunks, ended), async () => {
    requests++;
    return new Response(new ReadableStream<Uint8Array>({
      start(controller) {
        source = controller;
        controller.enqueue(Uint8Array.of(1, 0));
      },
    }), { headers: { 'Content-Type': 'audio/pcm' } });
  });
  speech.append('Первая реплика.');
  speech.append('Вторая реплика.');
  await setImmediate();
  assert.equal(chunks.length, 1);
  speech.close();
  source.enqueue(Uint8Array.of(2, 0));
  source.close();
  await assert.rejects(speech.finish(), { name: 'AbortError' });
  assert.equal(chunks.length, 1);
  assert.equal(requests, 1);
  assert.deepEqual(ended, []);
});

test('Fish rejects API errors, incompatible audio, empty output and partial PCM samples', async () => {
  const pcmHeaders = { 'Content-Type': 'audio/pcm' };
  const cases: [() => Response, RegExp][] = [
    [() => new Response('private billing details', { status: 402 }), /Fish Audio: HTTP 402/],
    [() => new Response('{}', { headers: { 'Content-Type': 'application/json' } }), /ожидается моно PCM16/],
    [() => new Response(new Uint8Array(2), { headers: { 'Content-Type': 'audio/pcm;rate=44100' } }), /ожидается моно PCM16/],
    [() => new Response(new Uint8Array(2), { headers: { 'Content-Type': 'audio/pcm;channels=2' } }), /ожидается моно PCM16/],
    [() => new Response(new Uint8Array(0), { headers: pcmHeaders }), /пустой или неполный PCM/],
    [() => new Response(Uint8Array.of(1), { headers: pcmHeaders }), /пустой или неполный PCM/],
  ];
  for (const [response, error] of cases) {
    const ended: number[] = [];
    const speech = await openSpeech(options([], ended), async () => response());
    speech.append('Проверка.');
    await assert.rejects(speech.finish(), error);
    assert.deepEqual(ended, []);
  }
});

test('Fish routing requires its own key and exact voice ID and retains explicit model selection', async t => {
  const config = readConfig({ TTS_PROVIDER: 'fish', FISH_API_KEY: 'fish-key', FISH_VOICE_ID: voiceId });
  const provider = ttsProvider(config);
  assert.equal(provider.name, 'Fish Audio');
  assert.equal(provider.key, 'fish-key');
  assert.equal(provider.model, 's2.1-pro');
  assert.equal(provider.voice, voiceId);
  t.mock.method(globalThis,'fetch',async(url:any,init:any)=>{
    assert.equal(url,provider.url);assert.equal(new Headers(init.headers).get('authorization'),'Bearer fish-key');
    assert.equal(new Headers(init.headers).get('model'),'s2.1-pro');assert.equal(JSON.parse(init.body).reference_id,voiceId);
    return new Response(Uint8Array.of(1,0),{headers:{'content-type':'audio/pcm'}});
  });
  const chunks:SpeechChunk[]=[];const session=await provider.openSpeech({...provider,signal:AbortSignal.timeout(3000),onAudio:c=>chunks.push(c),onSegmentEnd(){}});
  session.append('Проверка.');await session.finish();session.close();assert.ok(chunks.length);
  assert.ok(provider.configured);
  assert.equal(ttsProvider(readConfig({ TTS_PROVIDER: 'fish', FISH_API_KEY: 'fish-key' })).configured, false);
  assert.equal(ttsProvider(readConfig({ TTS_PROVIDER: 'fish', FISH_VOICE_ID: voiceId })).configured, false);
  assert.equal(readConfig({ FISH_TTS_MODEL: 's2.1-pro-free' }).FISH_TTS_MODEL, 's2.1-pro-free');
  assert.throws(() => readConfig({ FISH_VOICE_ID: 'voice title' }));
});
