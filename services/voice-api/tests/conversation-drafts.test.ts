import test,{type TestContext} from 'node:test';import assert from 'node:assert/strict';import {setImmediate} from 'node:timers/promises';
import {CallSession,type CallDependencies} from '../src/call.ts';import {readConfig} from '../src/config.ts';import {phraseText} from '../src/waiting-phrases.ts';
import type {VoiceInputOptions} from '../src/voice-input.ts';import type {ServerEvent} from '@voice/voice-protocol';
async function setup(t:TestContext,deps:Partial<CallDependencies>={},preemptive:'off'|'llm'|'llm_tts'='llm'){
 let input!:VoiceInputOptions;const events:ServerEvent[]=[];const messages:string[][]=[];const signals:AbortSignal[]=[];
 const call=new CallSession(readConfig({LLM_PROVIDER:'chutes',STT_PROVIDER:'whisper-mlx',VOICE_ENGINE:'pipecat',TTS_PROVIDER:'yandex',YANDEX_API_KEY:'test',VOICE_PREEMPTIVE:preemptive}),e=>events.push(e),()=>{},
  {voice:async o=>{input=o;return {capabilities:{stableHypothesisV1:true,alignPlaybackV1:true},sendAudio(){},mute(){},close(){}};},
   phrases:{get:k=>k==='greeting'?{text:phraseText.greeting,chunks:[{pcm:'AQA=',sampleRate:24000,segmentId:0,text:phraseText.greeting}]}:undefined},
   llm:{async chat(msg,_tools,signal,onText){messages.push(msg.map(m=>m.content));signals.push(signal);onText?.('Снег белый. Кристаллы отражают свет.');return {role:'assistant',content:'Снег белый. Кристаллы отражают свет.'};}},
   speech:async o=>{let text='';return {append:t=>{text+=t;},done:Promise.resolve(),close(){},finish:async()=>{await o.onAudio({pcm:Buffer.alloc(96000).toString('base64'),sampleRate:24000,segmentId:0,text});o.onSegmentEnd(0,text);}};},...deps});
 t.after(()=>call.end('test'));await call.start({mode:'voice',sampleRate:24000,greeting:phraseText.greeting,playbackTelemetry:1});call.playbackDone(call.diagnosticContext.turnId);events.length=0;
 const b={v:1 as const,callId:input.callId,seq:1,audioMs:0,utteranceId:1};
 const hypothesis=(text:string,full=true,prefix=text)=>input.onHypothesis?.({...b,v:2,type:'hypothesis',inputEpoch:0,revision:1,text,full,stablePrefix:prefix,startMs:0,endMs:400});
 const start=()=>{input.onEvent({...b,type:'vad',phase:'start'});input.onEvent({...b,type:'vad',phase:'stop',audioMs:400});};
 const final=(text:string)=>input.onEvent({...b,type:'endpoint',text,reason:'smart_turn',audioMs:400});
 return {call,events,messages,signals,hypothesis,start,final};
}
test('a corrected final cancels its draft and starts ordinary streaming within an integer shared budget',async t=>{
 const f=await setup(t);f.start();f.hypothesis('Запусти 15 серверов.');await setImmediate();
 assert.equal(f.messages.length,1);assert.equal(f.events.some(e=>e.type==='audio'),false);
 f.final('Не запускай 15 серверов.');await setImmediate();await setImmediate();
 assert.equal(f.messages.length,2);assert.equal(f.signals[0].aborted,true);
 assert.ok(f.messages[1].at(-1)?.startsWith('Не запускай 15'));
 assert.ok(f.events.some(e=>e.type==='audio_end'));
 assert.equal(f.events.some(e=>e.type==='error'),false);
});
test('a matching final promotes one stream, and an incomplete rolling hypothesis does not speculate',async t=>{
 const f=await setup(t);f.start();f.hypothesis('Почему снег белый?',false);await setImmediate();assert.equal(f.messages.length,0);
 f.hypothesis('Почему снег белый?',true,'почему снег');await setImmediate();assert.equal(f.messages.length,0);
 f.hypothesis('Почему снег белый?');await setImmediate();assert.equal(f.messages.length,1);
 assert.equal(f.events.some(e=>e.type==='audio'),false);f.final('Почему снег белый?');await setImmediate();await setImmediate();
 assert.equal(f.messages.length,1);assert.ok(f.events.some(e=>e.type==='audio_end'));
});
test('mute invalidates a prepared reply and ignores old hypotheses',async t=>{
 const f=await setup(t);f.start();f.hypothesis('Почему снег белый?');await setImmediate();f.call.mute(true);f.hypothesis('Почему снег белый?');await setImmediate();
 assert.equal(f.signals[0].aborted,true);assert.equal(f.events.some(e=>e.type==='audio'),false);assert.equal(f.messages.length,1);
});
test('heard word alignment refines the interrupted turn before the next context freezes',async t=>{
 let resolve!:(r:{status:'aligned';prefix:string})=>void;const result=new Promise<{status:'aligned';prefix:string}>(r=>resolve=r);let alignCalls=0;
 const f=await setup(t,{align:async()=>{alignCalls++;return result;}},'off');
 await f.call.text('Почему снег белый?');const id=f.call.diagnosticContext.turnId;
 f.call.playbackCursor({type:'playback_cursor',seq:1,source:{kind:'reply',turnId:id,segmentId:0},playedSamples:12000,sampleRate:24000,reason:'pause'});
 f.call.interrupt('confirmed_speech');resolve({status:'aligned',prefix:'Снег белый'});await setImmediate();await f.call.text('А почему?');
 assert.equal(alignCalls,1);assert.ok(f.messages.at(-1)?.some(s=>s.includes('Снег белый [Ответ прерван;')));
 assert.equal(f.messages.at(-1)?.slice(1,-1).some(s=>s.includes('Кристаллы отражают свет')),false);
});
test('a late alignment cannot rewrite already frozen model context',async t=>{
 let resolve!:(r:{status:'aligned';prefix:string})=>void;const result=new Promise<{status:'aligned';prefix:string}>(r=>resolve=r);
 const f=await setup(t,{align:async()=>result},'off');await f.call.text('Почему снег белый?');const id=f.call.diagnosticContext.turnId;
 f.call.playbackCursor({type:'playback_cursor',seq:1,source:{kind:'reply',turnId:id,segmentId:0},playedSamples:12000,sampleRate:24000,reason:'pause'});
 f.call.interrupt('confirmed_speech');await f.call.text('А почему?');resolve({status:'aligned',prefix:'Снег белый'});await setImmediate();
 assert.equal(f.messages.at(-1)?.some(s=>s.includes('Снег белый [Ответ прерван;')),false);
});
