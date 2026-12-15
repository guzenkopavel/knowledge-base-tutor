import test from 'node:test';
import assert from 'node:assert/strict';
import {VoiceDeliveryPrefix,VoiceFormatError} from '../src/voice-delivery.ts';
import {cloudReply} from '../src/providers/cloud-reply.ts';

test('new conversational tones release the first sentence at every stream boundary',()=>{
 for(const tone of ['happy','surprised','playful']){
  const raw=`[[voice:${tone}]]\nВот это новость!`;
  for(let split=0;split<=raw.length;split++){
   const prefix=new VoiceDeliveryPrefix();
   assert.equal(prefix.push(raw.slice(0,split))+prefix.push(raw.slice(split))+prefix.finish(),'Вот это новость!');
   assert.deepEqual(prefix.delivery,{tone,status:'selected'});
  }
 }
});

test('new header supports every network boundary and the legacy tone-only format',()=>{
 const raw='[[voice:amused;reaction:short_laugh]]\nСнег опять победил прогноз.';
 for(let split=0;split<=raw.length;split++){
  const p=new VoiceDeliveryPrefix();
  assert.equal((p.push(raw.slice(0,split))+p.push(raw.slice(split))+p.finish()).trim(),'Снег опять победил прогноз.');
  assert.deepEqual(p.delivery,{tone:'amused',reaction:'short_laugh',status:'selected'});
 }
 const p=new VoiceDeliveryPrefix();assert.equal(p.push('[[voice:warm]]Текст.'),'Текст.');
 assert.equal(p.delivery.reaction??'none','none');
});
test('invalid, duplicated, non-ASCII and unknown controls never remove meaningful body',()=>{
 for(const header of ['[[voice:warm;reaction:wow]]','[[voice:warm;reaction:hum;reaction:hum]]','[[voice:warm;voice:warm]]','[[voice:тёплый;reaction:hum]]','[[voice:'+'x'.repeat(96)+']]']){
  const p=new VoiceDeliveryPrefix();let body='';for(const c of header+'\nСлушай музыку, это важно.')body+=p.push(c);
  assert.equal(body+p.finish(),'Слушай музыку, это важно.');
  assert.equal(p.delivery.status,'invalid');assert.equal(p.delivery.tone,'neutral');assert.equal(p.delivery.reaction??'none','none');
 }
});
test('ordinary text passes immediately, and unterminated reserved data has a finite read bound',()=>{
 const p=new VoiceDeliveryPrefix();assert.equal(p.push('Содержательная мысль'), 'Содержательная мысль');
 const malformed=new VoiceDeliveryPrefix();assert.throws(()=>malformed.push('[[voice:'+'x'.repeat(360)),VoiceFormatError);
 const exactLimit=new VoiceDeliveryPrefix();assert.throws(()=>exactLimit.push('[[voice:'+'x'.repeat(344)),VoiceFormatError);
 const eof=new VoiceDeliveryPrefix();assert.equal(eof.push('[[voice:warm;reaction:'),'');assert.equal(eof.finish(),'');assert.equal(eof.delivery.status,'invalid');
});
test('format errors consume the existing retry budget before any speech and reset delivery',async()=>{
 let requests=0;const emitted:string[]=[],trace:string[]=[];
 const result=await cloudReply({chat:async(_m,_t,_s,onText)=>{
  requests++;const content=requests===1?'[[voice:'+'x'.repeat(400):'[[voice:neutral;reaction:none]]\nНовый ответ.';
  onText?.(content);return {role:'assistant',content};
 }},[{role:'user',content:'Вопрос.'}],{id:1,signal:AbortSignal.timeout(3000)},3000,n=>trace.push(n),g=>emitted.push(g),true);
 assert.equal(requests,2);assert.equal(result.content,'Новый ответ.');assert.deepEqual(emitted,['Новый ответ.']);assert.ok(trace.includes('llm.retry'));
});


test('pace and optional reaction parse at every stream boundary without withholding body',()=>{
 for(const fields of ['pace:fast;reaction:none','reaction:short_laugh;pace:slow','pace:normal']){
  const raw='[[voice:amused;'+fields+']]\nКот опять победил коробку.';
  for(let split=0;split<=raw.length;split++){
   const p=new VoiceDeliveryPrefix();
   assert.equal(p.push(raw.slice(0,split))+p.push(raw.slice(split))+p.finish(),'Кот опять победил коробку.');
   assert.equal(p.delivery.status,'selected');assert.equal(p.delivery.tone,'amused');
   assert.equal(p.delivery.pace,fields.includes('fast')?'fast':fields.includes('slow')?'slow':'normal');
  }
 }
 for(const fields of ['pace:fast;pace:slow','pace:turbo','pace:fast;temperature:2']){
  const p=new VoiceDeliveryPrefix();assert.equal(p.push('[[voice:warm;'+fields+']]\nСуть ответа.'),'Суть ответа.');assert.equal(p.delivery.status,'invalid');
 }
});
