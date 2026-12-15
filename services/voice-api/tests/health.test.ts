import test from 'node:test';import assert from 'node:assert/strict';
import {createVoiceServer} from '../src/index.ts';import {readConfig} from '../src/config.ts';
test('health does not treat configured Pipecat credentials as readiness',async t=>{
 const app=createVoiceServer(readConfig({VOICE_ENGINE:'pipecat',VOICE_INPUT_TOKEN:'private-test-token',OLLAMA_URL:'http://127.0.0.1:1'}));
 await new Promise<void>(r=>app.server.listen(0,'127.0.0.1',r));t.after(()=>app.close());const addr=app.server.address();assert.ok(addr&&typeof addr==='object');
 const h=await (await fetch(`http://127.0.0.1:${addr.port}/api/health`)).json();
 assert.equal(h.voice.engine,'pipecat');assert.equal(h.voice.ready,false);assert.equal(h.ready,false);assert.equal(JSON.stringify(h).includes('private-test-token'),false);
 assert.equal(h.tts.budget.scope,'single-process');assert.equal(h.tts.budget.multiReplicaSupported,false);
 assert.equal(h.tts.budget.maxConcurrent,1);assert.equal(h.tts.budget.maxQueued,12);
 assert.equal(h.tts.budget.usefulWaitMs,1500);assert.equal(h.tts.budget.prefetchWaitMs,500);
});

import { providerStatusFromHealth } from '@voice/voice-protocol';

test('public health maps the OpenRouter model status',()=>{
 assert.equal(providerStatusFromHealth({llm:{reachable:true}}).llm,true);
 assert.equal(providerStatusFromHealth({llm:{reachable:false},ollama:{reachable:true}}).llm,false);
});

test('health statuses map configured STT, configured TTS, and reachable Ollama', () => {
  assert.deepEqual(
    providerStatusFromHealth({
      ollama: { configured: true, reachable: true, model: 'gemma4:31b-cloud' },
      stt: { configured: true, model: 'flux-general-multi', verification: 'checked-on-call' },
      tts: { configured: false, model: 'qwen3-tts-instruct-flash-realtime', voice: 'Serena', verification: 'checked-on-call' },
      ready: false,
    }),
    { stt: true, tts: false, llm: true },
  );
});

import {WebSocket} from 'ws';
test('failed worker marks health unready and releases an active call',async t=>{
 const voice={engine:'pipecat' as const,ready:true,model:'smart-turn-v3.2-cpu',error:null as string|null};
 const app=createVoiceServer(readConfig({PORT:undefined,VOICE_ENGINE:'pipecat',OLLAMA_URL:'http://127.0.0.1:1'}),voice);
 await new Promise<void>(r=>app.server.listen(0,'127.0.0.1',r));t.after(()=>app.close());const a=app.server.address();assert.ok(a&&typeof a==='object');
 const ws=new WebSocket(`ws://127.0.0.1:${a.port}/ws`,{origin:'http://127.0.0.1:4317'});t.after(()=>ws.terminate());const events:any[]=[];ws.on('message',r=>events.push(JSON.parse(r.toString())));
 await new Promise<void>(r=>ws.once('open',r));ws.send(JSON.stringify({type:'start',mode:'text',scenario:'normal',sampleRate:24000}));
 await new Promise(r=>setTimeout(r,20));app.voiceFailed('Речевой движок остановлен');await new Promise(r=>setTimeout(r,20));
 assert.equal(voice.ready,false);assert.ok(events.some(e=>e.type==='error'&&e.component==='voice'));assert.ok(events.some(e=>e.type==='ended'&&e.reason==='voice_unavailable'));
});
