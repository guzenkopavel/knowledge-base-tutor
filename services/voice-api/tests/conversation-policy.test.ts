import test from 'node:test';import assert from 'node:assert/strict';
import {ConversationPolicy,russianTurnHint,asksToYield,type PolicyContext} from '../src/conversation-policy.ts';
const c:PolicyContext={turnId:1,output:'speaking',replyHasQuestion:true,muted:false};
const b={v:1 as const,callId:'test',audioMs:7000,seq:1,utteranceId:1};
const tatianaPolicy=()=>new ConversationPolicy({finalTimeoutMs:6000,vadPauseMs:180,requireSpokenInterruption:true});

test('Tatiana keeps playing through continuous acoustic activity without words',()=>{
 const p=tatianaPolicy();
 for(const addressPending of [false,true]){
  p.reset();
  const context={...c,addressPending};
  assert.deepEqual(p.step({...b,type:'vad',phase:'start'},context,0),[]);
  assert.deepEqual(p.step({type:'tick'},context,180),[]);
  assert.deepEqual(p.step({type:'tick'},context,9000),[]);
  assert.deepEqual(p.step({...b,type:'vad',phase:'stop',audioMs:16300},context,9300),[]);
  assert.deepEqual(p.step({...b,type:'empty_turn'},context,9600),[]);
 }
});

test('Tatiana confirms a fresh quiet stop command before VAD or ASR final and keeps a continuation',()=>{
 const p=tatianaPolicy(),listening={...c,output:'idle' as const};
 const command={...b,type:'transcript' as const,text:'Стой, подожди!',stable:false,confidence:null,startMs:6300,endMs:6900};
 assert.deepEqual(p.step({...command,startMs:10,endMs:600},c,0),[]);
 assert.deepEqual(p.step(command,c,40),[{type:'cancel',turnId:1,reason:'confirmed_speech'}]);
 assert.deepEqual(p.step(command,listening,50),[]);
 assert.equal(asksToYield(command.text,true),true);
 assert.equal(asksToYield('Стой, подожди, как у тебя дела?',true),false);
 p.step({...b,type:'vad',phase:'start',audioMs:7150},listening,190);
 p.step({...b,type:'vad',phase:'stop',audioMs:8140},listening,1180);
 const text='Стой, подожди, как у тебя дела?';
 const endpoint={...b,type:'endpoint' as const,text,reason:'smart_turn' as const,audioMs:8400};
 assert.deepEqual(p.step(endpoint,listening,1470),[{type:'submit',text,utteranceId:1}]);
 assert.deepEqual(p.step(endpoint,listening,1475),[]);
});

test('Tatiana releases a transcript-only stop with no endpoint without asking to repeat',()=>{
 const p=tatianaPolicy(),listening={...c,output:'idle' as const};
 const command={...b,type:'transcript' as const,text:'Стой, подожди!',stable:false,confidence:null,startMs:6300,endMs:6900};
 assert.deepEqual(p.step(command,c,40),[{type:'cancel',turnId:1,reason:'confirmed_speech'}]);
 assert.deepEqual(p.step({...b,type:'empty_turn'},listening,300),[]);
 assert.equal(p.userActive,false);
 p.reset();
 p.step(command,c,40);
 assert.deepEqual(p.step({type:'tick'},listening,6040),[]);
 assert.equal(p.userActive,false);
});

test('Tatiana pauses on an ordinary interim and cancels once on confirmed speech',()=>{
 const p=tatianaPolicy();
 p.step({...b,type:'vad',phase:'start'},c,0);
 assert.deepEqual(p.step({...b,type:'transcript',text:'А как',stable:false,confidence:null,startMs:6810,endMs:7390,audioMs:7520},c,520),[{type:'pause',turnId:1}]);
 assert.deepEqual(p.step({type:'tick'},c,1250),[]);
 const text='А как это работает на практике?';
 assert.deepEqual(p.step({...b,type:'transcript',text,stable:true,confidence:null,startMs:6810,endMs:8410,audioMs:8510},c,1510),[{type:'cancel',turnId:1,reason:'confirmed_speech'}]);
 const endpoint={...b,type:'endpoint' as const,text,reason:'smart_turn' as const,audioMs:8900};
 assert.deepEqual(p.step(endpoint,{...c,output:'idle'},1900),[{type:'submit',text,utteranceId:1}]);
});

test('Tatiana treats a short acknowledgment as listening and preserves guest authorization',()=>{
 const p=tatianaPolicy(),monologue={...c,replyHasQuestion:false};
 const feedback={...b,type:'transcript' as const,text:'Угу',stable:false,confidence:null,startMs:7000,endMs:7260,audioMs:7300};
 p.step({...b,type:'vad',phase:'start'},monologue,0);
 assert.deepEqual(p.step(feedback,monologue,300),[]);
 p.reset();
 const pending={...monologue,addressPending:true};
 assert.deepEqual(p.step({...feedback,text:'Стой, подожди'},pending,300),[{type:'pause',turnId:1}]);
 assert.deepEqual(p.step({...b,type:'address_background'},pending,600),[{type:'resume',turnId:1}]);
});

test('address routing holds recognized speech until a verdict without cancelling on VAD',()=>{
 const p=new ConversationPolicy(),pending={...c,addressPending:true};
 p.step({...b,type:'vad',phase:'start'},pending,0);
 assert.deepEqual(p.step({type:'tick'},pending,200),[{type:'pause',turnId:1}]);
 assert.deepEqual(p.step({...b,audioMs:7600,type:'transcript',text:'Маша передай воду',stable:true,confidence:1,startMs:7000,endMs:7500},pending,600),[]);
 assert.deepEqual(p.step({type:'tick'},pending,1200),[]);
 assert.deepEqual(p.step({type:'tick'},pending,8000),[]);
 p.step({...b,type:'vad',phase:'stop'},pending,9500);
 assert.deepEqual(p.step({...b,type:'empty_turn'},pending,9600),[{type:'resume',turnId:1}]);
});
test('phantom interim pauses and empty turn resumes same greeting',()=>{
 const p=new ConversationPolicy();assert.deepEqual(p.step({...b,type:'vad',phase:'start'},c,0),[]);
 assert.deepEqual(p.step({...b,type:'transcript',text:'Привет.',stable:false,confidence:.7,startMs:7000,endMs:7300},c,630),[{type:'pause',turnId:1}]);
 p.step({...b,audioMs:7800,type:'vad',phase:'stop'},c,800);
 assert.deepEqual(p.step({...b,type:'empty_turn'},c,1501),[{type:'resume',turnId:1}]);
 assert.deepEqual(p.step({...b,type:'endpoint',text:'Привет.',reason:'smart_turn'},c,1600),[]);
});
test('Russian hints preserve short answers',()=>{
 for(const s of ['Нет','Завтра','Абинск','А по цене что?'])assert.equal(russianTurnHint(s),'complete');
 for(const s of ['Мне из','Хочу поехать в','Скажите, пожалуйста'])assert.equal(russianTurnHint(s),'incomplete');
 assert.equal(russianTurnHint('Секунду, сейчас посмотрю'),'wait');assert.equal(russianTurnHint('Здравствуйте'),'opening');
});
test('stable without acoustic overlap cannot destroy speech',()=>{
 const p=new ConversationPolicy();assert.deepEqual(p.step({...b,type:'transcript',text:'Стоп',stable:true,confidence:1,startMs:0,endMs:100},c,0),[]);
});

test('a late final from the recognizer submits the listening turn exactly once', () => {
 const p = new ConversationPolicy();
 const listening = {...c, output: 'idle' as const};
 p.step({...b, type: 'vad', phase: 'start'}, listening, 0);
 const transcript = { ...b, type: 'transcript' as const, confidence: null, startMs: null, endMs: null };
 for (const [at, text] of [[140,'у'],[380,'у нас'],[620,'у нас выпал'],[850,'у нас выпал снег']] as const) {
  p.step({...transcript, text, stable: false}, listening, at);
 }
 p.step({...b, type: 'vad', phase: 'stop'}, listening, 1100);
 p.step({type: 'tick'}, listening, 1850);
 const text = 'У нас выпал снег.';
 p.step({...transcript, text, stable: true}, listening, 2269);
 const endpoint = {...b, type: 'endpoint' as const, reason: 'smart_turn' as const, text};
 assert.deepEqual(p.step(endpoint, listening, 2270), [{type:'submit', text, utteranceId:1}]);
 assert.deepEqual(p.step(endpoint, listening, 2280), []);
});

test('listening releases empty and stalled turns, and ignores a superseded final', () => {
 const p = new ConversationPolicy();
 const listening = {...c, output: 'idle' as const};
 const vad = (id: number, phase: 'start'|'stop', at: number) =>
  p.step({...b, utteranceId: id, type:'vad', phase, audioMs: at}, listening, at);
 const final = (id: number, at: number) =>
  p.step({...b, utteranceId: id, type:'endpoint', reason:'smart_turn', text:'Есть ответ.'}, listening, at);
 vad(1, 'start', 0); vad(1, 'stop', 200);
 p.step({...b, type:'empty_turn'}, listening, 550);
 assert.equal(p.speechCandidate, false);
 vad(2, 'start', 700); vad(2, 'stop', 1000);
 p.step({type:'tick'}, listening, 8000);
 assert.equal(p.speechCandidate, false);
 assert.deepEqual(final(2, 8010), []);
 vad(3, 'start', 8100); vad(3, 'stop', 8400);
 vad(4, 'start', 8500);
 assert.deepEqual(final(3, 9000), []);
 assert.deepEqual(final(4, 9400), [{type:'submit', text:'Есть ответ.', utteranceId:4}]);
});
test('confirmed short answer is submitted once',()=>{
 const p=new ConversationPolicy();p.step({...b,type:'vad',phase:'start'},c,0);
 assert.deepEqual(p.step({...b,type:'transcript',text:'Нет',stable:true,confidence:null,startMs:null,endMs:null},c,300),[{type:'cancel',turnId:1,reason:'confirmed_speech'}]);
 const e={...b,type:'endpoint' as const,text:'Нет',reason:'smart_turn' as const};
 assert.deepEqual(p.step(e,c,600),[{type:'submit',text:'Нет',utteranceId:1}]);assert.deepEqual(p.step(e,c,700),[]);
});
test('no resume in continuing real activity',()=>{
 const p=new ConversationPolicy();p.step({...b,type:'vad',phase:'start'},c,0);
 p.step({...b,type:'transcript',text:'Хочу',stable:false,confidence:.8,startMs:null,endMs:null},c,200);
 assert.deepEqual(p.step({type:'tick'},c,1000),[]);
 assert.equal(p.step({type:'tick'},c,8200)[0]?.type,'error');
});

test('a noisy candidate does not close a later genuine acoustic start of same Pipecat turn',()=>{
 const p=new ConversationPolicy();p.step({...b,type:'vad',phase:'start'},c,0);p.step({...b,type:'vad',phase:'stop'},c,200);p.step({type:'tick'},c,1000);
 p.step({...b,audioMs:9000,type:'vad',phase:'start'},c,2000);
 const actions=p.step({...b,type:'transcript',text:'Абинск',stable:true,confidence:.9,startMs:9100,endMs:9500},c,2500);
 assert.ok(actions.some(a=>a.type==='cancel'));
});
test('closed submitted utterance cannot reopen on a late duplicated VAD',()=>{
 const p=new ConversationPolicy();p.step({...b,type:'vad',phase:'start'},c,0);
 p.step({...b,type:'endpoint',text:'Абинск',reason:'smart_turn'},c,500);
 assert.deepEqual(p.step({...b,type:'vad',phase:'start'},c,600),[]);
 assert.deepEqual(p.step({...b,type:'endpoint',text:'Абинск',reason:'smart_turn'},c,700),[]);
});
for(const duration of [31834,47018,90000])test(`a completed ${duration} ms utterance submits in full exactly once`,()=>{
 const p=new ConversationPolicy(),idle={...c,output:'idle' as const};
 p.step({...b,type:'vad',phase:'start',audioMs:0},idle,0);
 const text='Сначала расскажу про учебный проект. '+
  'Потом в том же разговоре объясню идею детективной игры. '.repeat(8)+'Что думаешь об этих двух вариантах?';
 // Real speech produces growing hypotheses and pauses within one Smart Turn.
 for(let at=1000;at<duration;at+=1000){
  const partial=text.slice(0,Math.max(30,Math.floor(text.length*at/duration)));
  p.step({...b,type:'transcript',text:partial,stable:false,confidence:null,startMs:0,endMs:at,audioMs:at},idle,at);
  assert.deepEqual(p.step({type:'tick'},idle,at),[]);
  if(at%5000===0){
   p.step({...b,type:'vad',phase:'stop',audioMs:at},idle,at);
   assert.deepEqual(p.step({type:'tick'},idle,at+250),[]);
   p.step({...b,type:'vad',phase:'start',audioMs:at+400},idle,at+400);
  }
 }
 p.step({...b,type:'vad',phase:'stop',audioMs:duration},idle,duration);
 p.step({...b,type:'transcript',text,stable:true,confidence:null,startMs:0,endMs:duration,audioMs:duration+800},idle,duration+800);
 const endpoint={...b,type:'endpoint' as const,text,reason:'smart_turn' as const,audioMs:duration+802};
 assert.deepEqual(p.step(endpoint,idle,duration+802),[{type:'submit',text,utteranceId:1}]);
 assert.deepEqual(p.step(endpoint,idle,duration+803),[]);
});

test('a long utterance with an unfinished suffix waits for its continuation',()=>{
 const p=new ConversationPolicy(),idle={...c,output:'idle' as const};
 p.step({...b,type:'vad',phase:'start',audioMs:0},idle,0);
 const prefix='Объясню оба проекта, сначала расскажу про';
 p.step({...b,type:'vad',phase:'stop',audioMs:31000},idle,31000);
 assert.deepEqual(p.step({...b,type:'endpoint',text:prefix,reason:'smart_turn',audioMs:31800},idle,31800),[]);
 assert.deepEqual(p.step({type:'tick'},idle,32800),[]);
 p.step({...b,utteranceId:2,type:'vad',phase:'start',audioMs:33000},idle,33000);
 assert.deepEqual(p.step({type:'tick'},idle,34000),[]);
 p.step({...b,utteranceId:2,type:'vad',phase:'stop',audioMs:34500},idle,34500);
 assert.deepEqual(p.step({...b,utteranceId:2,type:'endpoint',text:'детективную игру.',reason:'smart_turn',audioMs:35000},idle,35000),
  [{type:'submit',text:prefix+' детективную игру.',utteranceId:2}]);
});

test('a long unfinished utterance still clarifies after its bounded continuation window',()=>{
 const p=new ConversationPolicy(),idle={...c,output:'idle' as const};
 p.step({...b,type:'vad',phase:'start',audioMs:0},idle,0);
 p.step({...b,type:'vad',phase:'stop',audioMs:31000},idle,31000);
 assert.deepEqual(p.step({...b,type:'endpoint',text:'Я рассказываю про',reason:'smart_turn',audioMs:31800},idle,31800),[]);
 assert.deepEqual(p.step({type:'tick'},idle,33800),[{type:'say',kind:'clarify'}]);
});

test('late transcript cannot age the next acoustic start into an immediate timeout',()=>{
 const p=new ConversationPolicy();const idle={...c,output:'idle' as const};
 p.step({...b,type:'transcript',text:'Два билета.',stable:true,confidence:.98,startMs:1000,endMs:1700},idle,0);
 assert.deepEqual(p.step({type:'tick'},idle,8000),[]);
 p.step({...b,type:'vad',phase:'start',audioMs:9800},idle,8008);
 assert.deepEqual(p.step({type:'tick'},idle,8023),[]);
 // Repeated activity/start signals cannot extend a genuine continuous watchdog.
 p.step({...b,type:'vad',phase:'activity',audioMs:10000},idle,9000);
 p.step({...b,type:'vad',phase:'start',audioMs:10200},idle,9500);
 assert.equal(p.step({type:'tick'},idle,16009)[0]?.type,'error');
});

test('silence between acoustic bursts does not count as continuous unconfirmed speech',()=>{
 const p=new ConversationPolicy();p.step({...b,type:'vad',phase:'start'},c,0);
 assert.deepEqual(p.step({...b,type:'vad',phase:'stop',audioMs:7500},c,7500),[{type:'pause',turnId:1}]);
 p.step({...b,type:'vad',phase:'start',audioMs:7800},c,7800);
 assert.deepEqual(p.step({type:'tick'},c,8100),[]);
});

test('presence during processing preserves the task even at stable transcript',()=>{
 const p=new ConversationPolicy(),c={turnId:7,output:'processing' as const,replyHasQuestion:false,muted:false};
 const b={v:1 as const,callId:'x',seq:1,utteranceId:1,audioMs:0};
 const actions=[...p.step({...b,type:'vad',phase:'start'},c,0),...p.step({...b,type:'transcript',text:'Алло?',stable:true,confidence:.99,startMs:0,endMs:300},c,300),...p.step({...b,type:'endpoint',text:'Алло?',reason:'smart_turn'},c,400)];
 assert.ok(actions.some(a=>a.type==='presence'));assert.equal(actions.some(a=>a.type==='cancel'||a.type==='submit'),false);
});
test('presence prefix growing into a correction does cancel and submit',()=>{
 const p=new ConversationPolicy(),c={turnId:7,output:'processing' as const,replyHasQuestion:false,muted:false};
 const b={v:1 as const,callId:'x',seq:1,utteranceId:1,audioMs:0};
 p.step({...b,type:'vad',phase:'start'},c,0);p.step({...b,type:'transcript',text:'Алло',stable:true,confidence:.99,startMs:0,endMs:300},c,300);
 const actions=[...p.step({...b,type:'transcript',text:'Алло, нет, я из Абинска',stable:true,confidence:.99,startMs:0,endMs:900},c,900),...p.step({...b,type:'endpoint',text:'Алло, нет, я из Абинска',reason:'smart_turn'},c,1000)];
 assert.ok(actions.some(a=>a.type==='cancel'));assert.ok(actions.some(a=>a.type==='submit'));
});

test('late stable backchannel can resume a statement, and answers a question',()=>{
 for(const asked of [false,true]){
  const p=new ConversationPolicy(), ctx={...c,replyHasQuestion:asked};
  p.step({...b,type:'vad',phase:'start'},ctx,0);
  p.step({...b,type:'transcript',text:'Угу',stable:false,confidence:null,startMs:null,endMs:null},ctx,160);
  p.step({...b,type:'vad',phase:'stop',audioMs:7350},ctx,350);
  const a=p.step({...b,type:'transcript',text:'Угу',stable:true,confidence:1,startMs:7050,endMs:7350},ctx,850);
  a.push(...p.step({...b,type:'endpoint',text:'Угу',reason:'smart_turn'},ctx,851));
  assert.equal(a.some(x=>x.type==='submit'),asked);
  assert.equal(a.some(x=>x.type==='cancel'),asked);
  assert.equal(a.some(x=>x.type==='resume'),!asked);
 }
});

test('a short laugh between clauses leaves time for the rest and submits only once',()=>{
 const p=new ConversationPolicy();
 const ctx:PolicyContext={...c,output:'idle',joinLaughter:true};
 p.step({...b,type:'vad',phase:'start'},ctx,0);
 p.step({...b,type:'vad',phase:'stop'},ctx,980);
 assert.deepEqual(p.step({...b,type:'endpoint',acousticCue:'laughter',text:'Знаешь что он решил',reason:'smart_turn'},ctx,1000),[]);
 p.step({...b,utteranceId:2,type:'vad',phase:'start'},ctx,1700);
 assert.deepEqual(p.step({type:'tick'},ctx,2350),[]);
 p.step({...b,utteranceId:2,type:'vad',phase:'stop'},ctx,2500);
 assert.deepEqual(p.step({type:'tick'},ctx,3900),[]);
 assert.deepEqual(p.step({...b,utteranceId:2,type:'endpoint',text:'открыть гостиницу',reason:'smart_turn'},ctx,5000),
  [{type:'submit',text:'Знаешь что он решил открыть гостиницу',utteranceId:2}]);
});

test('a short stop arriving two seconds after VAD stop still cancels the same reply',()=>{
 const p=new ConversationPolicy(),ctx={...c,replyHasQuestion:false};
 p.step({...b,type:'vad',phase:'start',audioMs:0},ctx,1000);
 p.step({...b,type:'vad',phase:'stop',audioMs:400},ctx,1400);
 p.step({type:'tick'},ctx,2200);
 const actions=p.step({...b,type:'transcript',text:'Стоп',stable:true,confidence:null,startMs:null,endMs:null},ctx,3400);
 actions.push(...p.step({...b,type:'endpoint',text:'Стоп',reason:'smart_turn'},ctx,3401));
 assert.ok(actions.some(a=>a.type==='cancel'));
 assert.ok(actions.some(a=>a.type==='submit'));
});

test('sustained VAD pauses before STT, empty turn resumes, late final cannot revive it',()=>{
 const p=new ConversationPolicy();
 p.step({...b,type:'vad',phase:'start'},c,0);
 assert.deepEqual(p.step({type:'tick'},c,180),[{type:'pause',turnId:1}]);
 p.step({...b,type:'vad',phase:'stop',audioMs:400},c,400);
 assert.deepEqual(p.step({...b,type:'empty_turn'},c,900),[{type:'resume',turnId:1}]);
 assert.deepEqual(p.step({...b,type:'endpoint',text:'Стоп',reason:'smart_turn'},c,1100),[]);
});

test('a command ending between timer ticks still pauses after sustained VAD',()=>{
 const p=new ConversationPolicy();
 p.step({...b,type:'vad',phase:'start'},c,0);
 assert.deepEqual(p.step({type:'tick'},c,160),[]);
 assert.deepEqual(p.step({...b,type:'vad',phase:'stop'},c,205),[{type:'pause',turnId:1}]);
 assert.deepEqual(p.step({type:'tick'},c,906),[{type:'resume',turnId:1}]);
 const final=p.step({...b,type:'transcript',text:'Стоп',stable:true,confidence:null,startMs:null,endMs:null},c,2500);
 assert.deepEqual(final,[{type:'cancel',turnId:1,reason:'confirmed_speech'}]);
});

test('an old candidate cannot cancel a different output turn',()=>{
 const p=new ConversationPolicy();
 p.step({...b,type:'vad',phase:'start'},c,0);
 const newer={...c,turnId:9};
 assert.deepEqual(p.step({...b,type:'transcript',text:'Стоп',stable:true,confidence:null,startMs:null,endMs:null},newer,300),[]);
 assert.deepEqual(p.step({...b,type:'endpoint',text:'Стоп',reason:'smart_turn'},newer,301),[]);
});

test('recovery resumes output without losing a delayed final, but final lifetime is finite',()=>{
 const p=new ConversationPolicy();
 p.step({...b,type:'vad',phase:'start'},c,0);
 p.step({type:'tick'},c,180);
 p.step({...b,type:'vad',phase:'stop'},c,400);
 assert.deepEqual(p.step({type:'tick'},c,1100),[{type:'resume',turnId:1}]);
 assert.equal(p.speechCandidate,true);
 assert.deepEqual(p.step({type:'tick'},c,6400),[]);
 assert.equal(p.speechCandidate,false);
 assert.deepEqual(p.step({...b,type:'endpoint',text:'Стоп',reason:'smart_turn'},c,6500),[]);
});

test('RU EN and mixed commands yield, content is preserved, punctuation cannot confirm speech',()=>{
 for(const text of ['Стоп.','Stop please!','Let me finish.','Wait, дай мне договорить'])assert.equal(asksToYield(text),true,text);
 for(const text of ['Can you stop the server?','Стоп кран сломался','Завтра','Tomorrow'])assert.equal(asksToYield(text),false,text);
 for(const text of ['Угу','Yeah','Uh-huh']){
  const p=new ConversationPolicy(),ctx={...c,replyHasQuestion:false};
  p.step({...b,type:'vad',phase:'start'},ctx,0);
  p.step({...b,type:'vad',phase:'stop'},ctx,300);
  assert.deepEqual(p.step({...b,type:'endpoint',text,reason:'smart_turn'},ctx,2300),[{type:'resume',turnId:1}]);
 }
 const p=new ConversationPolicy();p.step({...b,type:'vad',phase:'start'},c,0);
 assert.deepEqual(p.step({...b,type:'transcript',text:'...',stable:true,confidence:1,startMs:null,endMs:null},c,300),[]);
 assert.deepEqual(p.step({...b,type:'endpoint',text:'.',reason:'smart_turn'},c,400),[]);
});

test('diarized ASR words pause without VAD and only an addressed transcript may cancel',()=>{
 const p=new ConversationPolicy(),pending={...c,addressPending:true};
 const speech={...b,type:'transcript' as const,audioMs:2000,text:'Нет, ты меня слышишь?',stable:true,confidence:null,startMs:800,endMs:1800};
 assert.deepEqual(p.step(speech,pending,1000),[{type:'pause',turnId:1}]);
 assert.deepEqual(p.step({type:'tick'},pending,1100),[]);
 const accepted=p.step(speech,{...pending,addressPending:false},1200);
 assert.ok(accepted.some(a=>a.type==='cancel'));
 const final=p.step({...b,type:'endpoint',audioMs:2200,text:'Нет, ты меня слышишь?',reason:'smart_turn'},
  {...c,turnId:2,output:'idle'},1400);
 assert.deepEqual(final,[{type:'submit',text:'Нет, ты меня слышишь?',utteranceId:1}]);
});

test('ASR-only background recovers its queued reply and stale or empty text cannot pause',()=>{
 const p=new ConversationPolicy(),pending={...c,addressPending:true};
 for(const [text,startMs,endMs] of [['...',800,1800],['Маша',null,null],['Маша',0,100]] as const){
  assert.deepEqual(p.step({...b,type:'transcript',audioMs:10000,text,stable:true,confidence:null,startMs,endMs},pending,0),[]);
 }
 assert.deepEqual(p.step({...b,type:'transcript',audioMs:2000,text:'Маша, передай воду',stable:true,confidence:null,startMs:800,endMs:1800},pending,100),[{type:'pause',turnId:1}]);
 assert.deepEqual(p.step({...b,type:'empty_turn'},pending,400),[{type:'resume',turnId:1}]);
 assert.deepEqual(p.step({...b,type:'endpoint',text:'Маша, передай воду',reason:'smart_turn'},c,500),[]);
});

test('12 ms ASR lead from the Liora call pauses immediately but needs independent confirmation',()=>{
 const p=tatianaPolicy(),start={...b,type:'vad' as const,phase:'start' as const,audioMs:591940};
 const heard={...b,type:'transcript' as const,text:'Стой, подожди',stable:true,confidence:null,startMs:591600,endMs:591928,audioMs:592220};
 p.step(start,c,0);
 assert.deepEqual(p.step(heard,c,314),[{type:'pause',turnId:1}]);
 assert.deepEqual(p.step(heard,c,415),[]);
 assert.deepEqual(p.step({...heard,endMs:592655,audioMs:592876},c,936),[{type:'cancel',turnId:1,reason:'confirmed_speech'}]);
 p.reset();p.step(start,c,0);
 p.step(heard,c,314);
 assert.deepEqual(p.step({type:'tick'},c,1014),[{type:'resume',turnId:1}]);
 assert.deepEqual(p.step(heard,c,1015),[]);
 assert.deepEqual(p.step({...heard,text:'Сейчас',stable:false,endMs:592822,audioMs:593100},c,1160),[{type:'pause',turnId:1}]);
 assert.deepEqual(p.step({type:'tick'},c,2000),[]);
 assert.deepEqual(p.step({...b,type:'empty_turn'},c,2010),[{type:'resume',turnId:1}]);
 for(const patch of [{endMs:591899},{audioMs:592400},{text:'Ага'},{text:'...'},{confidence:.2},{startMs:591928}]){
   p.reset();p.step(start,c,0);
   assert.deepEqual(p.step({...heard,...patch},{...c,replyHasQuestion:false},305),[]);
 }
});

test('summary retains the actual first PCM hold and excludes the Jev clip',async()=>{
 const {TurnSummary}=await import('../src/turn-summary.ts');
 const summary=new TurnSummary();
 const record=(event:string,at:number,data:Record<string,number>={})=>summary.record('server',event,{turnId:3,...data},at);
 record('dialogue.submit',100,{utteranceId:2});
 record('audio.first_chunk',153,{segmentId:-1});
 record('policy.pause',230);
 summary.record('browser','playback.paused',{turnId:3},234);
 record('tts.first_pcm',310,{segmentId:0});
 record('output.wait_clip',320,{durationMs:10});
 record('policy.resume',553);
 record('output.wait_speech',553,{durationMs:233});
 record('audio.first_chunk',565,{segmentId:0});
 record('audio.first_chunk',605,{segmentId:1});
 record('dialogue.complete',707);
 for(let i=0;i<2200;i++)record('noise',708+i);
 const [row]=summary.snapshot().turns;
 assert.equal(row.pcmToSendMs,255);assert.equal(row.waitClipMs,10);assert.equal(row.waitSpeechMs,233);
 assert.equal(row.pauses,1);assert.equal(row.resumes,1);
 assert.equal(row.at['playback.paused']-row.at['policy.pause'],4);
});
