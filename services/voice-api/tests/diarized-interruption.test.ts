import test,{type TestContext} from 'node:test';
import assert from 'node:assert/strict';
import {setImmediate as tick,setTimeout as sleep} from 'node:timers/promises';
import {CallSession} from '../src/call.ts';
import {readConfig} from '../src/config.ts';
import type {VoiceInputOptions} from '../src/voice-input.ts';
import type {ServerEvent} from '@voice/voice-protocol';

async function setup(t:TestContext,decision='assistant'){
 let input!:VoiceInputOptions,main=0;const events:ServerEvent[]=[],signals:AbortSignal[]=[];
 const requests:{text:string;resolve:(decision:string)=>void}[]=[];
 const call=new CallSession(readConfig({VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',XAI_API_KEY:'test',LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',TTS_PROVIDER:'grok',GLM_VOICE_OUTPUT:'whole',JEV_MODE:'off'}),e=>events.push(e),()=>{}, {
  voice:async o=>{input=o;return {capabilities:{stableHypothesisV1:true,alignPlaybackV1:false,speakerDiarizationV1:true},sendAudio(){},mute(){},close(){}};},
  phrases:{get:k=>k==='greeting'?{text:'Привет!',chunks:[{pcm:'AQA=',sampleRate:24000,segmentId:0,text:'Привет!'}]}:undefined},
  llm:{chat:async(messages,_tools,signal)=>{
   if(messages[0].content.startsWith('Ты маршрутизатор')){
    const text=JSON.parse(messages.at(-1)!.content).text;signals.push(signal!);
    return {role:'assistant',content:await new Promise<string>(resolve=>requests.push({text,resolve}))};
   }
   main++;return {role:'assistant',content:'Снег отражает свет. Кристаллы льда рассеивают лучи.'};
  }},
  speech:async o=>({append(){},finish:async()=>{await o.onAudio({pcm:'AQA=',sampleRate:24000,segmentId:0,text:'Снег отражает свет.'});o.onSegmentEnd(0,'Снег отражает свет.');},done:Promise.resolve(),close(){}}),
 });
 t.after(()=>call.end('test'));
 await call.start({mode:'voice',sampleRate:24000,speakerRouting:1,greeting:'Привет!'});
 call.playbackDone(call.diagnosticContext.turnId);await call.text('Расскажи о снеге');
 const output=call.diagnosticContext.turnId;events.length=0;
 const b={v:1 as const,callId:input.callId,seq:1,audioMs:2000,utteranceId:1};
 const transcript=(text:string,stable=false,utteranceId=1)=>input.onEvent({...b,utteranceId,type:'transcript',text,stable,confidence:null,startMs:800,endMs:1800});
 const hypothesis=(text:string,full=true,prefix=text)=>input.onHypothesis?.({...b,v:2,type:'hypothesis',inputEpoch:1,revision:1,text,full,stablePrefix:prefix,startMs:800,endMs:1800});
 const final=(text:string,utteranceId=1)=>input.onEvent({...b,utteranceId,type:'endpoint',text,reason:'smart_turn',speakerEvidence:{inputEpoch:1,speakers:[0],complete:true,overlap:false,confidence:.038,spans:[{speakerId:0,startMs:800,endMs:1800}]}});
 const flush=async()=>{await tick();await tick();};
 const settle=async(index=0,result=decision)=>{requests[index].resolve(result);await flush();};
 return {call,input,events,requests,signals,output,b,transcript,hypothesis,final,settle,flush,main:()=>main};
}

test('live trace: full stable Grok words interrupt before VAD or endpoint, final submits once',async t=>{
 const f=await setup(t);f.transcript('Нет, ты меня слышишь?');
 assert.ok(f.events.some(e=>e.type==='playback_control'&&e.action==='pause'));
 f.hypothesis('Нет, ты меня слышишь?',true,'нет ты');await f.flush();assert.equal(f.requests.length,0);
 f.hypothesis('Нет, ты меня слышишь?');await f.flush();assert.equal(f.requests.length,1);
 await f.settle();
 assert.ok(f.events.some(e=>e.type==='interrupt'&&e.turnId!==f.output));
 assert.equal(f.main(),1);assert.equal(f.events.some(e=>e.type==='transcript'&&e.role==='user'&&e.final),false);
 f.hypothesis('Нет, ты меня слышишь?');await f.flush();assert.equal(f.requests.length,1);
 f.final('Нет, ты меня слышишь?');await f.flush();await f.settle(1);
 assert.equal(f.main(),2);
 assert.equal(f.events.filter(e=>e.type==='transcript'&&e.role==='user'&&e.final).length,1);
 f.final('Нет, ты меня слышишь?');await f.flush();if(f.requests[2])await f.settle(2);
 assert.equal(f.main(),2);
});

test('background and listener acknowledgements cannot cancel a diarized reply',async t=>{
 const f=await setup(t,'background');f.transcript('Маша, передай воду');f.hypothesis('Маша, передай воду');await f.flush();
 assert.equal(f.requests.length,1);await f.settle();
 assert.ok(f.events.some(e=>e.type==='playback_control'&&e.action==='resume'),'a definite background verdict releases playback before endpoint');
 assert.equal(f.events.some(e=>e.type==='interrupt'),false);assert.equal(f.main(),1);
 f.final('Маша, передай воду');await f.flush();await f.settle(1);
 assert.ok(f.events.some(e=>e.type==='playback_control'&&e.action==='resume'));
 assert.equal(f.events.some(e=>e.type==='interrupt'),false);assert.equal(f.main(),1);
 f.input.onHypothesis?.({...f.b,v:2,type:'hypothesis',inputEpoch:1,utteranceId:2,revision:1,text:'Угу',full:true,stablePrefix:'Угу',startMs:2000,endMs:2300});await f.flush();
 assert.equal(f.requests.length,2);
});

test('uncertain addressee cannot authorize an early interruption or a final turn',async t=>{
 const f=await setup(t,'uncertain');f.transcript('А, ну ладно');f.hypothesis('А, ну ладно');await f.flush();
 await f.settle();
 assert.equal(f.events.some(e=>e.type==='interrupt'),false);
 f.final('А, ну ладно');await f.flush();await f.settle(1);
 assert.ok(f.events.some(e=>e.type==='playback_control'&&e.action==='resume'));
 assert.equal(f.events.some(e=>e.type==='interrupt'),false);assert.equal(f.main(),1);
});

test('CallSession keeps paused PCM and a late endpoint while its final addressee is pending',async t=>{
 const start=Date.now();let now=start;t.mock.method(Date,'now',()=>now);
 const f=await setup(t);
 f.input.onEvent({...f.b,type:'vad',phase:'start'});
 now=start+200;f.transcript('Стой, подожди, я не закончил');
 assert.ok(f.events.some(e=>e.type==='playback_control'&&e.action==='pause'));
 now=start+1000;f.input.onEvent({...f.b,type:'vad',phase:'stop'});
 now=start+6900;f.final('Стой, подожди, я не закончил');await f.flush();
 assert.equal(f.requests.length,1);
 now=start+8400;await sleep(70); // Let the real policy interval cross the STT expiry.
 assert.equal(f.events.some(e=>e.type==='playback_control'&&e.action==='resume'),false);
 await f.settle();
 assert.equal(f.events.filter(e=>e.type==='transcript'&&e.role==='user'&&e.final).length,1);
 assert.ok(f.events.some(e=>e.type==='interrupt'));
 assert.equal(f.main(),2);
});

for(const invalidate of ['mute','end','new_output','correction','new_input'] as const){
 test(`pending addressed interruption cannot affect ${invalidate}`,async t=>{
  const f=await setup(t);f.transcript('Ты меня слышишь?');f.hypothesis('Ты меня слышишь?');await f.flush();
  assert.equal(f.requests.length,1);
  if(invalidate==='mute')f.call.mute(true);
  if(invalidate==='end')f.call.end('test');
  if(invalidate==='new_output')await f.call.text('Другой вопрос');
  if(invalidate==='correction')f.hypothesis('Маша, ты меня слышишь?',false,'');
  if(invalidate==='new_input')f.input.onEvent({...f.b,utteranceId:2,type:'vad',phase:'start'});
  const at=f.events.length;await f.settle();
  assert.equal(f.events.slice(at).some(e=>e.type==='interrupt'),false);
 });
}

test('corrected addressed speech pauses again after background without a second early request',async t=>{
 const f=await setup(t,'background');f.transcript('Маша, передай воду');f.hypothesis('Маша, передай воду');await f.flush();await f.settle();
 const at=f.events.length;
 f.transcript('Нет, Голос, подожди, я к тебе');f.hypothesis('Нет, Голос, подожди, я к тебе');await f.flush();
 assert.ok(f.events.slice(at).some(e=>e.type==='playback_control'&&e.action==='pause'));
 assert.equal(f.requests.length,1);assert.equal(f.main(),1);
 f.final('Нет, Голос, подожди, я к тебе');await f.flush();await f.settle(1,'assistant');
 assert.equal(f.events.filter(e=>e.type==='transcript'&&e.role==='user'&&e.final).length,1);
 assert.equal(f.main(),2);
});

for(const continuation of ['corrected_words','appended_words','new_vad'] as const){
 test(`pending early background cannot resume after ${continuation}`,async t=>{
  const f=await setup(t,'background');f.transcript('Маша, передай воду');f.hypothesis('Маша, передай воду');await f.flush();
  if(continuation==='new_vad')f.input.onEvent({...f.b,type:'vad',phase:'start'});
  else f.transcript(continuation==='corrected_words'?'Нет, Голос, подожди':'Маша, передай воду. Голос, подожди');
  const at=f.events.length;await f.settle();
  assert.equal(f.events.slice(at).some(e=>e.type==='playback_control'&&e.action==='resume'),false);
  assert.equal(f.events.some(e=>e.type==='interrupt'),false);assert.equal(f.main(),1);
  f.hypothesis('Нет, Голос, подожди');await f.flush();assert.equal(f.requests.length,1);
 });
}

test('speaker enrollment releases its cancelled final-address wait and the next turn still works',async t=>{
 const f=await setup(t);f.transcript('Ты меня слышишь?');f.final('Ты меня слышишь?');await f.flush();
 assert.equal(f.requests.length,1);
 f.call.enrollSpeaker();await f.flush();
 assert.equal(f.signals[0].aborted,true);
 assert.ok(f.events.some(e=>e.type==='playback_control'&&e.action==='resume'));
 assert.equal(f.main(),1);await f.settle();assert.equal(f.main(),1);
 f.transcript('Расскажи о снеге',true,2);f.final('Расскажи о снеге',2);await f.flush();await f.settle(1);
 assert.equal(f.events.filter(e=>e.type==='transcript'&&e.role==='user'&&e.final).length,1);
 assert.equal(f.main(),2);
});

test('old final-address cleanup cannot release a newer request for the same turn',async t=>{
 const f=await setup(t);f.transcript('Ты меня слышишь?');f.final('Ты меня слышишь?');await f.flush();
 f.final('Ты меня слышишь?');await f.flush();
 assert.equal(f.requests.length,2);
 assert.equal(f.events.some(e=>e.type==='playback_control'&&e.action==='resume'),false);
 await f.settle(1);assert.equal(f.main(),2);
});

test('old final-address cleanup cannot release a continued acoustic burst',async t=>{
 const f=await setup(t);f.transcript('Я ещё не закончил');f.final('Я ещё не закончил');await f.flush();
 f.input.onEvent({...f.b,type:'vad',phase:'start'});await f.flush();
 assert.equal(f.signals[0].aborted,true);
 assert.equal(f.events.some(e=>e.type==='playback_control'&&e.action==='resume'),false);
 f.final('Я ещё не закончил говорить');await f.flush();await f.settle(1);
 assert.equal(f.main(),2);
});
