import test from 'node:test';import assert from 'node:assert/strict';import {WaitingPhrases,phraseText,phraseVariants} from '../src/waiting-phrases.ts';import {readConfig} from '../src/config.ts';
test('missing TTS configuration leaves filler unavailable without blocking',async()=>{
 const cache=new WaitingPhrases();await cache.prepare(readConfig({}));assert.equal(cache.get('generic'),undefined);
});
test('all cached phrases use the same voice within the shared single-request budget',async t=>{
 let active=0,max=0,calls=0;const voices=new Set<string>();
 t.mock.method(globalThis,'fetch',(async(_url:any,options:any)=>{
  calls++;active++;max=Math.max(max,active);voices.add(JSON.parse(options.body).voice);
  await new Promise(r=>setTimeout(r,5));active--;
  return new Response(new Uint8Array(960),{headers:{'content-type':'audio/pcm'}});
 }) as typeof fetch);
 const cache=new WaitingPhrases();const config=readConfig({TTS_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test'});
 await cache.prepare(config);assert.equal(calls,new Set(Object.values(phraseVariants).flat()).size);assert.equal(max,1);assert.equal(voices.size,1);assert.ok(cache.get('generic')?.chunks.length);
 await cache.prepare(config);assert.equal(calls,new Set(Object.values(phraseVariants).flat()).size);
});
test('waiting variants rotate per caller and every variant uses its own cached audio',async t=>{
 t.mock.method(globalThis,'fetch',(async(_url:any,options:any)=>new Response(new Uint8Array(960),{headers:{'content-type':'audio/pcm'}})) as typeof fetch);
 const cache=new WaitingPhrases();await cache.prepare(readConfig({TTS_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test'}));
 const first=cache.get('generic')!;let previous=first;const seen=new Set([first.text]);
 for(let i=0;i<3;i++){
  const next=cache.get('generic',previous.text)!;assert.notEqual(next.text,previous.text);assert.equal(next.chunks[0].text,next.text);seen.add(next.text);previous=next;
 }
 assert.ok(seen.size>=3);assert.equal(cache.get('generic')?.text,first.text);
 assert.equal(cache.get('ack_wait')?.text,phraseText.ack_wait);
 assert.equal(cache.get('presence',phraseText.presence)?.text,phraseText.presence);
});

test('the shipped Russian Serena bank loads every editorial line without a synthesis request', async t => {
  const network = t.mock.method(globalThis, 'fetch', async () => { throw new Error('offline'); });
  const cache = new WaitingPhrases();
  const config = readConfig({
    TTS_PROVIDER: 'openrouter', OPENROUTER_TTS_MODEL: 'qwen/qwen3-tts-1.7b',
    OPENROUTER_TTS_VOICE: 'serena', OPENROUTER_API_KEY: 'test',
  });
  await cache.prepare(config);
  for (const kind of Object.keys(phraseVariants) as Array<keyof typeof phraseVariants>) {
    const found = new Set<string>();
    let previous: string | undefined;
    for (const _ of phraseVariants[kind]) {
      const clip = cache.get(kind, previous);
      assert.ok(clip);
      assert.ok(clip.chunks.length > 0);
      assert.ok(clip.chunks.every(chunk => chunk.sampleRate === 24000 && chunk.text === clip.text));
      found.add(clip.text);
      previous = clip.text;
    }
    assert.deepEqual(found, new Set(phraseVariants[kind]));
  }
  assert.equal(network.mock.callCount(), 0);
  await cache.prepare({ ...config, OPENROUTER_TTS_MODEL: 'google/gemini-3.8-flash-lite-tts', OPENROUTER_TTS_VOICE: 'Sulafat', WAITING_PHRASES_MODE: 'off' });
  assert.equal(cache.get('greeting'), undefined);
  assert.equal(cache.get('generic'), undefined);
  assert.equal(network.mock.callCount(), 0);
  await cache.prepare({ ...config, OPENROUTER_TTS_VOICE: 'vivian' });
  assert.equal(cache.get('greeting'), undefined);
  assert.ok(network.mock.callCount() > 0);
});
