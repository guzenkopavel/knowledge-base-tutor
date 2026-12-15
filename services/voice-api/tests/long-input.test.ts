import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {CallSession} from '../src/call.ts';
import {readConfig} from '../src/config.ts';
import {ConversationPolicy,type PolicyContext} from '../src/conversation-policy.ts';
import {clientEventSchema} from '@voice/voice-protocol';

const longText='НАЧАЛО РАССКАЗА '+('Я описываю русский интерфейс, API и OpenRouter без потери слов. '.repeat(100))+' КОНЕЦ РАССКАЗА';
function fixture(t:any,chat?:(messages:any[],signal:AbortSignal)=>Promise<any>){
 const messages:any[]=[],events:any[]=[],traces:any[]=[],fragments:string[]=[];
 const config=readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',VOICE_ENGINE:'legacy',DEEPGRAM_API_KEY:'test',WAITING_PHRASES_MODE:'off',JEV_MODE:'off'});
 const call=new CallSession(config,e=>events.push(e),()=>{},{memory:{input:(_,text)=>fragments.push(text)},llm:{chat:async(m,_tools,signal)=>{messages.push(m);return chat?chat(m,signal):{role:'assistant',content:'Ответ принят.'};}}},(name,detail)=>traces.push({name,detail}));
 t.after(()=>call.end('test'));return {call,messages,events,traces,fragments};
}

test('full long input reaches GLM and the next turn history, with auditable full-text hash',async t=>{
 const {call,messages,events,traces}=fixture(t);await call.start({mode:'text',sampleRate:24000});
 await call.text(longText);await call.text('Продолжим.');
 assert.equal(messages[0].at(-1).content,longText);
 assert.equal(messages[1].find((m:any)=>m.role==='user').content,longText);
 assert.equal(events.find(e=>e.type==='transcript'&&e.role==='user').text,longText);
 const input=traces.find(e=>e.name==='llm.input');
 assert.equal(input?.detail.textLength,longText.length);
 assert.equal(input?.detail.textSha256,createHash('sha256').update(longText).digest('hex'));
});

test('cancelled uncommitted input is retained in full with the following utterance',async t=>{
 let firstStarted!:()=>void;const started=new Promise<void>(r=>firstStarted=r);let n=0;
 const {call,messages}=fixture(t,async (_m,signal)=>{
  if(n++===0){firstStarted();await new Promise<void>((_r,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));}
  return {role:'assistant',content:'Всё учла.'};
 });
 await call.start({mode:'text',sampleRate:24000});const first=call.text(longText);await started;
 await call.text('Дополнение: не потеряй начало.');await first;
 assert.equal(messages[1].at(-1).content,longText+' Дополнение: не потеряй начало.');
});

test('large current utterance is kept whole while old context messages are evicted whole',async t=>{
 const {call,messages}=fixture(t);await call.start({mode:'text',sampleRate:24000});
 for(let i=0;i<5;i++)await call.text('Вход '+i+' '+('Я'.repeat(60000)));
 const last=messages.at(-1),serialized=last.map((m:any)=>m.content).join('');
 assert.equal(last.at(-1).content,'Вход 4 '+('Я'.repeat(60000)));
 assert.ok(serialized.length<=196608);
 for(const m of last.slice(1,-1))if(m.role==='user')assert.equal(m.content.length,60007);
});

test('oversized input reports explicit error without accepting or requesting a partial turn',async t=>{
 const {call,messages,events}=fixture(t);await call.start({mode:'text',sampleRate:24000});
 await call.text('Я'.repeat(65537));
 assert.equal(messages.length,0);assert.equal(events.filter(e=>e.type==='transcript'&&e.role==='user').length,0);
 assert.match(events.find(e=>e.type==='error')?.message??'',/слишком длин/i);
 assert.ok(clientEventSchema.safeParse({type:'text',text:longText}).success);
 assert.equal(clientEventSchema.safeParse({type:'text',text:'Я'.repeat(65537)}).success,false);
});

const c:PolicyContext={turnId:1,output:'idle',replyHasQuestion:false,muted:false};
const b={v:1 as const,callId:'test',audioMs:1000,seq:1,utteranceId:1};
test('long complete and joined incomplete endpoints preserve the full utterance',()=>{
 const p=new ConversationPolicy();p.step({...b,type:'vad',phase:'start'},c,0);
 assert.deepEqual(p.step({...b,type:'endpoint',reason:'smart_turn',text:longText+' про'},c,100),[]);
 p.step({...b,utteranceId:2,type:'vad',phase:'start'},c,200);
 assert.deepEqual(p.step({...b,utteranceId:2,type:'endpoint',reason:'smart_turn',text:'конец.'},c,300),[{type:'submit',text:longText+' про конец.',utteranceId:2}]);
});
test('joined input overflow is explicit and submits no prefix',()=>{
 const p=new ConversationPolicy();p.step({...b,type:'vad',phase:'start'},c,0);
 p.step({...b,type:'endpoint',reason:'smart_turn',text:'Я'.repeat(65530)+' про'},c,100);
 p.step({...b,utteranceId:2,type:'vad',phase:'start'},c,200);
 const actions=p.step({...b,utteranceId:2,type:'endpoint',reason:'smart_turn',text:'окончание.'},c,300);
 assert.equal(actions.some(a=>a.type==='submit'),false);assert.equal(actions.at(-1)?.type,'error');
});

test('input committed by an already-heard Jev reaction is not duplicated on interruption',async t=>{
 let firstStarted!:()=>void;const started=new Promise<void>(r=>firstStarted=r);let n=0;
 const {call,messages}=fixture(t,async (_m,signal)=>{
  if(n++===0){firstStarted();await new Promise<void>((_r,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));}
  return {role:'assistant',content:'Учла дополнение.'};
 });
 await call.start({mode:'text',sampleRate:24000});const first=call.text(longText);await started;
 (call as any).playedSegments.set(-1,'Понимаю.');
 await call.text('И ещё дополнение.');await first;
 assert.equal(messages[1].at(-1).content,'И ещё дополнение.');
 assert.equal(messages[1].filter((m:any)=>m.role==='user'&&m.content===longText).length,1);
});

test('accumulated input limit rejects a whole new turn and retains the previous uncommitted input',async t=>{
 let firstStarted!:()=>void;const started=new Promise<void>(r=>firstStarted=r);let n=0;
 const {call,messages,events,fragments}=fixture(t,async (_m,signal)=>{
  if(n++===0){firstStarted();await new Promise<void>((_r,reject)=>signal.addEventListener('abort',()=>reject(signal.reason),{once:true}));}
  return {role:'assistant',content:'Учла.'};
 });
 await call.start({mode:'text',sampleRate:24000});const original='Я'.repeat(65536);
 const first=call.text(original);await started;
 await call.text('Б'.repeat(65536));await first;
 assert.equal(messages.length,1);
 assert.equal(events.filter(e=>e.type==='transcript'&&e.role==='user').length,1);
 assert.match(events.find(e=>e.type==='error')?.message??'',/слишком длин/);
 await call.text('Конец.');
 assert.equal(messages[1].at(-1).content,original+' Конец.');
 assert.deepEqual(fragments,[original,'Конец.']);
});
