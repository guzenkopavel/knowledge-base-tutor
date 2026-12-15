import assert from 'node:assert/strict';
import test from 'node:test';
import { setImmediate } from 'node:timers/promises';
import { readConfig, type Config } from '../src/config.ts';
import { ttsProvider } from '../src/providers/tts.ts';
import { clipPath, clipRecipe } from '../src/reaction-pack.ts';
import type { SpeechChunk, SpeechOptions } from '../src/providers/qwen.ts';

const config = () => readConfig({ TTS_PROVIDER:'grok', XAI_API_KEY:'private-xai-key', GROK_TTS_VOICE:'carina' });
function options(chunks: SpeechChunk[], ended: number[], signal = AbortSignal.timeout(3000)): SpeechOptions {
  return { ...ttsProvider(config()), signal, onAudio:chunk => chunks.push(chunk), onSegmentEnd:id => ended.push(id) };
}

test('direct Grok streams aligned PCM before EOF, awaits playback, and serializes segments', async t => {
  const chunks: SpeechChunk[] = [], ended: number[] = [];
  const bodies: any[] = [], sources: ReadableStreamDefaultController<Uint8Array>[] = [];
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  t.mock.method(globalThis,'fetch',async (url:string, init:RequestInit) => {
    assert.equal(url,'https://api.x.ai/v1/tts');
    assert.equal(new Headers(init.headers).get('authorization'),'Bearer private-xai-key');
    bodies.push(JSON.parse(String(init.body)));
    return new Response(new ReadableStream<Uint8Array>({start(controller) {
      sources.push(controller); controller.enqueue(Uint8Array.of(1,0,2));
    }}), {headers:{'Content-Type':'audio/pcm;rate=24000;channels=1'}});
  });
  const settings = options(chunks,ended);
  settings.onAudio = async chunk => { chunks.push(chunk); if(chunks.length===1)await held; };
  const speech = await ttsProvider(config()).openSpeech(settings);
  speech.append('Привет.'); speech.append('Hello, API.');
  const done = speech.finish();
  await setImmediate();
  assert.equal(chunks.length,1); assert.equal(bodies.length,1); assert.deepEqual(ended,[]);
  sources[0].enqueue(Uint8Array.of(0,3,0)); sources[0].close();
  await setImmediate(); assert.equal(chunks.length,1); assert.equal(bodies.length,1);
  release(); await setImmediate();
  assert.equal(bodies.length,2);
  sources[1].enqueue(Uint8Array.of(0)); sources[1].close();
  await done;
  assert.deepEqual(bodies[0],{text:'Привет.',voice_id:'carina',language:'auto',output_format:{codec:'pcm',sample_rate:24000},
    speed:1.05,optimize_streaming_latency:1,text_normalization:true,with_timestamps:false});
  assert.deepEqual(ended,[0,1]); assert.ok(chunks.every(c=>c.sampleRate===24000));
  assert.deepEqual(Buffer.concat(chunks.filter(c=>c.segmentId===0).map(c=>Buffer.from(c.pcm,'base64'))), Buffer.from([1,0,2,0,3,0]));
});

test('Grok rejects failed, malformed, empty and truncated streams without claiming a completed segment', async t => {
  for(const response of [new Response('private provider text',{status:429}),new Response('error',{headers:{'Content-Type':'application/json'}}),
    new Response(Uint8Array.of(1,0),{headers:{'Content-Type':'audio/pcm;rate=48000'}}),
    new Response(Uint8Array.of(1,0),{headers:{'Content-Type':'audio/pcm;channels=2'}}),
    new Response(new Uint8Array(),{headers:{'Content-Type':'audio/pcm'}}),
    new Response(Uint8Array.of(1,0,2),{headers:{'Content-Type':'audio/pcm'}})]) {
    await t.test(String(response.status)+' '+response.headers.get('content-type'),async t => {
      t.mock.method(globalThis,'fetch',async()=>response);
      const ended:number[]=[],speech=await ttsProvider(config()).openSpeech(options([],ended));
      speech.append('Проба.');
      await assert.rejects(speech.finish(),error=>error instanceof Error && !error.message.includes('private provider text'));
      assert.deepEqual(ended,[]);
    });
  }
});

test('closing Grok cancels a late response and drops queued audio', async t => {
  let release!: (response: Response) => void, signal!: AbortSignal;
  let requests=0,cancelled=false;
  t.mock.method(globalThis,'fetch',async (_url:string, init:RequestInit) => {
    requests++;signal=init.signal as AbortSignal;
    return new Promise<Response>(resolve=>{release=resolve;});
  });
  const chunks:SpeechChunk[]=[],ended:number[]=[],speech=await ttsProvider(config()).openSpeech(options(chunks,ended));
  speech.append('Первая.');speech.append('Уже не звучит.');await setImmediate();speech.close();
  release(new Response(new ReadableStream({cancel(){cancelled=true;}}),{headers:{'Content-Type':'audio/pcm'}}));
  await assert.rejects(speech.finish(),{name:'AbortError'});
  assert.ok(signal.aborted && cancelled);assert.equal(requests,1);assert.deepEqual(chunks,[]);assert.deepEqual(ended,[]);
});

test('Grok configuration and cache isolate the voice, language, tempo and reaction recipe', () => {
  const c=config(),phrase={id:'hmm',text:'М-м.',when:'слушает',delivery:'One quiet attentive hum.'};
  assert.equal(ttsProvider(c).configured,true);
  assert.equal(ttsProvider({...c,XAI_API_KEY:''}).configured,false);
  const path=clipPath(c,phrase.text);
  const variants:Partial<Config>[]=[{GROK_TTS_VOICE:'liora'},{GROK_TTS_LANGUAGE:'ru'},{GROK_TTS_SPEED:1.15},{GROK_TTS_LATENCY:0}];
  for(const changed of variants) {
    assert.notEqual(clipPath({...c,...changed},phrase.text),path);
  }
  assert.equal(clipRecipe(c,phrase)?.input,'<soft>М-м.</soft>');
  assert.equal(clipRecipe(c,{...phrase,vocalTag:'laugh'})?.input,'[chuckle]');
  assert.equal(clipRecipe(c,{...phrase,vocalTag:'gasp'}),undefined);
  assert.notEqual(clipRecipe(c,phrase)?.path,clipPath({...c,TTS_PROVIDER:'openrouter'},phrase.text));
});

test('Liora renders trusted tone and laugh recipes on Grok, with ordinary delivery for unsupported tones',async t=>{
  const speaker=ttsProvider({...config(),GROK_TTS_VOICE:'liora'});
  const inputs:string[]=[];
  t.mock.method(globalThis,'fetch',async (_url:string, init:RequestInit)=>{
    const body=JSON.parse(String(init.body));
    assert.equal(body.voice_id,'liora');
    inputs.push(body.text);
    return new Response(new Uint8Array(4800),{headers:{'Content-Type':'audio/pcm'}});
  });
  const base={...options([],[]),...speaker,conversationReply:true};
  for(const tone of ['happy','curious','playful'] as const){
    const session=await speaker.openSpeech({...base,tone,afterLaugh:tone==='playful'});
    session.append('Вот это да!');
    await session.finish();
  }
  await speaker.renderRecipe(speaker.capabilities.offlineEffectRecipes.laugh!,base,'(смех)');
  assert.deepEqual(inputs,['<emphasis>Вот это да!</emphasis>','Вот это да!','<soft>Вот это да!</soft>','[laugh]']);
});
