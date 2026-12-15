import test from 'node:test';
import assert from 'node:assert/strict';
import {setImmediate} from 'node:timers/promises';
import {ConversationPolicy} from '../src/conversation-policy.ts';
import {PlaybackWindow} from '../src/playback-window.ts';

const idle={turnId:1,output:'idle' as const,replyHasQuestion:false,muted:false};
const base={v:1 as const,callId:'local',seq:1,audioMs:500,utteranceId:1};
const policy=()=>new ConversationPolicy({finalTimeoutMs:6000,vadPauseMs:180,requireSpokenInterruption:true});
const next={...base,utteranceId:2,audioMs:1100};
function prefix(text:string){
 const p=policy();
 p.step({...base,type:'vad',phase:'start'},idle,0);
 p.step({...base,type:'vad',phase:'stop'},idle,500);
 p.step({...base,type:'endpoint',text,reason:'smart_turn'},idle,600);
 p.step({...next,type:'vad',phase:'start'},idle,1100);
 p.step({...next,type:'vad',phase:'stop',audioMs:1600},idle,1600);
 return p;
}
for(const text of ['Здравствуйте','Хочу поехать в'])for(const delay of [1199,1201,1999,2001,2200,5999]){
 test('continuation retains '+text+' until final at +'+delay,()=>{
  const p=prefix(text);
  assert.deepEqual(p.step({type:'tick'},idle,1600+delay),[]);
  const end={...next,type:'endpoint' as const,text:'Казань',reason:'smart_turn' as const};
  assert.deepEqual(p.step(end,idle,1600+delay),[{type:'submit',text:text+' Казань',utteranceId:2}]);
  assert.deepEqual(p.step(end,idle,1601+delay),[]);
 });
}
test('missing continuation resolves once',()=>{
 const p=prefix('Хочу поехать в');
 assert.deepEqual(p.step({type:'tick'},idle,7600),[{type:'say',kind:'clarify'}]);
 assert.deepEqual(p.step({type:'tick'},idle,7700),[]);
 assert.deepEqual(p.step({...next,type:'endpoint',text:'Казань',reason:'smart_turn'},idle,7800),[]);
});
test('quiet wait without VAD must not be resumed after acoustic confirmation',()=>{
 const p=policy(),c={...idle,output:'speaking' as const};
 p.step({...base,type:'transcript',text:'Wait',stable:true,confidence:null,startMs:50,endMs:400},c,0);
 assert.deepEqual(p.step({...base,type:'endpoint',reason:'smart_turn',text:'Wait'},c,400).map(x=>x.type),['cancel','submit']);
 assert.deepEqual(p.step({type:'tick'},c,800),[]);
});
test('stalled player cannot hold the writer indefinitely',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const ctl=new AbortController();
 let packets=0;
 const flow=new PlaybackWindow(ctl.signal,()=>packets++);
 const pending=flow.write({pcm:Buffer.alloc(48000*6).toString('base64'),sampleRate:24000,segmentId:0,text:'test'});
 const result=pending.catch(e=>e.name);
 await setImmediate();
 assert.equal(packets,50);
 t.mock.timers.tick(2500);flow.progress(0);flow.progress(6000);t.mock.timers.tick(501);
 await setImmediate();
 const state=await Promise.race([result,Promise.resolve('blocked')]);ctl.abort();
 assert.equal(state,'PlaybackTimeout');
});

import {StartupAudio} from '../src/startup-audio.ts';
import {speechText} from '../src/speech.ts';
import {speechQueue} from '../src/providers/speech-queue.ts';
test('cold client retains 1.5 seconds, paces in order and drops muted startup frames',t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const sent:number[]=[];let errors=0;
 const queue=new StartupAudio(24000,()=>errors++);
 for(let n=0;n<15;n++)queue.push(Buffer.alloc(4800),n*2400);
 queue.attach((_,sample)=>sent.push(sample!));assert.deepEqual(sent,[0]);
 t.mock.timers.tick(85);assert.deepEqual(sent,[0,2400]);
 queue.push(Buffer.alloc(4800),36000);
 queue.clear();t.mock.timers.tick(5000);assert.equal(sent.length,2);
 const cold=new StartupAudio(24000,()=>errors++);
 cold.push(Buffer.alloc(72000),0);assert.equal(errors,0);
 cold.push(Buffer.alloc(2),36000);assert.equal(errors,1);
 cold.attach(()=>assert.fail('stale samples'));
});
test('a late final and an empty continuation cannot submit the prefix twice',()=>{
 const p=prefix('Здравствуйте');
 p.step({...next,type:'empty_turn'},idle,1700);
 assert.deepEqual(p.step({type:'tick'},idle,8000),[{type:'submit',text:'Здравствуйте',utteranceId:1}]);
 assert.deepEqual(p.step({type:'tick'},idle,10000),[]);
});
test('a watch dog without acoustic confirmation cannot start a response',()=>{
 const p=policy(),c={...idle,output:'speaking' as const};
 p.step({...base,type:'transcript',text:'I was thinking',stable:true,confidence:null,startMs:50,endMs:400},c,0);
 assert.deepEqual(p.step({...base,type:'endpoint',reason:'watchdog',text:'I was thinking'},c,400).map(x=>x.type),['resume']);
});
test('local time follows each clause and ambiguous numbers remain unchanged',()=>{
 assert.equal(speechText('Meet at 10:30, а потом в 11:15.'),'Meet at 10:30, а потом в одиннадцать часов пятнадцать минут.');
 assert.equal(speechText('10:30'),'10:30');
});
test('one last packet still has a deadline, pause has its own non-renewable deadline',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const packet={pcm:Buffer.alloc(4800).toString('base64'),sampleRate:24000,segmentId:0,text:'test'};
 for(const paused of [true,false]){
  let expired=0;
  const flow=new PlaybackWindow(new AbortController().signal,()=>{},()=>expired++);
  await flow.write(packet);flow.finish();
  if(paused){flow.pause(true);t.mock.timers.tick(12000);flow.pause(true);}
  else flow.progress(100);
  t.mock.timers.tick(2999);assert.equal(expired,0);t.mock.timers.tick(2);assert.equal(expired,1);
 }
});
for(const buffered of [false,true])test('second caller can use the slot before a six-second response drains, buffering='+buffered,async()=>{
 const ctl=new AbortController(),events:string[]=[];
 const player=new PlaybackWindow(ctl.signal,()=>{});
 const options={signal:ctl.signal,quota:{group:'demo-'+buffered},onAudio:async(chunk:Parameters<PlaybackWindow['write']>[0])=>{await player.write(chunk);}};
 const first=speechQueue(options,async(text,segmentId,_signal,write)=>{
  for(let n=0;n<6;n++)await write({pcm:Buffer.alloc(48000).toString('base64'),text,sampleRate:24000,segmentId});
 },false,0,buffered?()=>events.push('end'):undefined);
 first.append('first');const finished=first.finish();await setImmediate();
 const second=speechQueue(options,async()=>{events.push('next');});
 second.append('second');const nextCall=second.finish();await setImmediate();
 assert.deepEqual(events,buffered?['next']:[]);
 player.progress(1000);await Promise.all([finished,nextCall]);
 assert.deepEqual(events,buffered?['next','end']:['next']);ctl.abort();
});

import {CallSession} from '../src/call.ts';
import {readConfig} from '../src/config.ts';
import type {VoiceInputOptions} from '../src/voice-input.ts';
for(const word of ['угу','yeah'])for(const heard of [true,false]){
 test('reply question frozen at first words '+word+' heard='+heard,async t=>{
  let worker!:VoiceInputOptions,count=0;
  const call=new CallSession(readConfig({VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',XAI_API_KEY:'test',LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',TTS_PROVIDER:'mistral',MISTRAL_API_KEY:'test',MISTRAL_TTS_VOICE:'voice_3132',GLM_VOICE_OUTPUT:'whole',JEV_MODE:'off'}),()=>{},()=>{},{
   voice:async o=>{worker=o;return {sendAudio(){},mute(){},close(){}};},
   phrases:{get:()=>undefined},
   llm:{chat:async()=>{count++;return {role:'assistant',content:'Ответ.'};}},
   speech:async o=>({append(){},finish:async()=>{
    for(const [segmentId,text] of ['Сначала история.','Рассказать дальше?'].entries()){
     await o.onAudio({pcm:'AQA=',sampleRate:24000,segmentId,text});o.onSegmentEnd(segmentId,text);
    }
   },done:Promise.resolve(),close(){}}),
  });
  t.after(()=>call.end('test'));
  await call.start({mode:'voice',sampleRate:24000,greeting:'Сначала история. Рассказать дальше?'});
  const id=call.diagnosticContext.turnId;
  call.played(id,0);if(heard)call.played(id,1);
  worker.onEvent({...base,type:'vad',phase:'start'});
  worker.onEvent({...base,type:'transcript',stable:true,text:word,confidence:null,startMs:500,endMs:650,audioMs:655});
  call.played(id,1);
  worker.onEvent({...base,type:'vad',phase:'stop',audioMs:700});
  worker.onEvent({...base,type:'endpoint',reason:'smart_turn',text:word,audioMs:2200});
  await setImmediate();assert.equal(count,heard?1:0);
 });
}
