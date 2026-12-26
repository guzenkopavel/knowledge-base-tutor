import { base64ToInt16, preparePcmSource, stopPcmSource } from '@voice/voice-protocol/browser-audio';
import assert from 'node:assert/strict';
import test from 'node:test';

import { AudioPlayer, createPcmBuffer, type AudioContextLike, type AudioSegment, type AudioSourceLike } from '../src/audio.ts';

class FakeBuffer {
  private readonly channel: Float32Array;
  constructor(readonly length: number, readonly sampleRate: number) { this.channel = new Float32Array(length); }
  getChannelData() { return this.channel; }
}

class FakeSource {
  buffer: FakeBuffer | null = null;
  onended: (() => void) | null = null;
  started = false;
  startAt: number | undefined;
  stopped = false;
  constructor(private readonly destination: unknown) {}
  connect(node: unknown) { assert.equal(node, this.destination); }
  start(when?: number) { this.started = true; this.startAt = when; }
  stop() { this.stopped = true; }
}

class FakeContext implements AudioContextLike {
  readonly sampleRate = 24000;
  currentTime = 0;
  closed = false;
  sources: FakeSource[] = [];
  constructor(readonly destination = {}) {}
  createBuffer(channels: number, length: number, sampleRate: number) { return new FakeBuffer(length, sampleRate); }
  createBufferSource(): AudioSourceLike {
    const source = new FakeSource(this.destination); this.sources.push(source);
    return source as unknown as AudioSourceLike;
  }
  close() { this.closed = true; }
}

function segment(turnId: number, segmentId: number): AudioSegment {
  return { turnId, segmentId, pcm: 'AAA=', sampleRate: 24000, text: 'Привет' };
}

test('queue capacity is thirty seconds at both 24 and 44.1 kHz', () => {
  for (const sampleRate of [24000, 44100]) {
    const errors: string[] = [];
    const player = new AudioPlayer(new FakeContext(), { onPlaybackError: text => errors.push(text) });
    player.startTurn(1); player.pause(1, 1);
    const chunk = { ...segment(1, 0), sampleRate, pcm: Buffer.alloc(sampleRate * 2).toString('base64') };
    for (let second = 0; second < 30; second++) assert.equal(player.play(chunk), true, `${sampleRate} Hz, second ${second + 1}`);
    assert.equal(player.play(chunk), false);
    assert.equal(errors.length, 1);
    player.close();
  }
});

test('playback progress counts actual audio time, freezes on pause and resets per turn', t => {
  t.mock.timers.enable({ apis: ['setInterval'] });
  const context = new FakeContext(); const progress: { turnId: number; playedMs: number }[] = [];
  const player = new AudioPlayer(context, { onPlaybackProgress: (turnId, playedMs) => progress.push({ turnId, playedMs }) });
  const chunk = { ...segment(1, 0), sampleRate: 44100, pcm: Buffer.alloc(44100 * 4).toString('base64') };
  player.startTurn(1); player.play(chunk);
  context.currentTime = 0.58; t.mock.timers.tick(250);
  assert.equal(progress.at(-1)?.playedMs, 500);
  player.pause(1, 1); const before = progress.at(-1)!.playedMs;
  context.currentTime = 20; t.mock.timers.tick(500);
  assert.equal(progress.at(-1)?.playedMs, before, 'a paused audio clock must not grant more credit');
  player.resume(1, 2);
  context.currentTime = 20.58; t.mock.timers.tick(250);
  assert.ok(Math.abs(progress.at(-1)!.playedMs - 1000) <= 1, 'pause keeps a sample-exact tail, progress rounds down to milliseconds');
  player.startTurn(2); player.play({ ...chunk, turnId: 2 });
  context.currentTime = 20.66; t.mock.timers.tick(250);
  assert.equal(progress.at(-1)?.turnId, 2);
  assert.equal(progress.at(-1)?.playedMs, 0);
  player.interrupt(); const count = progress.length;
  t.mock.timers.tick(1000); assert.equal(progress.length, count);
});

test('PCM buffer conversion uses the declared sample rate and signed range', () => {
  const context = new FakeContext();
  const buffer = createPcmBuffer(context, new Int16Array([0, 32767, -32768]), 24000);
  const channel = buffer.getChannelData(0);
  assert.equal(channel.length, 3);
  assert.equal(channel[1], 32767 / 32768);
  assert.equal(channel[2], -1);
});

test('a stale turn is rejected and a new turn clears the playback queue', () => {
  const played: number[] = [];
  const context = new FakeContext();
  const player = new AudioPlayer(context, { onSegmentPlayed: item => played.push(item.segmentId) });
  player.startTurn(1);
  assert.equal(player.play(segment(1, 0)), true);
  player.startTurn(2);
  assert.equal(player.play(segment(1, 1)), false, 'stale generation must be rejected');
  assert.equal(player.play(segment(2, 0)), true);
  player.interrupt();
  assert.equal(context.closed, false);
});

test('all scheduled sources stop when the call is interrupted', () => {
  const played: number[] = [];
  const context = new FakeContext();
  const player = new AudioPlayer(context, { onSegmentPlayed: item => played.push(item.segmentId) });
  player.startTurn(7);
  assert.equal(player.play(segment(7, 0)), true);
  assert.equal(player.play(segment(7, 1)), true);
  const lateEnded = context.sources[0].onended;
  player.interrupt();
  assert.equal(context.sources.length, 2);
  assert.ok(context.sources.every(source => source.stopped && source.onended === null));
  lateEnded?.();
  assert.deepEqual(played, []);
});

test('network chunks are scheduled contiguously before delayed JavaScript end events', () => {
  const context = new FakeContext(); context.currentTime = 10;
  const player = new AudioPlayer(context); player.startTurn(1);
  const chunk = { ...segment(1, 0), pcm: Buffer.alloc(4800).toString('base64') }; // 100 ms at 24 kHz
  player.play(chunk);
  context.currentTime = 10.02;
  player.play(chunk);
  assert.equal(context.sources.length, 2, 'both chunks must reach the audio clock before onended fires');
  const [first, second] = context.sources;
  assert.ok(first.startAt! >= 10 && first.startAt! <= 10.1, 'bounded initial buffering');
  assert.ok(Math.abs(second.startAt! - first.startAt! - 0.1) < 1e-9, 'no gaps or overlap between PCM chunks');
  context.currentTime = 11; first.onended?.(); // busy main thread delivered the event late
  assert.equal(context.sources.length, 2, 'callbacks do not start audio');
});

test('network underrun rebases playback to the current audio clock', () => {
  const context = new FakeContext();
  const player = new AudioPlayer(context); player.startTurn(1);
  player.play(segment(1, 0));
  context.currentTime = 2;
  player.play(segment(1, 0));
  assert.equal(context.sources.length, 2);
  assert.ok(context.sources[1].startAt! >= 2, 'never schedule newly arrived audio in the past');
});

test('playback diagnostics distinguish scheduling, underrun and cancellation',()=>{
  const context=new FakeContext();const events:{name:string;detail:any}[]=[];
  const player=new AudioPlayer(context,{onTrace:(name,detail)=>events.push({name,detail})});
  player.startTurn(9);player.play(segment(9,0));player.play(segment(9,0));
  assert.equal(events.filter(e=>e.name==='playback.scheduled').length,1);
  context.currentTime=2;player.play(segment(9,0));player.interrupt();
  assert.deepEqual(events.map(e=>e.name),['playback.scheduled','playback.underrun','playback.interrupt']);
  assert.equal(events.at(-1)?.detail.turnId,9);
  assert.ok(events.at(-1)?.detail.remainingMs>0);
});

test('closing stops playback and closes the audio context once', () => {
  const context = new FakeContext();
  const player = new AudioPlayer(context);
  player.startTurn(3);
  player.play(segment(3, 0));
  player.close();
  assert.equal(context.closed, true);
  assert.equal(player.isClosed, true);
  assert.equal(player.play(segment(3, 1)), false);
});

test('multiple chunks of one sentence all play; completion waits for server audio_end', () => {
  const sources: FakeSource[] = [];
  const context = new FakeContext();
  context.createBufferSource = () => { const source = new FakeSource(context.destination); sources.push(source); return source as unknown as AudioSourceLike; };
  const played: number[] = []; const done: number[] = [];
  const player = new AudioPlayer(context, { onSegmentPlayed: s => played.push(s.segmentId), onPlaybackDone: id => done.push(id) });
  player.startTurn(1);
  assert.equal(player.play(segment(1, 0)), true);
  assert.equal(player.play(segment(1, 0)), true);
  player.endSegment(1, 0, 'Привет');
  sources[0].onended?.();
  assert.deepEqual(played, []);
  sources[1].onended?.();
  assert.deepEqual(played, [0]);
  assert.deepEqual(done, []);
  player.endTurn(1);
  assert.deepEqual(done, [1]);
});

test('local interruption rejects late chunks until a new server turn', () => {
  const player = new AudioPlayer(new FakeContext());
  player.startTurn(5); player.play(segment(5, 0)); player.interrupt();
  assert.equal(player.play(segment(5, 1)), false);
  player.startTurn(6); assert.equal(player.play(segment(6, 0)), true);
});

test('ending while microphone permission is pending stops the eventual stream', async t => {
  const { CallAudio }=await import('../src/audio.ts');
  let acquire!:(stream:any)=>void;let stopped=0;
  let contextOptions: AudioContextOptions | undefined;
  class PendingContext {
    constructor(options?: AudioContextOptions) { contextOptions=options; }
    sampleRate=24000; audioWorklet={addModule:async()=>{}}; resume=async()=>{}; close=async()=>{};
  }
  Object.defineProperty(globalThis,'AudioContext',{value:PendingContext,configurable:true});
  t.after(()=>{delete (globalThis as any).AudioContext;});
  const originalNavigator=Object.getOwnPropertyDescriptor(globalThis,'navigator');
  Object.defineProperty(globalThis,'navigator',{value:{mediaDevices:{getUserMedia:()=>new Promise(r=>acquire=r)}},configurable:true});
  t.after(()=>{if(originalNavigator)Object.defineProperty(globalThis,'navigator',originalNavigator);});
  const audio=new CallAudio();const pending=audio.start();
  assert.equal(contextOptions?.sampleRate,24000,'resample the continuous output, not each tiny TTS buffer independently');
  await new Promise(r=>setImmediate(r));audio.close();
  acquire({getTracks:()=>[{stop:()=>stopped++}]});
  await pending.catch(()=>{});
  assert.equal(stopped,1);assert.equal(audio.active,false);
});

test('pause keeps exact unplayed tail and microphone context alive',()=>{
 const ctx=new FakeContext();const p=new AudioPlayer(ctx);p.startTurn(1);
 const pcm=Int16Array.from({length:24000},(_,i)=>i%1000);
 p.play({...segment(1,0),pcm:Buffer.from(pcm.buffer).toString('base64')});
 ctx.currentTime=.33;
 assert.equal(p.pause(1,1),18000);
 p.play(segment(1,1));assert.equal(ctx.sources.length,1);
 ctx.currentTime=2;p.resume(1,2);
 assert.equal(ctx.sources[1].buffer!.length,18000);
 assert.equal(ctx.sources[1].buffer!.getChannelData()[0],pcm[6000]/32768);
 assert.equal(ctx.closed,false);
});
test('paused completion waits, stale controls and late onended cannot consume tail',()=>{
 const ctx=new FakeContext();let done=0;const p=new AudioPlayer(ctx,{onPlaybackDone:()=>done++});p.startTurn(2);
 p.play(segment(2,0));const late=ctx.sources[0].onended;p.pause(2,1);late?.();p.endTurn(2);
 assert.equal(done,0);assert.equal(p.resume(1,2),0);assert.equal(ctx.sources.length,1);
 p.resume(2,2);ctx.sources.at(-1)!.onended?.();assert.equal(done,1);
});
test('paused PCM is bounded to thirty seconds',()=>{
 let error='';const p=new AudioPlayer(new FakeContext(),{onPlaybackError:m=>error=m});p.startTurn(1);p.pause(1,1);
 p.play({...segment(1,0),pcm:Buffer.alloc(31*24000*2).toString('base64')});assert.ok(error);
});

test('playback start telemetry separates filler and content and suppresses interrupted timers',t=>{
 t.mock.timers.enable({apis:['setTimeout']});const context=new FakeContext(),events:any[]=[];
 const player=new AudioPlayer(context,{onTrace:(name,detail)=>events.push({name,...detail})});
 player.startTurn(1);player.play(segment(1,-1));player.play(segment(1,0));context.currentTime=.1;t.mock.timers.tick(100);
 assert.deepEqual(events.filter(e=>e.name==='playback.started').map(e=>e.segmentId),[-1,0]);
 player.startTurn(2);player.play(segment(2,0));player.interrupt();context.currentTime=1;t.mock.timers.tick(1000);
 assert.equal(events.filter(e=>e.name==='playback.started'&&e.turnId===2).length,0);player.close();
});

test('cursor follows the audio clock inside a segment and survives pause, resume and cancel',t=>{
 const context=new FakeContext();const cursors:any[]=[];
 const player=new AudioPlayer(context,{onCursor:c=>cursors.push(c)});
 t.after(()=>player.close());
 const chunk={...segment(1,0),pcm:Buffer.alloc(24000*2).toString('base64')};
 player.startTurn(1);player.play(chunk);player.play(chunk);
 context.currentTime=.58;player.pause(1,1);
 assert.ok(Math.abs(cursors.find(c=>c.reason==='pause')?.playedSamples-12000)<=1,'a future chunk must not advance the cursor');
 context.currentTime=20;player.resume(1,2);context.currentTime=20.58;player.interrupt();
 assert.equal(cursors.at(-1).reason,'cancel');assert.ok(Math.abs(cursors.at(-1).playedSamples-24000)<=1);
 player.close();
});

test('shared browser audio keeps the independent lead policies and stops each source once', () => {
  const ctx = new FakeContext();
  assert.throws(() => base64ToInt16('AA=='), /Incomplete/);
  const pcm = base64ToInt16('AID/fw==');
  assert.deepEqual([...pcm], [-32768, 32767]);
  const a = preparePcmSource(ctx,ctx.destination,pcm,24000,0.01,0.08);
  const b = preparePcmSource(ctx,ctx.destination,pcm,24000,0.01,0.025,true);
  assert.equal(a.startAt,0.01);
  assert.equal(b.startAt,0.025);
  assert.equal(b.endAt,0.025 + 2 / 24000);
  let stops=0;
  b.source.stop=()=>{ stops++; };
  stopPcmSource(b.source);
  stopPcmSource(b.source);
  assert.equal(stops,1);
});
