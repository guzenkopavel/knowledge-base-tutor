import test from 'node:test';
import assert from 'node:assert/strict';
import {SpeakerRouter,type SpeakerEvidence} from '../src/speaker-routing.ts';

const evidence=(speaker=0,epoch=1):SpeakerEvidence=>({inputEpoch:epoch,speakers:[speaker],complete:true,overlap:false,confidence:.95,spans:[{speakerId:speaker,startMs:0,endMs:500}]});
test('first certain speaker becomes primary automatically in each epoch; ambiguous evidence never enrolls',async()=>{
 const r=new SpeakerRouter();
 assert.equal(r.observe({...evidence(),speakers:[0,1]}).role,'unknown');assert.equal(r.primary,undefined);
 assert.equal(r.observe(evidence()).role,'primary');assert.equal(r.primary,0);
 assert.equal(r.observe(evidence(1)).role,'guest');
 assert.equal(r.observe(evidence(0,2)).role,'primary');assert.equal(r.primary,0);
 const other=new SpeakerRouter();assert.equal(other.primary,undefined);
 other.observe({...evidence(),confidence:.3});assert.equal(other.primary,undefined);
 assert.equal(other.observe(evidence(7)).role,'primary');assert.equal(other.primary,7);
 r.enroll();assert.equal(r.observe(evidence(1,2)).role,'primary');assert.equal(r.primary,1);
});
test('addressed guest accepts without another model request; mixed voices require semantic address',async()=>{
 const r=new SpeakerRouter();let calls=0;
 const classify=async()=>{calls++;return 'assistant' as const;};
 assert.equal((await r.route('Голос, скажи, сколько будет два плюс два?',evidence(1),'',classify)).decision,'assistant');
 assert.equal(calls,0);
 assert.equal((await r.route('Voice, explain the API.',evidence(1),'',classify)).decision,'assistant');
 const mixed=await r.route('Голос, привет',{...evidence(),speakers:[0,1]},'',classify);
 assert.equal(mixed.decision,'assistant');assert.equal(mixed.role,'unknown');assert.equal(mixed.speakerId,undefined);
 assert.equal(calls,1);
});
test('primary role alone cannot accept side conversation; contextual guest uses same-speaker context',async()=>{
 const r=new SpeakerRouter();r.enroll();r.observe(evidence());
 let context:any;
 const side=await r.route('Маша, передай воду',evidence(),'Чем помочь?',async c=>{context=c;return 'background';});
 assert.equal(side.decision,'background');assert.equal(context.role,'primary');
 await r.route('Голос, объясни API',evidence(1),'',async()=> 'uncertain');
 await r.route('Да, расскажи',evidence(1),'Рассказать подробнее?',async c=>{context=c;return 'assistant';});
 assert.equal(context.continuation,true);
 await r.route('Да, расскажи',evidence(0),'Рассказать подробнее?',async c=>{context=c;return 'background';});
 assert.equal(context.continuation,false);
});
test('new utterance, mute and end invalidate pending classification; guest errors fail closed',async()=>{
 const r=new SpeakerRouter();let finish!:(v:'assistant')=>void;
 const pending=r.route('Расскажи мне',evidence(),'',()=>new Promise(resolve=>finish=resolve));
 r.reset();finish('assistant');assert.equal((await pending).decision,'uncertain');
 r.observe(evidence());
 assert.equal((await r.route('Непонятно',evidence(1),'',async()=>{throw Error('offline');})).decision,'uncertain');
});
test('third-person mentions are classified; deadlines and continuation TTL are bounded',async()=>{
 let now=0,calls=0;const r=new SpeakerRouter(10,()=>now);
 const side=await r.route('Голос хороший у этой девушки',evidence(),'',async()=>{calls++;return 'background';});
 assert.equal(side.decision,'background');assert.equal(calls,1);
 const timed=await r.route('Объясни пожалуйста',evidence(1),'',()=>new Promise(()=>{}));
 assert.equal(timed.decision,'uncertain');assert.equal(timed.reason,'cancelled_or_timeout');
 await r.route('Голос, скажи привет',evidence(),'',async()=> 'uncertain');
 now=35000;
 await r.route('Да',evidence(),'Подробнее?',async c=>{assert.equal(c.continuation,false);return 'uncertain';});
});

test('ordinary primary speech needs neither enrollment nor wake word; uncertainty never swallows it',async()=>{
 const r=new SpeakerRouter();let context:any;
 const hello=await r.route('Привет, как дела?',evidence(4),'Привет! О чём хочется поговорить?',async c=>{context=c;return 'uncertain';});
 assert.equal(r.primary,4);assert.equal(hello.role,'primary');assert.equal(hello.decision,'assistant');
 assert.equal(hello.reason,'primary_default');assert.match(context.previousAssistant,/Привет/);
 const next=await r.route('Я говорю.',evidence(4),'Слушаю тебя.',async()=> 'uncertain');
 assert.equal(next.decision,'assistant');
 const guest=await r.route('Я говорю.',evidence(8),'Слушаю тебя.',async c=>{assert.equal(c.previousAssistant,'');return 'uncertain';});
 assert.equal(guest.role,'guest');assert.equal(guest.decision,'uncertain');
 const side=await r.route('Маша, передай воду',evidence(4),'',async()=> 'background');assert.equal(side.decision,'background');
});

test('primary classifier failure/timeout preserves conversation, but cancellation cannot trigger fallback',async()=>{
 const r=new SpeakerRouter(10);
 const failed=await r.route('Ты меня слышишь?',evidence(),'',async()=>{throw Error('offline');});
 assert.equal(failed.decision,'assistant');assert.equal(failed.reason,'primary_classifier_unavailable');
 const timed=await r.route('Я говорю',evidence(),'',()=>new Promise(()=>{}));
 assert.equal(timed.decision,'assistant');assert.equal(timed.reason,'primary_classifier_unavailable');
 const pending=r.route('Расскажи мне',evidence(),'',()=>new Promise(()=>{}));
 r.invalidate();assert.equal((await pending).decision,'uncertain');
});

test('live low confidence and mixed labels do not discard addressed text or invent a primary',async()=>{
 const samples=[{...evidence(),confidence:.038},{...evidence(),confidence:null},
  {...evidence(),complete:false},{...evidence(),speakers:[0,1],confidence:0},
  {...evidence(),speakers:[0,2],confidence:.258}, {...evidence(),overlap:true},undefined];
 for(const sample of samples){
  const r=new SpeakerRouter();let calls=0;
  const result=await r.route('Привет, привет, как дела?',sample,'Привет! О чём хочется поговорить?',async c=>{
   calls++;assert.equal(c.role,'unknown');assert.equal(c.continuation,false);assert.match(c.previousAssistant,/Привет/);return 'assistant';
  });
  assert.equal(result.decision,'assistant');assert.equal(result.role,'unknown');assert.equal(result.speakerId,undefined);
  assert.equal(r.primary,undefined);assert.equal(calls,1);
 }
});

test('unknown identity still rejects background, address uncertainty/errors/deadline and cancelled work',async()=>{
 const r=new SpeakerRouter(10),low={...evidence(),confidence:.038};
 assert.equal((await r.route('Маша, передай воду',low,'Чем помочь?',async()=> 'background')).decision,'background');
 assert.equal((await r.route('Ну',low,'',async()=> 'uncertain')).decision,'uncertain');
 assert.equal((await r.route('Ты меня слышишь?',low,'',async()=>{throw Error('offline');})).decision,'uncertain');
 assert.equal((await r.route('Ты меня слышишь?',low,'',()=>new Promise(()=>{}))).decision,'uncertain');
 const pending=r.route('Расскажи мне',low,'',()=>new Promise(()=>{}));r.reset();
 assert.equal((await pending).reason,'stale');assert.equal(r.primary,undefined);
});

test('accepted anonymous turn cannot extend a known guest continuation',async()=>{
 const r=new SpeakerRouter();r.observe(evidence());
 await r.route('Голос, расскажи',evidence(1),'',async()=> 'assistant');
 await r.route('Расскажи ещё',{...evidence(1),confidence:.038},'Что ещё интересно?',async()=> 'assistant');
 await r.route('Да',evidence(1),'Рассказать подробнее?',async c=>{assert.equal(c.continuation,false);return 'uncertain';});
 assert.equal(r.primary,0);
});
