import assert from 'node:assert/strict';
import { setImmediate } from 'node:timers/promises';
import test, { type TestContext } from 'node:test';
import type { ServerEvent } from '@voice/voice-protocol';
import { CallSession } from '../src/call.ts';
import { readConfig } from '../src/config.ts';
import { phraseText } from '../src/waiting-phrases.ts';

function wait(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(signal.reason); };
    const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve(); }, ms);
    signal.addEventListener('abort', abort, { once: true });
  });
}

function session(t: TestContext, llmMs: number, ttsMs = 0) {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const events: ServerEvent[] = [];
  const signals: AbortSignal[] = [];
  const call = new CallSession(readConfig({
    VOICE_ENGINE: 'legacy', DEEPGRAM_API_KEY: 'test-key', TTS_PROVIDER: 'yandex', YANDEX_API_KEY: 'test-key',
  }), event => events.push(event), () => {}, {
    llm: { async chat(_messages, _tools, signal) {
      signals.push(signal);
      await wait(llmMs, signal);
      return { role: 'assistant', content: 'Четыре.' };
    } },
    stt: async () => ({ sendAudio() {}, close() {} }),
    phrases: { get: () => ({ text: phraseText.generic, chunks: [{ pcm: 'AQA=', sampleRate: 24000, segmentId: 0, text: phraseText.generic }] }) },
    speech: async options => {
      let text = '';
      const done = wait(ttsMs, options.signal).then(() => {
        options.onAudio({ pcm: 'AQA=', sampleRate: 24000, segmentId: 0, text });
        options.onSegmentEnd(0, text);
      });
      void done.catch(() => {});
      return { append(value: string) { text += value; }, finish: () => done, done, close() {} };
    },
  });
  t.after(() => call.end('test'));
  return { call, events, signals };
}

test('a model reply after ten seconds still reaches the text conversation', async t => {
  const { call, events, signals } = session(t, 12000);
  await call.start({ mode: 'text', sampleRate: 24000 });
  const pending = call.text('Сколько будет два плюс два?');
  t.mock.timers.tick(10001);
  await setImmediate();
  assert.equal(signals[0].aborted, false);
  assert.ok(!events.some(event => event.type === 'error'));
  t.mock.timers.tick(1999);
  await pending;
  assert.ok(events.some(event => event.type === 'transcript' && event.role === 'assistant' && event.text === 'Четыре.'));
});

test('an unresponsive model is cancelled at the thirty-second limit', async t => {
  const { call, events, signals } = session(t, 60000);
  await call.start({ mode: 'text', sampleRate: 24000 });
  const pending = call.text('Привет.');
  t.mock.timers.tick(29999);
  assert.equal(signals[0].aborted, false);
  t.mock.timers.tick(1);
  await pending;
  assert.equal(signals[0].aborted, true);
  assert.equal(events.filter(event => event.type === 'error').length, 1);
  assert.ok(events.some(event => event.type === 'state' && event.state === 'listening'));
});

test('speech gets its own first-audio budget after a slow model reply', async t => {
  const { call, events } = session(t, 29000, 9000);
  await call.start({ mode: 'voice', sampleRate: 24000, greeting: phraseText.generic });
  const from = events.length;
  const pending = call.text('Сколько будет два плюс два?');
  t.mock.timers.tick(29000);
  await setImmediate();
  t.mock.timers.tick(9000);
  await pending;
  assert.ok(!events.some(event => event.type === 'error'));
  assert.ok(events.slice(from).some(event => event.type === 'audio' && event.segmentId === 0 && event.text === 'Четыре.'));
  assert.ok(events.slice(from).some(event => event.type === 'audio_end'));
});

test('unresponsive synthesis is cancelled ten seconds after the model finishes', async t => {
  const { call, events, signals } = session(t, 1000, 20000);
  await call.start({ mode: 'voice', sampleRate: 24000, greeting: phraseText.generic });
  const pending = call.text('Сколько будет два плюс два?');
  t.mock.timers.tick(1000);
  await setImmediate();
  t.mock.timers.tick(9999);
  assert.equal(signals[0].aborted, false);
  t.mock.timers.tick(1);
  await pending;
  assert.equal(signals[0].aborted, true);
  assert.equal(events.filter(event => event.type === 'error').length, 1);
  assert.ok(!events.some(event => event.type === 'audio' && event.text === 'Четыре.'));
});
