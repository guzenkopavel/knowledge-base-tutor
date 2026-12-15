import test from 'node:test';
import assert from 'node:assert/strict';
import { CallJournal } from '../src/diagnostics.ts';

test('journal combines ordered events without storing PCM or configuration secrets',()=>{
  const journal=new CallJournal({stt:'nova-3'},4);
  journal.server({type:'audio',turnId:1,segmentId:0,pcm:Buffer.alloc(480).toString('base64'),sampleRate:24000,text:'Здравствуйте'});
  journal.server({type:'audio',turnId:1,segmentId:0,pcm:Buffer.alloc(480).toString('base64'),sampleRate:24000,text:'Здравствуйте'});
  journal.server({type:'segment_end',turnId:1,segmentId:0,text:'Здравствуйте'});
  journal.record('browser','playback.done',{turnId:1});
  const data=journal.snapshot();
  assert.deepEqual(data.events.map(e=>e.event),['audio.first_chunk','audio.segment_sent','segment_end','playback.done']);
  assert.equal(data.events[1].detail.bytes,960);
  assert.equal(JSON.stringify(data).includes('pcm'),false);
  journal.record('server','end',{});
  assert.equal(journal.snapshot().events.length,4);
  assert.equal(journal.snapshot().dropped,1);
});

test('microphone telemetry retains levels and counts, never the sound',()=>{
  const journal=new CallJournal({});
  journal.microphone(Buffer.from([255,127,0,0]));
  const data=journal.snapshot();
  assert.equal(data.input.frames,1);assert.equal(data.input.bytes,4);
  assert.ok(data.input.peak>0.99);assert.ok(data.input.lastAtMs>=0);
  assert.deepEqual(Object.keys(data.input).sort(),['bytes','frames','lastAtMs','peak']);
});

test('the model timeline survives other events and retains only server attribution metadata',()=>{
  const journal=new CallJournal({},2);
  journal.record('server','answer.model',{turnId:2,answerModel:'qwen/qwen3.5-9b',text:'private'});
  journal.record('server','answer.confirmed',{turnId:2,answerModel:'qwen/qwen3.5-9b',mode:'voice'});
  journal.record('server','answer.model_query',{turnId:3,answerTurnId:2,answerModel:'qwen/qwen3.5-9b',status:'confirmed'});
  journal.record('browser','answer.model',{turnId:3,answerModel:'untrusted'});
  journal.record('server','state',{state:'listening'});
  const snapshot=journal.snapshot();
  assert.deepEqual(snapshot.answerEvents.map(event=>event.detail),[
    {turnId:2,answerModel:'qwen/qwen3.5-9b'},
    {turnId:2,answerModel:'qwen/qwen3.5-9b',mode:'voice'},
    {turnId:3,answerTurnId:2,answerModel:'qwen/qwen3.5-9b',status:'confirmed'},
  ]);
});

test('dialogue trace whitelists decisions and excludes provider configuration',()=>{
 const journal=new CallJournal({llm:'test'});
 journal.record('server','domain.result',{turnId:3,revision:2,status:'outside_demo_coverage',from:'novorossiysk_av',to:'krasnodar_as_1',date:'2026-09-18',apiKey:'test-secret',authorization:'Bearer secret'});
 const data=journal.snapshot();assert.equal(data.events[0].detail.to,'krasnodar_as_1');assert.equal(data.events[0].detail.status,'outside_demo_coverage');assert.doesNotMatch(JSON.stringify(data),/apiKey|test-secret|Bearer/);
});

test('speaker decisions and accepted authors survive the bounded journal without raw evidence',()=>{
 const journal=new CallJournal({});
 journal.server({type:'speaker_state',enrolling:false,inputEpoch:2,primarySpeaker:0});
 journal.server({type:'speaker_turn',utteranceId:4,role:'guest',speakerId:1,decision:'background',reason:'semantic_address',speakerEvidence:{spans:[]}});
 journal.server({type:'transcript',role:'user',text:'Голос, привет',final:true,speaker:'Гость · S1'});
 const events=journal.snapshot().events;
 assert.equal(events[0].detail.primarySpeaker,0);assert.equal(events[0].detail.enrolling,false);
 assert.equal(events[1].detail.decision,'background');assert.equal(events[1].detail.speakerId,1);
 assert.equal(events[2].detail.speaker,'Гость · S1');
 assert.doesNotMatch(JSON.stringify(events),/speakerEvidence|spans/);
});

test('long input diagnostics retain the full input hash and length instead of pretending the preview is complete',()=>{
 const journal=new CallJournal({});
 journal.record('server','llm.input',{turnId:3,textLength:65536,textSha256:'a'.repeat(64),apiKey:'private'});
 const event=journal.snapshot().events[0];
 assert.deepEqual(event.detail,{turnId:3,textLength:65536,textSha256:'a'.repeat(64)});
});

test('native delivery diagnostics retain pace selection without retaining credentials',()=>{
 const journal=new CallJournal({});
 journal.record('server','tts.mistral_controls',{turnId:2,segmentId:0,requestedPace:'fast',appliedPace:'normal',fallbackReason:'policy',apiKey:'private'});
 assert.deepEqual(journal.snapshot().events[0].detail,{turnId:2,segmentId:0,requestedPace:'fast',appliedPace:'normal',fallbackReason:'policy'});
 journal.record('server','llm.delivery',{turnId:2,action:'happy',pace:'fast',status:'selected'});
 assert.equal(journal.snapshot().events[1].detail.pace,'fast');
});

test('turns survive event eviction, reject foreign playback and contain no text',()=>{
 const j=new CallJournal({},20);
 for(let id=1;id<=130;id++){
  const d={utteranceId:id,turnId:id,text:'PRIVATE',message:'PRIVATE',reason:'PRIVATE'};
  j.record('server','voice.endpoint',d);j.record('server','dialogue.submit',d);
  const started={...d,segmentId:0,measurementDelayMs:0,uncertaintyMs:20,sinceEndMs:800};
  j.record('browser','playback.started',started);
  j.record('server','audio.first_chunk',started);
  j.record('browser','playback.started',{...started,segmentId:1});
  if(id%2===0)j.record('browser','playback.started',started);
  j.record('server',id===129?'dialogue.failure':'dialogue.complete',d);
  j.record('browser','playback.started',started);
 }
 for(let i=0;i<2100;i++)j.record('server','microphone.received');
 const s=j.snapshot().turnsV1;
 assert.equal(s.dropped,2);assert.equal(s.turns.length,128);
 assert.equal(s.turns.at(-2)?.outcome,'failed');assert.equal(s.turns.at(-2)?.contentMs,null);
 assert.equal(s.turns.at(-1)?.contentMs,800);assert.ok(!JSON.stringify(s).includes('PRIVATE'));
});

test('twelve turns with clip, refusal and cancellation survive a long call',()=>{
 const j=new CallJournal({});
 for(let i=1;i<=12;i++){
  const d={utteranceId:i,turnId:i};
  for(const name of ['voice.vad','voice.transcript','voice.endpoint','dialogue.submit','llm.start','llm.first_group','tts.start','tts.budget','tts.request'])
   j.record('server',name,{...d,stable:true,durationMs:32});
  if(i===2){j.record('server','tts.headers',{...d,status:500});j.record('server','dialogue.failure',d);continue;}
  if(i===3){j.record('server','turn.interrupt',d);continue;}
  for(const segmentId of [-1,0]){
   if(segmentId===0)j.record('server','tts.first_pcm',d);
   j.record('server','audio.first_chunk',{...d,segmentId});
   j.record('browser','playback.started',{...d,segmentId,measurementDelayMs:1,uncertaintyMs:20,sinceEndMs:segmentId<0?510:1705,clipGapMs:295});
   j.record('browser','playback.segment_played',{...d,segmentId});
  }
  j.record('server','dialogue.complete',d);
 }
 for(let i=0;i<2100;i++)j.record('browser','microphone.summary',{});
 const {turns}=j.snapshot().turnsV1;
 assert.equal(turns.length,12);assert.equal(turns[1].reason,'http_500');assert.equal(turns[2].outcome,'interrupted');
 for(const r of turns.filter(r=>r.outcome==='complete')){
  assert.equal(r.firstAudioMs,510);assert.equal(r.contentMs,1705);assert.equal(r.gapMs,295);
  assert.equal(r.queueMs,32);assert.ok(r.at.stable<=r.at.submit);
 }
});

test('retains confirmed listener and initial retry timings after raw events roll over',()=>{
 const j=new CallJournal({},2);
 const d={utteranceId:1,turnId:2};
 j.record('server','voice.vad',d);
 j.record('browser','listener.started',d);
 const row=()=>j.snapshot().turnsV1.turns[0];
 assert.equal(row().at.listenerStarted,undefined);
 j.record('server','listener.clip',d);
 j.record('browser','listener.started',{utteranceId:2});
 assert.equal(row().at.listenerStarted,undefined);
 j.record('browser','listener.started',d);
 j.record('server','dialogue.submit',d);
 j.record('server','tts.request',d);
 j.record('server','tts.retry',{...d,segmentId:0,attempt:2});
 j.record('server','tts.request',d);
 j.record('server','dialogue.complete',d);
 assert.ok(row().at.listenerStarted>=row().at.listenerSent);
 assert.ok(row().at['tts.retry']>=row().at['tts.request']);
 assert.equal(row().synthesis,2);
 assert.equal(row().clipPlayed,false);
});

test('protected summary separates route, HTTP reader, player and Jev gaps across segments',()=>{
 const j=new CallJournal({},2,true), d={utteranceId:1,turnId:2};
 for(const event of ['voice.vad','voice.transcript','voice.endpoint','dialogue.submit'])j.record('server',event,d);
 const row=()=>j.snapshot().turnsV1.turns[0];
 j.record('server','talker.route',{...d,status:'reasoner',reason:'private-input'});
 assert.equal(row().talkerReason,'unknown');
 j.record('server','talker.route',{...d,status:'reasoner',reason:'outside_talker_scope'});
 j.record('server','tts.read_gap',{...d,durationMs:960});
 j.record('server','tts.read_gap',{...d,durationMs:300});
 j.record('server','tts.blocked',{...d,durationMs:80});
 for(const segmentId of [-1,0,1]){
   const detail={...d,segmentId};
   j.record('server','audio.first_chunk',detail);
   j.record('browser','playback.underrun',{...detail,gapMs:1200});
   j.record('browser','playback.started',{...detail,measurementDelayMs:1,uncertaintyMs:10,sinceEndMs:segmentId<0?300:1800,clipGapMs:1200});
 }
 assert.equal(row().maxIntraSegmentGapMs,0);
 j.record('browser','playback.underrun',{...d,segmentId:1,gapMs:931});
 assert.equal(row().maxIntraSegmentGapMs,931);
 assert.equal(row().maxReadGapMs,960);
 assert.equal(row().blockedMs,80);
 assert.equal(row().gapMs,1200);
 assert.equal(row().talkerReason,'outside_talker_scope');
 assert.ok(!JSON.stringify(j.snapshot()).includes('private-input'));
});
