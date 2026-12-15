import test from 'node:test';
import assert from 'node:assert/strict';
import {readConfig} from '../src/config.ts';
import {createVoiceServer} from '../src/index.ts';
import {CallSession} from '../src/call.ts';

test('Grok health reports direct STT without leaking the key or changing the demo voice',async t=>{
 const config=readConfig({VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',XAI_API_KEY:'private-xai-key',
  LLM_PROVIDER:'chutes',TTS_PROVIDER:'openrouter',OPENROUTER_TTS_MODEL:'google/gemini-3.8-flash-lite-tts',
  OPENROUTER_TTS_VOICE:'Sulafat',JEV_MODE:'active'});
 const app=createVoiceServer(config);
 await new Promise<void>(r=>app.server.listen(0,'127.0.0.1',r));t.after(()=>app.close());
 const a=app.server.address();assert.ok(a&&typeof a==='object');
 const h=await (await fetch(`http://127.0.0.1:${a.port}/api/health`)).json();
 assert.deepEqual(h.stt,{provider:'Grok',configured:true,model:'grok-voice-transcribe-2.0',verification:'checked-on-call'});
 assert.equal(h.tts.voice,'Sulafat');
 assert.equal(h.llm.provider,'chutes');
 assert.equal(config.JEV_MODE,'active');
 assert.equal(JSON.stringify(h).includes('private-xai-key'),false);
});

test('Grok validates its own key and vocabulary before starting a voice call',async()=>{
 const call=new CallSession(readConfig({STT_PROVIDER:'grok',OPENROUTER_API_KEY:'another-provider'}),()=>{},()=>{});
 try{await assert.rejects(call.start({mode:'voice',scenario:'normal',sampleRate:24000}),/Grok/);}
 finally{call.end('test');}
 assert.throws(()=>readConfig({STT_PROVIDER:'grok',VOICE_ENGINE:'legacy'}),/pipecat/);
 assert.throws(()=>readConfig({STT_PROVIDER:'grok',STT_KEYTERMS:'x'.repeat(51)}),/50/);
 assert.doesNotThrow(()=>readConfig({STT_PROVIDER:'whisper-mlx',STT_KEYTERMS:'x'.repeat(51)}));
});

test('health reports the selected SpeechKit STT without requiring a Deepgram key',async t=>{
 const config=readConfig({VOICE_ENGINE:'pipecat',STT_PROVIDER:'yandex',YANDEX_API_KEY:'private-speechkit-key',OLLAMA_URL:'http://127.0.0.1:1'});
 const app=createVoiceServer(config);
 await new Promise<void>(r=>app.server.listen(0,'127.0.0.1',r));t.after(()=>app.close());
 const a=app.server.address();assert.ok(a&&typeof a==='object');
 const h=await (await fetch(`http://127.0.0.1:${a.port}/api/health`)).json();
 assert.equal(h.stt.configured,true);
 assert.equal(h.stt.provider,'Yandex SpeechKit');
 assert.equal(h.stt.model,'general');
 assert.equal(JSON.stringify(h).includes('private-speechkit-key'),false);
});

test('SpeechKit cannot silently start through the legacy Deepgram transport',()=>{
 assert.throws(()=>readConfig({VOICE_ENGINE:'legacy',STT_PROVIDER:'yandex'}),/pipecat/);
});

test('voice call validates the selected STT key before contacting the sidecar',async()=>{
 const call=new CallSession(readConfig({VOICE_ENGINE:'pipecat',STT_PROVIDER:'yandex',DEEPGRAM_API_KEY:'other-provider-key'}),()=>{},()=>{});
 try {await assert.rejects(call.start({mode:'voice',scenario:'normal',sampleRate:24000}),/SpeechKit/);}
 finally {call.end('test');}
});
