import test from 'node:test';
import assert from 'node:assert/strict';
import {ConversationPolicy,type PolicyContext} from '../src/conversation-policy.ts';

const pending:PolicyContext={addressPending:true,turnId:3,output:'speaking',replyHasQuestion:true,muted:false};
const accepted={...pending,addressPending:false};
const b={v:1 as const,callId:'recovery',seq:1,utteranceId:3};
const vad=(phase:'start'|'stop',audioMs:number)=>({...b,type:'vad' as const,phase,audioMs});
const words=(text:string,audioMs:number,stable=false)=>({...b,type:'transcript' as const,text,audioMs,stable,confidence:null,startMs:Math.max(0,audioMs-1500),endMs:audioMs-100});
const endpoint=(text:string)=>({...b,type:'endpoint' as const,text,audioMs:22880,reason:'smart_turn' as const});

test('reported call: never resume the old tail during words, hesitation, or continuation',()=>{
 const p=new ConversationPolicy();
 p.step(vad('start',15660),pending,15619);
 assert.deepEqual(p.step({type:'tick'},pending,15808),[{type:'pause',turnId:3}]);
 p.step(words('Стой, подожди.',16380),pending,16339);
 assert.deepEqual(p.step({type:'tick'},pending,16820),[],'1200 ms is not a false interruption verdict');
 p.step(words('Стой, подожди, как у тя, э.',17400),pending,17377);
 p.step(vad('stop',17460),pending,17422);
 assert.deepEqual(p.step({type:'tick'},pending,18122),[],'a gap with words still belongs to the user');
 p.step(words('Стой, подожди, как у тя, э.',18280,true),pending,18245);
 assert.deepEqual(p.step({type:'tick'},pending,19000),[],'uncertain preview does not declare a finished turn');
 p.step(vad('start',19500),pending,19457);
 p.step(vad('stop',19880),pending,19846);
 p.step(words('Ну вот.',21480,true),pending,21444);
 assert.deepEqual(p.step({type:'tick'},pending,22600),[]);
 p.step({type:'address_pending',utteranceId:3,revision:1},pending,22841);
 const text='Стой, подожди, как у тя, э. Ну вот.';
 assert.deepEqual(p.step(endpoint(text),accepted,23641),[
  {type:'cancel',turnId:3,reason:'confirmed_speech'},
  {type:'submit',text,utteranceId:3},
 ]);
 assert.deepEqual(p.step(endpoint(text),accepted,23642),[]);
});

test('wordless VAD recovers after quiet, never 1200 ms from its start',()=>{
 const p=new ConversationPolicy();p.step(vad('start',0),pending,0);
 p.step({type:'tick'},pending,180);
 assert.deepEqual(p.step({type:'tick'},pending,1200),[]);
 p.step(vad('stop',2000),pending,2000);
 assert.deepEqual(p.step({type:'tick'},pending,2700),[]);
 assert.deepEqual(p.step({type:'tick'},pending,3200),[{type:'resume',turnId:3}]);
 assert.deepEqual(p.step({type:'tick'},pending,4000),[]);
 assert.equal(p.speechCandidate,true,'recovery does not discard a possible delayed final');
 p.step({type:'tick'},pending,8000);assert.equal(p.speechCandidate,false);
});

test('continuous VAD without fresh ASR has a bounded, reversible recovery',()=>{
 const p=new ConversationPolicy();p.step(vad('start',0),pending,0);p.step({type:'tick'},pending,180);
 assert.deepEqual(p.step({type:'tick'},pending,7999),[]);
 assert.deepEqual(p.step({type:'tick'},pending,8000),[{type:'resume',turnId:3}]);
 assert.deepEqual(p.step({type:'tick'},pending,10000),[]);
 assert.equal(p.speechCandidate,true);
});

test('fresh recognized words keep a long speaking user paused beyond the raw VAD watchdog',()=>{
 const p=new ConversationPolicy();p.step(vad('start',0),pending,0);p.step({type:'tick'},pending,180);
 p.step(words('Расскажу сначала о поездке',7000),pending,7000);
 assert.deepEqual(p.step({type:'tick'},pending,9000),[]);
});

test('final address classification keeps a late endpoint alive across the STT deadline',()=>{
 const p=new ConversationPolicy();p.step(vad('start',0),pending,0);p.step({type:'tick'},pending,180);
 p.step(words('Я ещё не закончил',500),pending,500);p.step(vad('stop',1000),pending,1000);
 p.step({type:'address_pending',utteranceId:3,revision:1},pending,6900);
 assert.deepEqual(p.step({type:'tick'},pending,7500),[]);
 assert.equal(p.speechCandidate,true);
 assert.deepEqual(p.step(endpoint('Я ещё не закончил'),accepted,8400),[
  {type:'cancel',turnId:3,reason:'confirmed_speech'},
  {type:'submit',text:'Я ещё не закончил',utteranceId:3},
 ]);
});

test('positive background verdict releases the tail but cannot close a corrected final',()=>{
 const p=new ConversationPolicy();p.step(words('Маша, передай воду',2000),pending,100);
 assert.deepEqual(p.step({type:'address_background',utteranceId:3},pending,500),[{type:'resume',turnId:3}]);
 assert.equal(p.speechCandidate,true);
 assert.deepEqual(p.step(endpoint('Маша, расскажи, как устроена вода'),accepted,1000),[
  {type:'cancel',turnId:3,reason:'confirmed_speech'},
  {type:'submit',text:'Маша, расскажи, как устроена вода',utteranceId:3},
 ]);
});

test('ASR-only speech eventually recovers if neither endpoint nor address verdict arrives',()=>{
 const p=new ConversationPolicy();p.step(words('Ты меня слышишь?',2000),pending,100);
 assert.deepEqual(p.step({type:'tick'},pending,1300),[]);
 assert.deepEqual(p.step({type:'tick'},pending,6099),[]);
 assert.deepEqual(p.step({type:'tick'},pending,6100),[{type:'resume',turnId:3}]);
 assert.equal(p.speechCandidate,false);
});

test('new VAD invalidates a pending final-address lease and still has finite recovery',()=>{
 const p=new ConversationPolicy();p.step(vad('start',0),pending,0);p.step({type:'tick'},pending,180);
 p.step(words('Я хотел',300),pending,300);p.step(vad('stop',500),pending,500);
 p.step({type:'address_pending',utteranceId:3,revision:1},pending,900);
 p.step(vad('start',1000),pending,1000);p.step(vad('stop',1500),pending,1500);
 assert.deepEqual(p.step({type:'tick'},pending,7500),[{type:'resume',turnId:3}]);
 assert.equal(p.speechCandidate,false);
});

test('background verdict covers only its speech version; corrected words pause again',()=>{
 const p=new ConversationPolicy(),old=words('Маша, передай воду',2000);
 p.step(old,pending,100);p.step({type:'address_background',utteranceId:3},pending,500);
 assert.deepEqual(p.step({...old,stable:true,audioMs:2100,endMs:1950},pending,600),[],'finalization with an extended end time is still the same background speech');
 assert.deepEqual(p.step(words('Нет, Голос, подожди, я к тебе',2500),pending,700),[{type:'pause',turnId:3}]);
 const text='Нет, Голос, подожди, я к тебе';
 assert.deepEqual(p.step(endpoint(text),accepted,1000),[
  {type:'cancel',turnId:3,reason:'confirmed_speech'},{type:'submit',text,utteranceId:3},
 ]);
});

test('a new acoustic burst of the same pending turn can pause after background recovery',()=>{
 const p=new ConversationPolicy();p.step(words('Маша, передай воду',2000),pending,100);
 p.step({type:'address_background',utteranceId:3},pending,500);
 p.step(vad('start',3000),pending,1000);
 assert.deepEqual(p.step({type:'tick'},pending,1180),[{type:'pause',turnId:3}]);
});

test('repeated words in a new ASR-only capture range can pause again',()=>{
 const p=new ConversationPolicy();p.step(words('Подожди',2000),pending,100);
 p.step({type:'address_background',utteranceId:3},pending,500);
 assert.deepEqual(p.step(words('Подожди',4000),pending,1000),[{type:'pause',turnId:3}]);
});

test('only the owner can release a cancelled final-address wait',()=>{
 const p=new ConversationPolicy();p.step(words('Ты меня слышишь?',2000),pending,100);
 p.step({type:'address_pending',utteranceId:3,revision:1},pending,500);
 p.step({type:'address_pending',utteranceId:3,revision:2},pending,600);
 assert.deepEqual(p.step({type:'address_cancelled',utteranceId:3,revision:1},pending,700),[]);
 assert.equal(p.holding,true);
 assert.deepEqual(p.step({type:'address_cancelled',utteranceId:3,revision:2},pending,800),[{type:'resume',turnId:3}]);
 assert.equal(p.holding,false);assert.equal(p.speechCandidate,false,'a cancelled finished endpoint cannot remain a permanent candidate');
});

test('old final-address cleanup cannot resume speech that continued during classification',()=>{
 const p=new ConversationPolicy();p.step(words('Я хотел',2000),pending,100);
 p.step({type:'address_pending',utteranceId:3,revision:1},pending,500);
 p.step(vad('start',3000),pending,600);
 assert.deepEqual(p.step({type:'address_cancelled',utteranceId:3,revision:1},pending,700),[]);
 assert.equal(p.holding,true);assert.equal(p.speechCandidate,true);
});

test('cancelled final routing also retires an already confirmed candidate without speaking',()=>{
 const p=new ConversationPolicy(),speech=words('Ты меня слышишь?',2000,true);
 p.step(speech,pending,100);p.step(speech,accepted,200);
 p.step({type:'address_pending',utteranceId:3,revision:1},pending,500);
 assert.deepEqual(p.step({type:'address_cancelled',utteranceId:3,revision:1},{...pending,output:'idle'},600),[]);
 assert.equal(p.userActive,false);assert.equal(p.speechCandidate,false);
});
