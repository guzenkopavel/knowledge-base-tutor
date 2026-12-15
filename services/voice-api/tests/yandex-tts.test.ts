import test from 'node:test';
import assert from 'node:assert/strict';
import { openSpeech } from '../src/providers/yandex.ts';
import { readConfig } from '../src/config.ts';
import { ttsProvider } from '../src/providers/tts.ts';
import type { SpeechChunk, SpeechOptions } from '../src/providers/qwen.ts';

const options=(chunks:SpeechChunk[],ended:number[],signal=AbortSignal.timeout(3000)):SpeechOptions=>({
 key:'test-key',model:'livetts',voice:'vera',instruction:'support',url:'https://tts.api.cloud.yandex.net/tts/v3/utteranceSynthesis',signal,
 onAudio:c=>chunks.push(c),onSegmentEnd:id=>ended.push(id),
});
const audio=(data:string)=>JSON.stringify({result:{audioChunk:{data},chunkType:'AUDIO_ONLY'}});

test('SpeechKit preserves text in the synthesis request and playback events',async()=>{
 const chunks:SpeechChunk[]=[],ended:string[]=[],inputs:any[]=[];
 const text='Здравствуйте! Чем могу помочь?';
 const speech=await openSpeech({...options(chunks,[]),onSegmentEnd:(_id,text)=>ended.push(text)},async(_url,init)=>{
  inputs.push(JSON.parse(init!.body as string));
  return new Response(audio('AAA=')+'\n');
 });
 speech.append(text);await speech.finish();
 assert.equal(inputs[0].text,text);
 assert.deepEqual(chunks.map(c=>c.text),[text]);
 assert.deepEqual(ended,[text]);
});

test('SpeechKit streams PCM before EOF, tolerates metadata and byte boundaries, and serializes utterances',async()=>{
 const chunks:SpeechChunk[]=[],ended:number[]=[],inputs:any[]=[];
 let complete!:()=>void;
 const fetcher:typeof fetch=async(_url,init)=>{
  inputs.push(JSON.parse(init!.body as string));
  assert.equal(new Headers(init!.headers).get('Authorization'),'Api-Key test-key');
  const bytes=new TextEncoder().encode(JSON.stringify({result:{textChunk:{text:'Здравствуйте'},chunkType:'TEXT_ONLY'}})+'\n'+audio('AQACAA==')+'\n');
  return new Response(new ReadableStream({start(c){for(const b of bytes)c.enqueue(Uint8Array.of(b));complete=()=>{c.enqueue(new TextEncoder().encode(audio('AwAEAA==')));c.close();};}}));
 };
 const speech=await openSpeech(options(chunks,ended),fetcher);
 speech.append('Здравствуйте.');speech.append('До свидания.');
 for(let i=0;i<10&&!chunks.length;i++)await new Promise(r=>setImmediate(r));
 assert.equal(chunks.length,1);assert.deepEqual(ended,[]);assert.equal(inputs.length,1);
 complete();
 for(let i=0;i<10&&inputs.length<2;i++)await new Promise(r=>setImmediate(r));
 complete();await speech.finish();
 assert.deepEqual(inputs.map(i=>i.text),['Здравствуйте.','До свидания.']);
 assert.deepEqual(inputs[0].hints,[{voice:'vera'},{role:'support'}]);
 assert.deepEqual(inputs[0].outputAudioSpec,{rawAudio:{audioEncoding:'LINEAR16_PCM',sampleRateHertz:'24000'}});
 assert.equal(inputs[0].unsafeMode,true);
 assert.deepEqual(ended,[0,1]);assert.equal(chunks.length,4);
 assert.ok(chunks.every(c=>c.sampleRate===24000));
 assert.deepEqual(chunks.map(c=>c.segmentId),[0,0,1,1]);
});

test('SpeechKit close aborts pending synthesis and emits no late audio or segment acknowledgement',async()=>{
 const chunks:SpeechChunk[]=[],ended:number[]=[];let release!:()=>void;let signal!:AbortSignal;
 const fetcher:typeof fetch=async(_url,init)=>{
  signal=init!.signal!;
  await new Promise<void>(r=>{release=r;});
  return new Response(audio('AAA=')+'\n');
 };
 const speech=await openSpeech(options(chunks,ended),fetcher);speech.append('Поздний ответ');
 await new Promise(r=>setImmediate(r));speech.close();release();
 await assert.rejects(speech.finish(),{name:'AbortError'});
 assert.ok(signal.aborted);assert.deepEqual(chunks,[]);assert.deepEqual(ended,[]);
});

test('SpeechKit rejects provider errors, empty audio and incomplete PCM instead of reporting success',async()=>{
 for(const [response,pattern] of [
  [()=>new Response('private provider details',{status:403}),/SpeechKit: HTTP 403/],
  [()=>new Response(JSON.stringify({result:{textChunk:{text:'Без аудио'}}})),/empty or incomplete PCM/],
  [()=>new Response(audio('AQ==')),/empty or incomplete PCM/],
  [()=>new Response(JSON.stringify({error:{message:'synthesis failed'}})),/SpeechKit: invalid synthesis stream/],
 ] as const){
  const ended:number[]=[];const speech=await openSpeech(options([],ended),async()=>response());speech.append('Текст');
  await assert.rejects(speech.finish(),pattern);assert.deepEqual(ended,[]);
 }
});

test('SpeechKit routing uses a distinct credential and preserves the Russian support profile',async t=>{
 const provider=ttsProvider(readConfig({TTS_PROVIDER:'yandex',YANDEX_API_KEY:'speechkit-key',OPENROUTER_API_KEY:'different-key'}));
 assert.equal(provider.name,'Yandex SpeechKit');assert.equal(provider.key,'speechkit-key');assert.equal(provider.model,'livetts');
 assert.equal(provider.voice,'vera');assert.equal(provider.instruction,'support');
 t.mock.method(globalThis,'fetch',async(url:any,init:any)=>{
  assert.equal(url,provider.url);assert.equal(new Headers(init.headers).get('authorization'),'Api-Key speechkit-key');
  assert.deepEqual(JSON.parse(init.body).hints,[{voice:'vera'},{role:'support'}]);return new Response(audio('AAA=')+'\n');
 });
 const chunks:SpeechChunk[]=[];const session=await provider.openSpeech({...provider,signal:AbortSignal.timeout(3000),onAudio:c=>chunks.push(c),onSegmentEnd(){}});
 session.append('Здравствуйте.');await session.finish();session.close();assert.ok(chunks.length);
});
