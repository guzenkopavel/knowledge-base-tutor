import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import test from 'node:test';
import { WebSocket, WebSocketServer } from 'ws';
import { clientEventSchema, serverEventSchema, type ServerEvent } from '@voice/voice-protocol';
import { readConfig } from '../src/config.ts';
import { createVoiceServer } from '../src/index.ts';
import { openSpeech } from '../src/providers/yandex.ts';

const pcm = Buffer.from([1, 0, 0, 0, 255, 255]);
const prompt = 'Сколько будет два плюс два?';

test('voice API carries microphone PCM through the worker and returns audible segments', { timeout: 10000 }, async t => {
  const worker = new WebSocketServer({ host: '127.0.0.1', port: 0, handleProtocols: () => false });
  t.after(() => new Promise<void>(resolve => {
    for (const ws of worker.clients) ws.terminate();
    worker.close(() => resolve());
  }));
  await once(worker, 'listening');
  let heard: Buffer | undefined;
  worker.on('connection', (ws, request) => {
    assert.equal(request.headers.authorization, 'Bearer integration-test-token');
    let callId: string;
    let seq = 0;
    const emit = (event: object, audioMs = 0) => ws.send(JSON.stringify({ v: 1, callId, seq: ++seq, audioMs, ...event }));
    ws.on('message', (raw, binary) => {
      if (!binary) {
        const command = JSON.parse(raw.toString());
        if (command.type === 'start') {
          assert.equal(command.sampleRate, 24000);
          assert.deepEqual(command.keyterms, ['WebSocket', 'API key']);
          callId = command.callId;
          emit({ type: 'ready', model: 'smart-turn-v3.2-cpu' });
        }
        return;
      }
      heard = Buffer.from(raw as Buffer);
      emit({ type: 'vad', utteranceId: 1, phase: 'start' });
      emit({ type: 'transcript', utteranceId: 1, text: prompt, stable: true, confidence: 0.9, startMs: 0, endMs: 450 }, 450);
      emit({ type: 'vad', utteranceId: 1, phase: 'stop' }, 450);
      emit({ type: 'endpoint', utteranceId: 1, text: prompt, reason: 'smart_turn' }, 450);
    });
  });
  const models = createServer(async (req, res) => {
    if (req.url === '/api/version') { res.end('{}'); return; }
    assert.equal(req.url, '/api/chat');
    const body = [];
    for await (const chunk of req) body.push(chunk);
    const { messages } = JSON.parse(Buffer.concat(body).toString());
    assert.equal(messages[0].content, 'Отвечай кратко.');
    assert.equal(messages.at(-1).content, prompt);
    res.end(JSON.stringify({ message: { role: 'assistant', content: 'Четыре.' }, done: true }) + '\n');
  });
  models.listen(0, '127.0.0.1');
  await once(models, 'listening');
  t.after(() => new Promise<void>(resolve => models.close(() => resolve())));

  const workerAddress = worker.address();
  const modelAddress = models.address();
  assert.ok(workerAddress && typeof workerAddress === 'object');
  assert.ok(modelAddress && typeof modelAddress === 'object');
  const config = readConfig({
    VOICE_INPUT_TOKEN: 'integration-test-token',
    PIPECAT_URL: 'ws://127.0.0.1:' + workerAddress.port,
    OLLAMA_URL: 'http://127.0.0.1:' + modelAddress.port,
    DEEPGRAM_API_KEY: 'test-stt',
    STT_KEYTERMS: 'WebSocket, API key',
    TTS_PROVIDER: 'yandex',
    YANDEX_API_KEY: 'test-tts',
    WAITING_PHRASES_MODE: 'off',
  });
  const app = createVoiceServer(config, {
    engine: 'pipecat', ready: true, model: 'smart-turn-v3.2-cpu', error: null,
  }, {
    callDependencies: {
      speech: options => openSpeech(options, async () =>
        new Response(JSON.stringify({ result: { audioChunk: { data: pcm.toString('base64') } } }) + '\n')),
    },
  });
  app.server.listen(0, '127.0.0.1');
  await once(app.server, 'listening');
  t.after(() => app.close());
  const bind = app.server.address();
  assert.ok(bind && typeof bind === 'object');
  const address = '127.0.0.1:' + bind.port;
  const api = 'http://' + address;
  assert.equal((await (await fetch(api + '/api/health')).json()).ready, true);
  assert.equal((await fetch(api + '/api/crm/settings')).status, 404);

  const ws = new WebSocket('ws://' + address + '/ws', { origin: 'http://127.0.0.1:' + config.PORT });
  t.after(() => ws.terminate());
  const events: ServerEvent[] = [];
  ws.on('message', raw => events.push(serverEventSchema.parse(JSON.parse(raw.toString()))));
  const next = async <Type extends ServerEvent['type']>(type: Type, from = 0) => {
    const deadline = Date.now() + 3000;
    do {
      const event = events.slice(from).find((event): event is Extract<ServerEvent, { type: Type }> => event.type === type);
      if (event) return event;
      await new Promise(resolve => setTimeout(resolve, 10));
    } while (Date.now() < deadline);
    assert.fail('Missing event ' + type + '. Received ' + JSON.stringify(events.slice(from)));
  };
  const send = (payload: unknown) => ws.send(JSON.stringify(clientEventSchema.parse(payload)));
  await once(ws, 'open');
  send({ type: 'start', mode: 'voice', sampleRate: 24000, instructions: 'Отвечай кратко.', greeting: 'Привет!' });
  const { callId } = await next('call_info');
  const greeting = await next('audio_end');
  const audioStart = events.length;
  send({ type: 'playback_done', turnId: greeting.turnId });
  ws.send(pcm);

  const reply = await next('audio', audioStart);
  const replyEnd = await next('audio_end', audioStart);
  assert.ok(reply.turnId > greeting.turnId);
  assert.equal(reply.text, 'Четыре.');
  assert.equal(reply.sampleRate, 24000);
  assert.deepEqual(Buffer.from(reply.pcm, 'base64'), pcm);
  assert.deepEqual(heard, pcm);
  assert.ok(events.some(e => e.type === 'transcript' && e.role === 'user' && e.final && e.text === prompt));
  send({ type: 'playback_done', turnId: replyEnd.turnId });
  send({ type: 'end' });
  assert.equal((await next('ended')).reason, 'user');
  const journal = await (await fetch(api + '/api/diagnostics/' + callId)).json();
  assert.equal(journal.input.bytes, pcm.length);
  assert.ok(journal.events.some((event: {event: string}) => event.event === 'voice.endpoint'));
  assert.ok(!JSON.stringify(journal).includes(pcm.toString('base64')));
  assert.equal((await (await fetch(api + '/api/health')).json()).calls.active, 0);
});
