import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';
import { openSpeech } from '../src/providers/openrouter.ts';
import { openSpeech as openQwen } from '../src/providers/qwen.ts';
import { WebSocketServer } from 'ws';
import { once } from 'node:events';

test('Sulafat waits behind playback without spending its network timeout and cancels queued synthesis', async t => {
  t.mock.timers.enable({apis:['setTimeout']});
  const signals: AbortSignal[]=[];let received=0;
  const speech=await openSpeech({key:'test',model:'google/gemini-3.8-flash-lite-tts',voice:'Sulafat',url:'https://test.invalid',signal:new AbortController().signal,
    onAudio:()=>{received++;return new Promise<void>(()=>{});},onSegmentEnd:()=>assert.fail('cancelled segments must not end'),
  },async(_url,init)=>{
    const signal=init!.signal!;signals.push(signal);
    return new Response(new ReadableStream<Uint8Array>({start(controller){
      controller.enqueue(Uint8Array.of(1,0));signal.addEventListener('abort',()=>controller.error(signal.reason),{once:true});
    }}),{headers:{'Content-Type':'audio/pcm;rate=24000;channels=1'}});
  });
  t.after(()=>speech.close());
  for(const text of ['Первый ответ.','Второй ответ.','Третий ответ.'])speech.append(text);
  const failed=assert.rejects(speech.finish(),{name:'AbortError'});
  await setImmediate();assert.equal(signals.length,1);assert.equal(received,1);
  t.mock.timers.tick(31000);await setImmediate();
  assert.ok(signals.every(s=>!s.aborted),'waiting for the player must not consume the network timeout');
  speech.close();await failed;
  assert.ok(signals.every(s=>s.aborted));assert.equal(signals.length,1);assert.equal(received,1);
});

test('HTTP synthesis awaits its consumer without spending the network timeout on playback', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let release!: () => void; let received = false; let finished = false; let fetchSignal!: AbortSignal;
  const blocked = new Promise<void>(resolve => { release = resolve; });
  const speech = await openSpeech({
    key: 'test', model: 'fish-audio/s3-pro:free', voice: 'test', url: 'https://test.invalid', signal: new AbortController().signal,
    onAudio: async () => { received = true; await blocked; }, onSegmentEnd: () => {},
  }, async (_url, init) => {
    fetchSignal = init!.signal!;
    return new Response(Buffer.alloc(100), { headers: { 'content-type': 'audio/pcm;rate=44100;channels=1' } });
  });
  speech.append('Длинный ответ.');
  const pending = speech.finish().then(() => { finished = true; });
  void pending.catch(() => {});
  await setImmediate(); assert.equal(received, true); assert.equal(finished, false);
  t.mock.timers.tick(31000); await setImmediate();
  assert.equal(fetchSignal.aborted, false, 'waiting for the player must not abort the provider');
  release(); await pending; assert.equal(finished, true);
});

test('closing HTTP synthesis releases a callback blocked on playback', { timeout: 1000 }, async () => {
  let received!: () => void;
  const audio = new Promise<void>(resolve => { received = resolve; });
  const speech = await openSpeech({
    key: 'test', model: 'fish-audio/s3-pro:free', voice: 'test', url: 'https://test.invalid', signal: new AbortController().signal,
    onAudio: () => { received(); return new Promise<void>(() => {}); }, onSegmentEnd: () => assert.fail('cancelled audio must not end a segment'),
  }, async () => new Response(Buffer.alloc(100), { headers: { 'content-type': 'audio/pcm;rate=44100;channels=1' } }));
  speech.append('Ответ.'); const pending = speech.finish();
  const rejection = assert.rejects(pending, { name: 'AbortError' });
  await audio; speech.close(); await rejection;
});

test('HTTP synthesis still cancels a provider that stops sending audio', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const speech = await openSpeech({
    key: 'test', model: 'fish-audio/s3-pro:free', voice: 'test', url: 'https://test.invalid', signal: new AbortController().signal,
    onAudio: () => assert.fail('no audio was sent'), onSegmentEnd: () => assert.fail('provider stalled'),
  }, async (_url, init) => new Response(new ReadableStream({ start(controller) {
    init!.signal!.addEventListener('abort', () => controller.error(init!.signal!.reason), { once: true });
  } }), { headers: { 'content-type': 'audio/pcm;rate=44100;channels=1' } }));
  speech.append('Ответ.'); const pending = assert.rejects(speech.finish(), { name: 'TimeoutError' });
  await setImmediate(); t.mock.timers.tick(30000); await pending;
});

test('WebSocket synthesis preserves audio/end order while its consumer is blocked', { timeout: 5000 }, async t => {
  const server = new WebSocketServer({ host: '127.0.0.1', port: 0 });
  t.after(() => new Promise<void>(resolve => { for (const ws of server.clients) ws.terminate(); server.close(() => resolve()); }));
  await once(server, 'listening'); const address = server.address(); assert.ok(address && typeof address === 'object');
  server.on('connection', ws => ws.on('message', raw => {
    const event = JSON.parse(raw.toString());
    if (event.type === 'session.update') ws.send(JSON.stringify({ type: 'session.updated' }));
    if (event.type === 'input_text_buffer.commit') {
      ws.send(JSON.stringify({ type: 'response.audio.delta', delta: 'AQA=' }));
      ws.send(JSON.stringify({ type: 'response.done' }));
    }
    if (event.type === 'session.finish') ws.send(JSON.stringify({ type: 'session.finished' }));
  }));
  let release!: () => void; let received!: () => void; const order: string[] = [];
  const blocked = new Promise<void>(resolve => { release = resolve; });
  const audio = new Promise<void>(resolve => { received = resolve; });
  const speech = await openQwen({ key: 'test', model: 'test', voice: 'test', url: `ws://127.0.0.1:${address.port}`, signal: new AbortController().signal,
    onAudio: async () => { order.push('audio'); received(); await blocked; order.push('consumed'); }, onSegmentEnd: () => { order.push('segment_end'); },
  });
  t.after(() => speech.close());
  speech.append('Ответ.'); const pending = speech.finish().then(() => { order.push('finished'); });
  void pending.catch(() => {});
  await audio; await setImmediate();
  assert.deepEqual(order, ['audio']);
  release(); await pending;
  assert.deepEqual(order, ['audio', 'consumed', 'segment_end', 'finished']);
});
