import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';
import { PlaybackWindow } from '../src/playback-window.ts';
import type { SpeechChunk } from '../src/providers/qwen.ts';

test('a queued optional clip rechecks main-ready immediately before first PCM dispatch',async()=>{
 const sent:SpeechChunk[]=[];let mainReady=false;
 const flow=new PlaybackWindow(new AbortController().signal,c=>sent.push(c));
 const clip={pcm:Buffer.alloc(48000).toString('base64'),sampleRate:24000,segmentId:-1,text:'sound'};
 const pending=flow.write(clip,()=>!mainReady);mainReady=true;
 assert.equal(await pending,false);assert.equal(sent.length,0);
 assert.equal(await flow.write({...clip,segmentId:0}),true);assert.ok(sent.every(c=>c.segmentId===0));
});

for (const sampleRate of [24000, 44100]) test(`flow control bounds a long burst at ${sampleRate} Hz without losing PCM`, async () => {
  const controller = new AbortController(); const sent: SpeechChunk[] = [];
  const flow = new PlaybackWindow(controller.signal, chunk => sent.push(chunk));
  const pcm = Buffer.alloc(sampleRate * 40 * 2, 1);
  let ended = false;
  const pending = flow.write({ pcm: pcm.toString('base64'), sampleRate, segmentId: 0, text: 'Длинная реплика.' }).then(() => { ended = true; });
  await setImmediate();
  const sentMs = () => sent.reduce((sum, chunk) => sum + Buffer.from(chunk.pcm, 'base64').length / 2 / chunk.sampleRate * 1000, 0);
  assert.ok(sentMs() <= 5000); assert.ok(sentMs() >= 4900); assert.equal(ended, false);
  flow.progress(6000); await setImmediate();
  assert.ok(sentMs() <= 5000, 'progress beyond sent audio must be ignored');
  let playedMs = 0;
  while (!ended) {
    playedMs = Math.floor(sentMs()); flow.progress(playedMs);
    await setImmediate();
    assert.ok(sentMs() - playedMs <= 5000.001);
  }
  await pending;
  assert.deepEqual(Buffer.concat(sent.map(chunk => Buffer.from(chunk.pcm, 'base64'))), pcm);
  assert.ok(sent.every(chunk => Buffer.from(chunk.pcm, 'base64').length / 2 / sampleRate <= 0.1));
});

test('interrupt releases a blocked writer and ignores regressive progress', async () => {
  const controller = new AbortController(); let sentMs = 0;
  const flow = new PlaybackWindow(controller.signal, chunk => { sentMs += Buffer.from(chunk.pcm, 'base64').length / 48; });
  const pending = flow.write({ pcm: Buffer.alloc(24000 * 20 * 2).toString('base64'), sampleRate: 24000, segmentId: 0, text: 'Ответ.' });
  const rejection = assert.rejects(pending, { name: 'AbortError' });
  await setImmediate(); flow.progress(1000); await setImmediate();
  assert.equal(sentMs, 6000);
  flow.progress(100); await setImmediate(); assert.equal(sentMs, 6000);
  controller.abort(); await rejection;
  flow.progress(6000); await setImmediate(); assert.equal(sentMs, 6000);
});
