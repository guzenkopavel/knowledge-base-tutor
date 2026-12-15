import test from 'node:test';
import assert from 'node:assert/strict';
import {VoiceExpressions,seriousSituation} from '../src/voice-expression.ts';
import {createVoiceBehavior} from '../src/voice-behavior.ts';
import type {RecordedPhrase} from '../src/reaction-pack.ts';
const profile=(allow=true)=>createVoiceBehavior({instructions:'Calm companion.',behavior:{version:1,allowedReactions:allow?['acknowledge','thinking','laugh','sigh']:[]},voice:{provider:'grok',model:'grok-voice-tts',voice:'carina',language:'auto'}});
const clip=(id='laugh',family='laugh',intent='short_laugh'):RecordedPhrase=>({id,text:'A sound',when:'Fits the context',family:family as any,intent:intent as any,register:'neutral',language:'multilingual',purpose:'either',recording:{provider:'grok',model:'grok-voice-tts',voice:'carina',language:'auto',parametersHash:'a'.repeat(64),sourceHash:'b'.repeat(64),recipe:{id:'grok.chuckle',version:1},file:'a'.repeat(64)+'.wav',sha256:'c'.repeat(64),durationMs:1000,sampleRate:24000,status:'approved',source:'test human receipt',reviewer:'test',reviewedAt:'2026-12-07T00:00:00Z'}});
const audio={pcm:Buffer.alloc(48000).toString('base64'),sampleRate:24000,segmentId:0,text:'sound'};
test('listener slot binds to the accepted turn without opening another action; confirmations are idempotent',()=>{
 let now=0;const c=new VoiceExpressions('call',profile(),()=>now),s=c.input(0,7),a=c.propose(s,clip(),audio,'listener')!;
 assert.ok(a);assert.ok(c.dispatch(a));assert.equal(c.snapshot().reactions.length,0,'dispatch is not heard');
 c.confirm(a,'partial');c.confirm(a,'partial');const bound=c.bind(s,11);assert.equal(bound,s);
 assert.equal(c.propose(s,clip('other'),audio,'glm'),undefined);c.confirm(a,'finished');
 assert.equal(c.snapshot().reactions.length,1);assert.equal(c.snapshot().reactions[0].degree,'finished');assert.equal(c.snapshot().reactions[0].turnId,11);
});
test('ready main PCM wins even after proposal/admission, with no heard count and no retry reopening',()=>{
 const c=new VoiceExpressions('call',profile()),s=c.bind(c.input(0,1),1),a=c.propose(s,clip(),audio,'jev')!;
 assert.ok(c.admit(a));c.mainReady(s);assert.equal(c.dispatch(a),false);assert.equal(a.state,'canceled');
 assert.equal(c.snapshot().reactions.length,0);assert.equal(c.propose(s,clip('new'),audio,'glm'),undefined);
});
test('cancel before dispatch is unheard; partial playback consumes cooldown across a new action and call isolation',()=>{
 let now=0;const p=profile(),c=new VoiceExpressions('a',p,()=>now),other=new VoiceExpressions('b',p,()=>now);
 const first=c.bind(c.input(0,1),1),aborted=c.propose(first,clip(),audio,'jev')!;c.cancel(first);assert.equal(c.dispatch(aborted),false);c.confirm(aborted,'partial');assert.equal(c.snapshot().reactions.length,0);
 const second=c.bind(c.input(0,2),2),heard=c.propose(second,clip(),audio,'glm')!;assert.ok(c.dispatch(heard));c.confirm(heard,'partial');c.cancel(second);
 const third=c.bind(c.input(0,3),3);
 assert.equal(c.unavailableReason(third,[clip('another')]),'time_gap');
 now=9000;
 assert.equal(c.unavailableReason(third,[clip('another')]),'family_cooldown');
 assert.equal(c.unavailableReason(third,[clip()]),'clip_cooldown');
 assert.equal(c.unavailableReason(third,[]),'no_match');
 assert.equal(c.propose(third,clip('different-laugh'),audio,'jev'),undefined,'shared laugh family cooldown');
 assert.ok(other.propose(other.bind(other.input(0,1),1),clip(),audio,'jev'));
 for(let i=4;i<=8;i++)c.bind(c.input(0,i),i);
 assert.ok(c.propose(c.bind(c.input(0,9),9),clip(),audio,'jev'),'five full accepted turns have passed');
});
test('role, revision, seriousness, duration and confirmed main delivery are independent from requested intent',()=>{
 const p=profile(false),c=new VoiceExpressions('a',p),s=c.bind(c.input(0,1),1);
 assert.equal(c.propose(s,clip(),audio,'jev'),undefined);
 const allowed=new VoiceExpressions('b',profile()),slot=allowed.bind(allowed.input(0,1),1);
 allowed.setTone(slot,'empathetic');assert.equal(allowed.propose(slot,clip(),audio,'glm'),undefined);
 assert.equal(allowed.propose(slot,clip('hum','acknowledge','hum'),{...audio,pcm:Buffer.alloc(96000).toString('base64')},'jev'),undefined);
 const main={requested:'amused' as const,allowed:'amused' as const,applied:'ordinary',reason:'unsupported' as const};
 allowed.confirmMain(1,main,'partial');assert.equal(allowed.snapshot().main?.applied,'ordinary');assert.equal(allowed.snapshot().main?.degree,'partial');
 const a=allowed.propose(slot,clip('ok','thinking','verbal'),audio,'jev')!;assert.ok(a);a.behaviorRevision='stale';assert.equal(allowed.dispatch(a),false);
});
test('asset availability/approval is separate from native generation and rate counters use heard facts',()=>{
 let now=0;const c=new VoiceExpressions('a',profile(),()=>now),s=c.bind(c.input(0,1),1);
 const unapproved={...clip(),recording:{...clip().recording!,status:'candidate' as const}};
 assert.equal(c.propose(s,unapproved,audio,'jev'),undefined);
 const a=c.propose(s,clip('one','acknowledge','verbal'),audio,'jev')!;assert.ok(c.dispatch(a));c.confirm(a,'finished');
 now=7000;const next=c.bind(c.input(0,2),2);assert.equal(c.propose(next,clip('two','thinking','verbal'),audio,'glm'),undefined);
 now=8000;assert.ok(c.propose(next,clip('two','thinking','verbal'),audio,'glm'));
});

test('no more than two heard inserts in three accepted turns, including different families',()=>{
 let now=0;const c=new VoiceExpressions('a',profile(),()=>now);
 for(const [turn,family] of [[1,'acknowledge'],[2,'thinking']] as const){
  const slot=c.bind(c.input(0,turn),turn),action=c.propose(slot,clip('c'+turn,family,'verbal'),audio,'jev')!;
  assert.ok(c.dispatch(action));c.confirm(action,'finished');now+=9000;
 }
 assert.equal(c.propose(c.bind(c.input(0,3),3),clip('c3','sigh','sigh'),audio,'glm'),undefined);
 assert.ok(c.propose(c.bind(c.input(0,4),4),clip('c4','sigh','sigh'),audio,'glm'));
});

test('a listener reaction keeps its cooldown when another delayed turn is accepted before its own turn',()=>{
 let now=0;const c=new VoiceExpressions('a',profile(),()=>now),listening=c.input(0,2);
 const action=c.propose(listening,clip('heard','acknowledge','hum'),audio,'listener')!;
 assert.ok(c.dispatch(action));c.confirm(action,'partial');
 c.bind(c.input(0,1),10);c.bind(listening,11);
 now=9000;c.bind(c.input(0,3),12);
 const fourth=c.bind(c.input(0,4),13);
 assert.equal(c.propose(fourth,clip('different','acknowledge','hum'),audio,'jev'),undefined,'two full accepted turns must separate this family');
 assert.equal(c.snapshot().reactions[0].ordinal,2);
});

test('explicit requests to wait or finish speaking suppress optional reactions in Russian and English',()=>{
 for(const text of ['Стой, подожди. Я ещё не договорил.','Дослушай, пожалуйста.','Wait, let me finish.'])assert.equal(seriousSituation.test(text),true,text);
 for(const text of ['Стойка для микрофона сломалась.','The waiter told a funny story.'])assert.equal(seriousSituation.test(text),false,text);
});

test('responsive acknowledgements skip one intervening turn but preserve time and clip limits',()=>{
 for(const pilot of [false,true]){
   let now=0;
   const c=new VoiceExpressions('a',profile(),()=>now,pilot);
   const one=clip('one','acknowledge','verbal'),two=clip('two','acknowledge','verbal');
   const a=c.propose(c.bind(c.input(1,1),1),one,audio,'jev')!;
   assert.ok(c.dispatch(a));c.confirm(a,'finished');
   assert.equal(c.promptFacts().reactions[0].clipId,'one');
   assert.ok(!JSON.stringify(c.promptFacts()).includes(a.id));
   assert.equal(c.snapshot().reactions[0].actionId,a.id);
   now=8000;
   assert.equal(c.unavailableReason(c.bind(c.input(1,2),2),[two]),'family_cooldown');
   const third=c.bind(c.input(1,3),3);
   assert.equal(c.unavailableReason(third,[one]),'clip_cooldown');
   assert.equal(c.candidates(third,[two]).length,pilot?1:0);
   if(pilot){
     const b=c.propose(third,two,audio,'jev')!;assert.ok(c.dispatch(b));c.confirm(b,'partial');
     c.bind(c.input(1,4),4);now+=7999;
     assert.equal(c.unavailableReason(c.bind(c.input(1,5),5),[clip('next','acknowledge','verbal')]),'time_gap');
   }
 }
});
