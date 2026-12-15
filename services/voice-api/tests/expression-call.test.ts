import test,{type TestContext} from 'node:test';
import assert from 'node:assert/strict';
import {setImmediate} from 'node:timers/promises';
import {CallSession,type CallDependencies} from '../src/call.ts';
import {readConfig} from '../src/config.ts';
import {createVoiceBehavior} from '../src/voice-behavior.ts';
import {phraseText} from '../src/waiting-phrases.ts';
import type {RecordedPhrase} from '../src/reaction-pack.ts';

const pcm=Buffer.alloc(48000).toString('base64');
const clip:RecordedPhrase={id:'laugh',text:'(смешок)',when:'Clear shared harmless humor.',family:'laugh',intent:'short_laugh',language:'multilingual',register:'neutral',purpose:'either',whileListening:'laugh',
 recording:{provider:'grok',model:'grok-voice-tts',voice:'carina',language:'auto',parametersHash:'a'.repeat(64),sourceHash:'b'.repeat(64),recipe:{id:'grok.chuckle',version:1},file:'a'.repeat(64)+'.wav',sha256:'c'.repeat(64),durationMs:1000,sampleRate:24000,status:'approved',source:'test',reviewer:'test owner',reviewedAt:'2026-12-07T00:00:00Z'},
 audio:{pcm,sampleRate:24000,segmentId:0,text:'(смешок)'}};
const profiles={
 Tatiana:{provider:'mistral',model:'voxtral-mini-tts-3-0',voice:'voice_3132',language:'auto'},
 Liora:{provider:'grok',model:'grok-voice-tts',voice:'liora',language:'auto'}
} as const;
async function fixture(t:TestContext,allow=true,engine='legacy',reactionClip=clip,pilot?:{profile?:keyof typeof profiles;mode:'shadow'|'active';estimate?:number;defer?:number}){
 t.mock.timers.enable({apis:['setTimeout']});
 const events:any[]=[],models:{messages:any;respond:(content:string)=>void}[]=[],decisions:((choice:string)=>void)[]=[],tts:{afterLaugh?:boolean;emit:()=>Promise<void>}[]=[],traces:any[]=[];
 const profile=profiles[pilot?.profile??'Tatiana'];
 const config=readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',TTS_PROVIDER:'grok',XAI_API_KEY:'test',VOICE_ENGINE:engine,DEEPGRAM_API_KEY:'test',JEV_MODE:'active',VOICE_EXPRESSION_MODE:'pilot',WAITING_PHRASES_MODE:'off',
  ...(pilot&&{STT_PROVIDER:'grok',TTS_PROVIDER:profile.provider,GROK_TTS_VOICE:'liora',MISTRAL_API_KEY:'test',MISTRAL_TTS_VOICE:'voice_3132',VOICE_JEV_TIMING:pilot.mode,VOICE_JEV_DELAYED_ACK:pilot.defer?'1':'0',
   VOICE_JEV_BASELINE:pilot.estimate?JSON.stringify([{stage:'submit',route:'reasoner',load:1,samplesMs:Array(6).fill(pilot.estimate)}]):undefined})});
 const behavior=createVoiceBehavior({instructions:'Calm companion.',behavior:{version:1,...(pilot&&{reactionMode:'responsive'}),allowedReactions:allow?[reactionClip.family??'laugh']:[]},voice:pilot?profile:{provider:'grok',model:'grok-voice-tts',voice:'carina',language:'auto'}});
 let input!:(event:any)=>void;
 const call=new CallSession({...config,VOICE_BEHAVIOR:behavior},e=>events.push(e),()=>{},{activeCalls:()=>1,reactionPack:[reactionClip],stt:async()=>({sendAudio(){},close(){}}),
  voice:async options=>{input=options.onEvent;return {version:3,sendAudio(){},close(){},mute(){}};},
  phrases:{get:kind=>({text:phraseText[kind],chunks:[{text:phraseText[kind],pcm:'AQA=',sampleRate:24000,segmentId:0}]})},
  llm:{chat:async(messages,_tools,_signal,onText)=>new Promise(resolve=>models.push({messages,respond:content=>{if(!_signal.aborted)onText?.(content);resolve({role:'assistant',content});}}))},
  decision:async()=>new Promise(resolve=>decisions.push(choice=>resolve({type:'choice',choice,confidence:pilot?.defer?0.50:1,suitability:pilot?.defer??1,cost:0}))),
  speech:async options=>{
   let text='',finish!:()=>void;const done=new Promise<void>(r=>finish=r);
   tts.push({afterLaugh:options.afterLaugh,emit:async()=>{options.onDelivery?.(0,{requested:'amused',allowed:'amused',applied:'ordinary',reason:'unsupported'});await options.onAudio({pcm:'AQA=',sampleRate:24000,segmentId:0,text});options.onSegmentEnd(0,text);finish();}});
   return {append:v=>{text+=v;},finish:()=>done,get done(){return Promise.resolve();},close(){}};
  },
 },(name,detail)=>traces.push({name,detail}));
 t.after(()=>call.end('test'));
 await call.start({mode:'voice',sampleRate:24000,playbackFlowControl:true,listenerFeedback:true});call.playbackDone(call.diagnosticContext.turnId);events.length=0;
 const clips=()=>events.filter(e=>e.type==='segment_end'&&e.segmentId===-1);
 return {call,events,models,decisions,tts,traces,clips,input};
}
test('Jev first: one sound despite the later GLM intent, with confirmed facts instead of invented dialogue',async t=>{
 const f=await fixture(t);const first=f.call.text('Мой кот руководит проектом: совещание закончилось сном.');
 f.decisions[0]('laugh');await setImmediate();t.mock.timers.tick(700);await setImmediate();
 assert.equal(f.clips().length,1);const turn=f.call.diagnosticContext.turnId;
 f.call.playbackProgress(turn,250);f.models[0].respond('[[voice:amused;reaction:short_laugh]]\nКот отлично делегирует работу.');await setImmediate();
 await f.tts[0].emit();await first;f.call.played(turn,-1);f.call.played(turn,0);f.call.playbackDone(turn);
 assert.equal(f.clips().length,1);assert.equal(f.clips()[0].text,'');
 const next=f.call.text('А что теперь делать?');await setImmediate();
 assert.equal(f.decisions.length,1,'heard sound consumes the next-turn cooldown');
 const system=f.models[1].messages[0].content;
 assert.ok(system.includes('"degree":"finished"'));assert.ok(system.includes('"applied":"ordinary"'));
 const previous=f.models[1].messages.find((m:any)=>m.role==='assistant');assert.ok(previous.content.startsWith('[[voice:neutral]]'));assert.ok(!previous.content.includes('(смешок)'));
 f.models[1].respond('[[voice:neutral;reaction:none]]\nПродолжим работу.');await setImmediate();await f.tts[1].emit();await next;
});
test('GLM first: local approved clip needs no extra decision or live reaction synthesis, late Jev stays silent',async t=>{
 const f=await fixture(t);const run=f.call.text('Кот назначил себя главным разработчиком и спит.');
 f.models[0].respond('[[voice:amused;reaction:short_laugh]]\nГлавный специалист по отдыху.');await setImmediate();
 f.decisions[0]('laugh');await setImmediate();t.mock.timers.tick(700);await setImmediate();
 await f.tts[0].emit();await run;
 assert.equal(f.clips().length,1);assert.equal(f.tts.length,1);assert.equal(f.models.length,1);assert.equal(f.decisions.length,1);
 assert.ok(f.traces.some(e=>e.name==='expression.started'&&e.detail.source==='glm'));
});
test('a lexical hum such as ugu is not repeated by the main response, while meaningful words survive',async t=>{
 const ugu:RecordedPhrase={...clip,id:'ugu',text:'Угу.',family:'acknowledge',intent:'hum',whileListening:'acknowledge',
  recording:{...clip.recording!,recipe:{id:'grok.soft',version:1}},audio:{...clip.audio!,text:'Угу.'}};
 const f=await fixture(t,true,'legacy',ugu),run=f.call.text('Я тестирую новый голос. Давай поговорим.');
 f.decisions[0]('ugu');await setImmediate();t.mock.timers.tick(700);await setImmediate();assert.equal(f.clips().length,1);
 f.models[0].respond('[[voice:neutral;reaction:none]]\nУгу, давай проверим голос и задержку.');await setImmediate();await f.tts[0].emit();await run;
 const main=f.events.filter(e=>e.type==='audio'&&e.segmentId>=0);
 assert.equal(main.at(-1)?.text,'давай проверим голос и задержку.');
 assert.ok(f.traces.some(e=>e.name==='llm.opening_trimmed'));
});
for(const situation of ['main-ready','role-forbidden','empathetic','serious'])test(situation+' suppresses an optional clip and preserves the meaningful response',async t=>{
 const f=await fixture(t,situation!=='role-forbidden');
 const run=f.call.text(situation==='serious'?'У меня умер близкий человек.':'Кот смешно уснул на клавиатуре.');
 const tone=situation==='empathetic'?'empathetic':'neutral',reaction=situation==='main-ready'?'none':'short_laugh';
 f.models[0].respond(`[[voice:${tone};reaction:${reaction}]]\nЯ слышу тебя. Расскажи подробнее.`);await setImmediate();
 await f.tts[0].emit();await run;
 f.decisions[0]?.('laugh');await setImmediate();t.mock.timers.tick(700);await setImmediate();
 assert.equal(f.clips().length,0);assert.ok(f.events.some(e=>e.type==='transcript'&&e.text==='Я слышу тебя. Расскажи подробнее.'));
});

test('listener feedback keeps the floor with the user and transfers the occupied slot into the accepted turn',async t=>{
 const f=await fixture(t,true,'pipecat'),base={v:1,callId:'test',seq:1,utteranceId:7};
 f.input({...base,type:'vad',phase:'start',audioMs:0,acousticCue:'laughter'});
 f.input({...base,type:'transcript',audioMs:1300,text:'Мой кот объявил себя главным разработчиком и спит.',stable:false,confidence:.9,startMs:0,endMs:1300});
 assert.equal(f.models.length,0);f.decisions[0]('laugh');await setImmediate();
 assert.equal(f.events.filter(e=>e.type==='listener_audio').length,1);f.call.listenerStarted(7);
 f.input({...base,type:'vad',phase:'stop',audioMs:1500});
 f.input({...base,type:'endpoint',audioMs:1600,text:'Мой кот объявил себя главным разработчиком и спит.',reason:'smart_turn'});await setImmediate();
 assert.equal(f.models.length,1);assert.equal(f.decisions.length,1);
 f.models[0].respond('[[voice:amused;reaction:short_laugh]]\nСпециалист по отдыху.');await setImmediate();await f.tts[0].emit();await setImmediate();
 assert.equal(f.clips().length,0,'GLM cannot add another reaction to a listener-covered turn');
 assert.ok(f.models[0].messages[0].content.includes('"source":"listener"'));
});

test('Tatiana asks GLM for one tone even outside the reaction pilot', async t => {
 const config=readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',TTS_PROVIDER:'mistral',
   MISTRAL_API_KEY:'test',MISTRAL_TTS_VOICE:'voice_3132',VOICE_ENGINE:'legacy',DEEPGRAM_API_KEY:'test',
   WAITING_PHRASES_MODE:'off',VOICE_EXPRESSION_MODE:'legacy'});
 const requests:string[]=[];
 const spoken:{text:string;tone?:string}[]=[];
 const events:any[]=[];
 const call=new CallSession(config,e=>events.push(e),()=>{},{
   stt:async()=>({sendAudio(){},close(){}}),
   speech:async options=>({append:text=>spoken.push({text,tone:options.tone}),finish:async()=>{},done:Promise.resolve(),close(){}}),
   llm:{chat:async(messages,_tools,_signal,onText)=>{
     requests.push(messages[0].content);
     const content='[[voice:warm]]\nТы наконец закончила ремонт. Теперь можно выдохнуть.';
     onText?.(content);
     return {role:'assistant',content};
   }},
 });
 t.after(()=>call.end('test'));
 await call.start({mode:'voice',sampleRate:24000});
 spoken.length=0;
 await call.text('Сегодня я наконец закончила ремонт.');
 assert.equal(requests.length,1);
 assert.match(requests[0],/\[\[voice:neutral\]\]/);
 assert.match(requests[0],/вырази выбранный тон/i);
 assert.ok(spoken.some(group=>group.tone==='warm'));
 assert.ok(spoken.every(group=>!group.text.includes('[[voice:')));
 assert.ok(events.some(e=>e.type==='transcript'&&e.final&&e.text.includes('Теперь можно выдохнуть.')));
});

for (const allowed of [true,false]) test(`Tatiana streams before GLM finishes and forwards role policy; permission=${allowed}`, async t => {
 const config=readConfig({LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'test',TTS_PROVIDER:'mistral',
   MISTRAL_API_KEY:'test',MISTRAL_TTS_VOICE:'voice_3132',VOICE_ENGINE:'legacy',DEEPGRAM_API_KEY:'test',
   WAITING_PHRASES_MODE:'off',VOICE_EXPRESSION_MODE:'legacy'});
 const behavior=createVoiceBehavior({instructions:'An engaged companion.',
   behavior:{version:1,allowedTones:allowed?['neutral','happy','surprised','playful']:['neutral'],allowedPaces:['normal','fast']},
   voice:{provider:'mistral',model:'voxtral-mini-tts-3-0',voice:'voice_3132',language:'auto'}});
 const spoken:{text:string;tone?:string;pace?:string;allowed?:readonly string[]}[]=[];
 const requests:string[]=[];
 let finish!:()=>void, finished=false;
 const gate=new Promise<void>(r=>finish=r);
 const call=new CallSession({...config,VOICE_BEHAVIOR:behavior},()=>{},()=>{},{
   stt:async()=>({sendAudio(){},close(){}}),
   speech:async options=>({append:text=>spoken.push({text,tone:options.tone,pace:options.pace,allowed:options.behavior?.policy.allowedTones}),finish:async()=>{},done:Promise.resolve(),close(){}}),
   llm:{chat:async(messages,_tools,_signal,onText)=>{
     requests.push(messages[0].content);
     onText?.('[[voice:happy;pace:fast]]\nТы получила работу мечты! ');
     await gate;
     onText?.('Здорово, что всё получилось.');finished=true;
     return {role:'assistant',content:'[[voice:happy;pace:fast]]\nТы получила работу мечты! Здорово, что всё получилось.'};
   }},
 });
 t.after(()=>{finish();call.end('test');});
 await call.start({mode:'voice',sampleRate:24000});spoken.length=0;
 const response=call.text('Меня взяли на работу мечты!');
 for(let i=0;i<20&&!spoken.length;i++)await setImmediate();
 assert.equal(finished,false,'first speech group must not await the full LLM response');
 assert.equal(requests.length,1,'emotion shares the existing LLM generation');
 assert.ok(requests[0].includes(allowed?'Допустимые тоны: neutral, happy, surprised, playful.':'Допустимые тоны: neutral.'));
 assert.match(requests[0],/Допустимые темпы: normal\./);
 assert.doesNotMatch(requests[0],/\bfast\b/);
 assert.equal(spoken[0]?.text,'Ты получила работу мечты!');
 assert.equal(spoken[0]?.tone,'happy');
 assert.equal(spoken[0]?.pace,'fast');
 assert.deepEqual(spoken[0]?.allowed,allowed?['neutral','happy','surprised','playful']:['neutral']);
 finish();await response;
 assert.ok(spoken.some(group=>group.text==='Здорово, что всё получилось.'));
 assert.equal(requests.length,1);
});

test('a recorded phrase without intent is spoken text once, impossible progress gives no credit',async t=>{
 const phrase:RecordedPhrase={...clip,id:'verbal',text:'Понимаю.',family:'acknowledge',intent:undefined,whileListening:undefined,
  audio:{...clip.audio!,text:'Понимаю.'}};
 const f=await fixture(t,true,'legacy',phrase),run=f.call.text('Я тестирую новый голос. Давай поговорим.');
 f.decisions[0]('verbal');await setImmediate();t.mock.timers.tick(700);await setImmediate();
 assert.deepEqual(f.clips().map(c=>c.text),['Понимаю.']);
 const id=f.call.diagnosticContext.turnId;
 f.call.playbackProgress(id,1500);
 assert.equal(f.traces.some(e=>e.name==='expression.heard'),false);
 f.call.played(id,-1);f.call.played(id,-1);
 f.models[0].respond('Давай проверим.');await setImmediate();await f.tts[0].emit();await run;
 f.call.played(id,0);f.call.playbackDone(id);
 const next=f.call.text('Что мы только что проверили?');
 assert.equal(JSON.stringify(f.models[1].messages).split('Понимаю.').length,2);
 f.models[1].respond('Голос.');await setImmediate();await f.tts[1].emit();await next;
});

for(const [mode,estimate,after400,after700] of [
 ['active',2000,1,1],['shadow',2000,0,1],['active',undefined,0,1],['active',450,0,0],
] as const)test(`Tatiana timing ${mode}, expected first PCM ${estimate}ms, at most one Jev request`,async t=>{
 const phrase:RecordedPhrase={...clip,id:'short',text:'Понятно.',family:'acknowledge',intent:undefined,whileListening:undefined,
  recording:{...clip.recording!,provider:'mistral',model:'voxtral-mini-tts-3-0',voice:'voice_3132',durationMs:600},
  audio:{...clip.audio!,pcm:Buffer.alloc(600*48).toString('base64'),text:'Понятно.'}};
 const f=await fixture(t,true,'pipecat',phrase,{mode,estimate});
 const now=performance.now();
 t.mock.method(performance,'now',()=>now);
 const run=f.call.text('Я тестирую новый голос. Давай поговорим.');
 const requests=estimate===450?0:1;
 assert.equal(f.decisions.length,requests);
 f.decisions[0]?.('short');await setImmediate();
 t.mock.timers.tick(399);await setImmediate();assert.equal(f.clips().length,0);
 t.mock.timers.tick(1);await setImmediate();assert.equal(f.clips().length,after400);
 t.mock.timers.tick(300);await setImmediate();assert.equal(f.clips().length,after700);
 if(estimate===450)assert.ok(f.traces.some(e=>e.name==='jev.skip'&&e.detail.reason==='too_late'));
 f.models[0].respond('Проверим.');await setImmediate();await f.tts[0].emit();await run;
 assert.equal(f.decisions.length,requests);
});

for(const profile of ['Tatiana','Liora'] as const)
for(const scenario of ['slow','early_group','quiet','low','cancel'] as const)test('deferred '+profile+' ack: '+scenario,async t=>{
 const phrase:RecordedPhrase={...clip,id:'short',text:'Поняла.',cue:'neutral',family:'acknowledge',intent:undefined,whileListening:undefined,
  recording:{...clip.recording!,...profiles[profile],durationMs:600},
  audio:{...clip.audio!,pcm:Buffer.alloc(600*48).toString('base64'),text:'Поняла.'}};
 const f=await fixture(t,true,'pipecat',phrase,{profile,mode:'shadow',defer:scenario==='low'?.35:.60});
 const now=performance.now();t.mock.method(performance,'now',()=>now);
 const run=f.call.text('Объясни, почему ответ приходит с задержкой.');
 f.decisions[0](scenario==='quiet'?'quiet':'short');await setImmediate();
 t.mock.timers.tick(1199);await setImmediate();assert.equal(f.clips().length,0);
 if(scenario==='early_group'){f.models[0].respond('Проверим вместе.');await setImmediate();}
 if(scenario==='cancel')f.call.end('test');
 t.mock.timers.tick(1);await setImmediate();
 assert.equal(f.clips().length,scenario==='slow'?1:0);
 if(scenario!=='early_group'){f.models[0].respond('Проверим вместе.');await setImmediate();}
 if(scenario!=='cancel')await f.tts[0].emit();
 await run;
 assert.equal(f.decisions.length,1);
});

for(const profile of ['Tatiana','Liora'] as const)
for(const source of ['jev','glm','late','rejected'] as const)test(profile+' uses only a laugh sent in the same turn: '+source,async t=>{
 const phrase:RecordedPhrase={...clip,recording:{...clip.recording!,...profiles[profile]}};
 const f=await fixture(t,source!=='rejected','pipecat',phrase,{profile,mode:'shadow'});
 const run=f.call.text('Мой кот объявил себя главным разработчиком и спит.');
 if(source==='jev'){
   f.decisions[0]('laugh');await setImmediate();t.mock.timers.tick(700);await setImmediate();
 }
 const reaction=source==='late'?'none':'short_laugh';
 f.models[0].respond('[[voice:amused;pace:fast;reaction:'+reaction+']]\nСпециалист по отдыху.');
 await setImmediate();
 if(source==='late'){
   f.decisions[0]('laugh');await setImmediate();t.mock.timers.tick(700);await setImmediate();
   assert.ok(f.traces.some(e=>e.detail.reason==='smile_committed'));
 }
 const sent=source==='jev'||source==='glm';
 assert.equal(f.clips().length,Number(sent));
 if(sent)assert.ok(f.traces.some(e=>e.name==='jev.clip'&&e.detail.reason===source));
 assert.equal(f.tts[0].afterLaugh,sent);
 const turn=f.call.diagnosticContext.turnId;
 await f.tts[0].emit();await run;
 if(sent)f.call.played(turn,-1);
 f.call.played(turn,0);f.call.playbackDone(turn);
 const second=f.call.text('Даже зарплату требует кормом.');
 f.models[1].respond('[[voice:amused;reaction:none]]\nЗато никаких премий.');
 await setImmediate();assert.equal(f.tts[1].afterLaugh,false);
 await f.tts[1].emit();await second;
});
