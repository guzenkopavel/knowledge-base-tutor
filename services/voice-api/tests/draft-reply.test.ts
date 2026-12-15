import test from 'node:test';import assert from 'node:assert/strict';import {setImmediate} from 'node:timers/promises';
import {DraftReplies,DraftSlot} from '../src/draft-reply.ts';
import type {VoiceDelivery} from '../src/voice-delivery.ts';
function deferred<T>(){let resolve!:(x:T)=>void;const promise=new Promise<T>(r=>resolve=r);return {promise,resolve};}
const answer={role:'assistant',content:'Снег белый. Кристаллы отражают свет.'};
const neutral:VoiceDelivery={tone:'neutral',status:'selected'};

test('one speculative stream is silent before commit, then drained exactly once and continued',async()=>{
 const slot=new DraftSlot(),manager=new DraftReplies(slot);const end=deferred<typeof answer>();let emit!:(s:string)=>void;
 manager.prepare('1','Не запускай 15 серверов','context',{reply:async(_s,f)=>{emit=f;return end.promise;}});
 await setImmediate();emit('Снег белый.');
 const seen:string[]=[];assert.equal(slot.busy,true);
 const {draft}=manager.take('1','Не запускай 15 серверов.','context');assert.ok(draft);
 const done=draft.promote(x=>seen.push(x),new AbortController().signal);
 assert.deepEqual(seen,['Снег белый.']);emit('Кристаллы отражают свет.');end.resolve(answer);await done;
 assert.deepEqual(seen,['Снег белый.','Кристаллы отражают свет.']);
 await setImmediate();assert.equal(slot.busy,false);manager.clear();
});

for(const [input,context] of [['Запускай 15 серверов','context'],['Не запускай 50 серверов','context'],['Не запускай 15 серверов','new voice']])test('final/context mismatch discards without model output: '+input+' '+context,async()=>{
 const slot=new DraftSlot(),manager=new DraftReplies(slot);const end=deferred<typeof answer>();let signal!:AbortSignal;let calls=0;
 manager.prepare('1','Не запускай 15 серверов','context',{reply:async(s,emit)=>{calls++;signal=s;emit('Да.');return end.promise;}});
 await setImmediate();const taken=manager.take('1',input,context);assert.equal(taken.draft,undefined);assert.equal(Number.isInteger(taken.remainingMs),true);assert.equal(signal.aborted,true);
 manager.prepare('1',input,context,{reply:async()=>{calls++;return answer;}});assert.equal(calls,1,'one attempt per acoustic utterance');
 assert.equal(slot.busy,true,'an aborted but unsettled transport still owns the global slot');
 end.resolve(answer);await setImmediate();assert.equal(slot.busy,false);manager.clear();
});

test('cancel, text overflow and TTL do not free native/transport work prematurely',async t=>{
 t.mock.timers.enable({apis:['setTimeout']});
 const slot=new DraftSlot(),a=new DraftReplies(slot),b=new DraftReplies(slot);const end=deferred<typeof answer>();let signal!:AbortSignal;
 a.prepare('a','Текст','ctx',{reply:async(s,emit)=>{signal=s;emit('очень '.repeat(100));return end.promise;}});
 await setImmediate();assert.equal(signal.aborted,true);assert.equal(a.take('a','Текст','ctx').draft,undefined);
 let second=0;b.prepare('b','Текст','ctx',{reply:async()=>{second++;return answer;}});assert.equal(second,0);
 // The rejected callback already settled the first operation; no queued work is created.
 await setImmediate();
 const late=deferred<typeof answer>();
 b.prepare('c','Долго','ctx',{reply:async(s)=>{signal=s;return late.promise;}});await setImmediate();
 t.mock.timers.tick(6000);assert.equal(signal.aborted,true);assert.equal(b.take('c','Долго','ctx').draft,undefined);
 late.resolve(answer);end.resolve(answer);a.clear();b.clear();
});

test('cached PCM needs exact post-filter text and delivery, and never waits at promotion',async()=>{
 for(const [text,tone,used,compatible] of [['Снег белый.','neutral',true],['Снег белый.','neutral',false,false],['Белый.','neutral',false],['Снег белый.','warm',false]] as const){
  const m=new DraftReplies(new DraftSlot());
  m.prepare('a','Снег','ctx',{reply:async(_s,emit)=>{emit('Снег белый.',neutral);return answer;},audio:async text=>[{pcm:'AQA=',sampleRate:24000,segmentId:0,text}]});
  await setImmediate();const {draft}=m.take('a','Снег','ctx');assert.ok(draft);
  await draft.promote(()=>{},new AbortController().signal);assert.equal(Boolean(draft.takeAudio(text,tone,undefined,compatible)),used);m.clear();
 }
});
test('turn cancellation still aborts speculative audio after its text stream finished',async()=>{
 const slot=new DraftSlot(),m=new DraftReplies(slot),audioEnd=deferred<[]>();let audioSignal!:AbortSignal;
 m.prepare('a','Снег','ctx',{reply:async(_s,emit)=>{emit('Снег белый.',neutral);return answer;},audio:async(_text,_tone,signal)=>{audioSignal=signal;return audioEnd.promise;}});
 await setImmediate();const {draft}=m.take('a','Снег','ctx');assert.ok(draft);
 const turn=new AbortController();await draft.promote(()=>{},turn.signal);turn.abort();
 assert.equal(audioSignal.aborted,true);assert.equal(slot.busy,true);
 audioEnd.resolve([]);await setImmediate();assert.equal(slot.busy,false);m.clear();
});


test('speculative PCM cannot be reused under a different pace',async()=>{
 for(const requested of ['fast','normal'] as const){
  const m=new DraftReplies(new DraftSlot());let seenPace:unknown;
  m.prepare('a','Снег','ctx',{reply:async(_s,emit)=>{emit('Снег белый.',{...neutral,pace:'fast'});return answer;},
   audio:async(text,_tone,_signal,pace)=>{seenPace=pace;return [{pcm:'AQA=',sampleRate:24000,segmentId:0,text}];}});
  await setImmediate();const {draft}=m.take('a','Снег','ctx');assert.ok(draft);
  await draft.promote(()=>{},new AbortController().signal);
  assert.equal(seenPace,'fast');assert.equal(Boolean(draft.takeAudio('Снег белый.','neutral',requested)),requested==='fast');m.clear();
 }
});

for(const result of ['cancel','done'])test('a minute of continued speech is not draft work after '+result,async()=>{
 let time=0,calls=0;
 const work:number[]=[],slot=new DraftSlot();
 const manager=new DraftReplies(slot,(event,d)=>{if(event==='draft.work')work.push(Number(d?.durationMs));},()=>time);
 const end=deferred<typeof answer>();
 const prepare=()=>manager.prepare('1:5','Начни','c',{reply:async()=>{calls++;return end.promise;}});
 prepare();await setImmediate();time=340;
 if(result==='cancel')manager.invalidate('continued');
 else {end.resolve(answer);await setImmediate();}
 time+=60000;prepare();
 const {draft,remainingMs}=manager.take('1:5','Я ещё не закончил','c');
 assert.equal(draft,undefined);assert.equal(remainingMs,29660);
 end.resolve(answer);await setImmediate();
 assert.deepEqual(work,[340]);assert.equal(calls,1);assert.equal(slot.busy,false);
});
