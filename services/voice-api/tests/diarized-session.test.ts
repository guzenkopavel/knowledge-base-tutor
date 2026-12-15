import test from 'node:test';
import assert from 'node:assert/strict';
import {setImmediate as tick} from 'node:timers/promises';
import {CallSession} from '../src/call.ts';
import {readConfig} from '../src/config.ts';
import type {VoiceInputOptions} from '../src/voice-input.ts';
import type {ServerEvent} from '@voice/voice-protocol';

test('background never reaches reply/Jev/history; addressed guests retain their own author',async t=>{
 let input!:VoiceInputOptions,main=0,jev=0;const histories:string[]=[],events:ServerEvent[]=[];
 const call=new CallSession(readConfig({VOICE_ENGINE:'pipecat',STT_PROVIDER:'grok',XAI_API_KEY:'test',LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',TTS_PROVIDER:'grok',GLM_VOICE_OUTPUT:'whole',JEV_MODE:'active'}),e=>events.push(e),()=>{}, {
  voice:async o=>{input=o;return {capabilities:{stableHypothesisV1:true,alignPlaybackV1:false,speakerDiarizationV1:true},sendAudio(){},mute(){},close(){}};},
  llm:{chat:async messages=>{
   if(messages[0].content.startsWith('Ты маршрутизатор')){
    const c=JSON.parse(messages.at(-1)!.content);
    return {role:'assistant',content:c.text.includes('Маша')?'background':c.role==='unknown'?'assistant':'uncertain'};
   }
   main++;histories.push(JSON.stringify(messages));return {role:'assistant',content:'Четыре.'};
  }},
  decision:async()=>{jev++;return {type:'choice',choice:'quiet',confidence:1,cost:0};},
  phrases:{get:()=>undefined},
  speech:async o=>({append(){},finish:async()=>{await o.onAudio({pcm:'AQA=',sampleRate:24000,segmentId:0,text:'Четыре.'});o.onSegmentEnd(0,'Четыре.');},done:Promise.resolve(),close(){}}),
 });
 t.after(()=>call.end('test'));
 await call.start({mode:'voice',sampleRate:24000,speakerRouting:1});
 call.playbackDone(call.diagnosticContext.turnId);assert.equal(input.diarization,true);
 let seq=0;
 async function utterance(id:number,text:string,speakerId:number,confidence=.95,speakers=[speakerId]){
  const b={v:1 as const,callId:'x',audioMs:id*1000,utteranceId:id};
  input.onEvent({...b,seq:++seq,type:'vad',phase:'start'});
  input.onEvent({...b,seq:++seq,type:'transcript',text,stable:true,confidence:null,startMs:id*1000,endMs:id*1000+500});
  input.onEvent({...b,seq:++seq,type:'vad',phase:'stop'});
  input.onEvent({...b,seq:++seq,type:'endpoint',text,reason:'smart_turn',speakerEvidence:{inputEpoch:1,speakers,complete:true,overlap:false,confidence,spans:[{speakerId,startMs:id*1000,endMs:id*1000+500}]}});
  await tick();await tick();
 }
 await utterance(1,'Привет, как дела?',0);
 assert.equal(main,1);assert.equal(jev,1);assert.ok(events.some(e=>e.type==='speaker_state'&&e.primarySpeaker===0));
 assert.ok(events.some(e=>e.type==='transcript'&&e.text==='Привет, как дела?'&&e.speaker==='Основной · S0'&&e.final));
 await utterance(2,'Маша, передай воду',0);
 assert.equal(main,1);assert.equal(jev,1);
 await utterance(3,'Голос, сколько два плюс два?',1);
 assert.equal(main,2);assert.equal(jev,2);assert.match(histories[1],/guest/);assert.match(histories[1],/1:S1/);assert.doesNotMatch(histories[1],/Маша/);
 assert.ok(events.some(e=>e.type==='transcript'&&e.speaker==='Гость · S1'&&e.final));
 await utterance(4,'Стоп, дай мне договорить.',0);
 assert.equal(main,2);assert.equal(jev,2);
 assert.ok(events.some(e=>e.type==='transcript'&&e.text==='Стоп, дай мне договорить.'&&e.speaker==='Основной · S0'&&e.final));
 await utterance(5,'Ты меня слышишь?',0,.038);
 assert.equal(main,3);assert.equal(jev,3);
 assert.ok(events.some(e=>e.type==='transcript'&&e.text==='Ты меня слышишь?'&&e.speaker==='Говорящий не определён'&&e.final));
 const anonymous=JSON.parse(JSON.parse(histories[2]).at(-1).content);
 assert.deepEqual(anonymous,{speaker:null,role:'unknown',text:'Ты меня слышишь?'});
 assert.doesNotMatch(histories[2],/undefined/);
 await utterance(6,'Маша, передай воду',0,.038,[0,1]);
 assert.equal(main,3);assert.equal(jev,3);
 await utterance(7,'Привет, как дела?',0,.258,[0,2]);
 assert.equal(main,4);assert.equal(jev,4);assert.doesNotMatch(histories[3],/Маша|undefined/);
 call.mute(true);assert.ok(events.some(e=>e.type==='speaker_state'&&e.primarySpeaker===undefined));
});
