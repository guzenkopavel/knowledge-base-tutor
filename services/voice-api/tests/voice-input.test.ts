import test, {type TestContext} from 'node:test';
import assert from 'node:assert/strict';
import {WebSocketServer} from 'ws';
import {connectPipecat,voiceEventSchema,type VoiceEvent} from '../src/voice-input.ts';
import {CallJournal} from '../src/diagnostics.ts';
import {setImmediate as tick} from 'node:timers/promises';

for(const supported of [false,true])test(`diarization handshake ${supported?'preserves speaker evidence':'fails explicitly without capability'}`,async t=>{
 const server=new WebSocketServer({host:'127.0.0.1',port:0});await new Promise<void>(r=>server.once('listening',r));
 t.after(()=>{for(const ws of server.clients)ws.terminate();return new Promise<void>(r=>server.close(()=>r()));});
 const speakerEvidence={inputEpoch:7,speakers:[1],complete:true,overlap:false,confidence:.92,spans:[{speakerId:1,startMs:300,endMs:700}]};
 server.on('connection',ws=>ws.on('message',raw=>{
  const start=JSON.parse(raw.toString());assert.equal(start.diarization,true);
  ws.send(JSON.stringify({v:2,type:'ready',callId:'speakers',seq:1,audioMs:0,model:'smart-turn-v3.2-cpu',capabilities:{stableHypothesisV1:true,alignPlaybackV1:false,...(supported?{speakerDiarizationV1:true}:{})}}));
  if(supported)ws.send(JSON.stringify({v:2,type:'endpoint',callId:'speakers',seq:2,audioMs:800,utteranceId:1,text:'Voice, hello',reason:'smart_turn',speakerEvidence}));
 }));
 const address=server.address();assert.ok(address&&typeof address!=='string');const events:VoiceEvent[]=[];
 const pending=connectPipecat({diarization:true,callId:'speakers',sampleRate:24000,terms:[],signal:new AbortController().signal,url:`ws://127.0.0.1:${address.port}`,token:'test',onEvent:e=>events.push(e)});
 if(!supported){await assert.rejects(pending,/не поддерживает диаризацию/);return;}
 const input=await pending;t.after(()=>input.close());await tick();
 const endpoint=events.find(e=>e.type==='endpoint');assert.ok(endpoint?.type==='endpoint');assert.deepEqual(endpoint.speakerEvidence,speakerEvidence);
});

async function audioInput(t:TestContext,{pause=false}={}){
 const wss=new WebSocketServer({host:'127.0.0.1',port:0});
 await new Promise<void>(r=>wss.once('listening',r));
 t.after(()=>{for(const ws of wss.clients)ws.terminate();return new Promise<void>(r=>wss.close(()=>r()));});
 const received:{startSample:number;pcm:string}[]=[];
 wss.on('connection',ws=>ws.on('message',raw=>{
  const command=JSON.parse(raw.toString());
  if(command.type==='start'){
   ws.send(JSON.stringify({v:2,type:'ready',model:'smart-turn-v3.2-cpu',callId:'audio',seq:1,audioMs:0,capabilities:{stableHypothesisV1:false,alignPlaybackV1:false}}));
   if(pause)ws.pause();
  }else if(command.type==='input_audio')received.push(command);
 }));
 const address=wss.address();assert.ok(address&&typeof address==='object');
 const events:VoiceEvent[]=[],journal=new CallJournal({});
 const input=await connectPipecat({callId:'audio',sampleRate:24000,terms:[],signal:new AbortController().signal,url:`ws://127.0.0.1:${address.port}`,token:'test',onEvent:e=>events.push(e),onTrace:(name,detail)=>journal.record('server',name,detail)});
 t.after(()=>input.close());
 return {input,events,journal,received};
}

test('clocked microphone packets reach a healthy sidecar in order without losing PCM',async t=>{
 const {input,events,received}=await audioInput(t);
 for(let i=0;i<100;i++)input.sendAudio(Buffer.alloc(960,i),i*480);
 for(let i=0;i<100&&received.length<100;i++)await new Promise(r=>setTimeout(r,5));
 assert.equal(received.length,100);assert.equal(events.some(e=>e.type==='error'),false);
 for(let i=0;i<100;i++){assert.equal(received[i].startSample,i*480);assert.deepEqual(Buffer.from(received[i].pcm,'base64'),Buffer.alloc(960,i));}
 assert.deepEqual(Object.keys(received[0]).sort(),['pcm','startSample','type','v']);
});

test('a stalled sidecar reports measured transport congestion exactly once and stays bounded',async t=>{
 const {input,events,journal}=await audioInput(t,{pause:true});
 for(let i=0;i<10000&&!events.some(e=>e.type==='error');i++)input.sendAudio(Buffer.alloc(960),i*480);
 const errors=events.filter(e=>e.type==='error');assert.equal(errors.length,1);
 assert.equal(errors[0].code,'overload');assert.match(errors[0].message,/Перегрузка аудиоканала/);
 const rejected=journal.snapshot().events.filter(e=>e.event==='voice.input_rejected');
 assert.equal(rejected.length,1);assert.equal(rejected[0].detail.reason,'transport_backpressure');
 assert.equal(rejected[0].detail.bytes,960);assert.equal(rejected[0].detail.version,2);
 assert.ok(Number(rejected[0].detail.bufferedBytes)>262144);
 assert.ok(Number(rejected[0].detail.bufferedBytes)<264000);
 assert.ok(Number(rejected[0].detail.frames)>0);
 assert.equal(rejected[0].detail.audioMs,Number(rejected[0].detail.frames)*20);
 assert.ok(Number(rejected[0].detail.elapsedMs)>=0);
 input.sendAudio(Buffer.alloc(960),0);
 assert.equal(events.filter(e=>e.type==='error').length,1);
 assert.doesNotMatch(JSON.stringify(journal.snapshot()),/"pcm"|test-token|Authorization/);
});

for(const [reason,pcm] of [['unaligned_pcm',Buffer.alloc(3)],['oversized_pcm',Buffer.alloc(131074)]] as const){
 test(`${reason} is a packet error, not STT transport overload`,async t=>{
  const {input,events,journal,received}=await audioInput(t);
  input.sendAudio(pcm,0);
  const error=events.find(e=>e.type==='error');assert.equal(error?.code,'protocol');
  assert.match(error?.message??'',/Неверный размер аудиопакета/);
  assert.equal(received.length,0);
  const rejected=journal.snapshot().events.find(e=>e.event==='voice.input_rejected');
  assert.equal(rejected?.detail.reason,reason);assert.equal(rejected?.detail.bytes,pcm.length);
 });
}
test('sidecar closing before ready rejects',async t=>{
 const wss=new WebSocketServer({host:'127.0.0.1',port:0,handleProtocols:()=>false});
 await new Promise<void>(r=>wss.once('listening',r));
 t.after(()=>new Promise<void>(r=>wss.close(()=>r())));
 wss.on('connection',ws=>ws.close());
 const address=wss.address();assert.ok(address&&typeof address==='object');
 await assert.rejects(connectPipecat({callId:'test',sampleRate:24000,terms:[],signal:new AbortController().signal,onEvent:()=>{},url:`ws://127.0.0.1:${address.port}`,token:'test-token'}));
});
test('event parser rejects foreign fields and nonfinite clock',()=>{
 assert.equal(voiceEventSchema.safeParse({v:1,callId:'x',seq:1,audioMs:Infinity,type:'ready',model:'smart-turn-v3.2-cpu'}).success,false);
});
test('replayed events are ignored and wrong call identity closes the input',async t=>{
 const wss=new WebSocketServer({host:'127.0.0.1',port:0,handleProtocols:()=>false});await new Promise<void>(r=>wss.once('listening',r));
 t.after(()=>{for(const c of wss.clients)c.terminate();return new Promise<void>(r=>wss.close(()=>r()));});
 let socket:any;wss.on('connection',ws=>{socket=ws;ws.once('message',()=>ws.send(JSON.stringify({v:1,type:'ready',model:'smart-turn-v3.2-cpu',callId:'x',seq:1,audioMs:0})));});
 const a=wss.address();assert.ok(a&&typeof a==='object');const events:any[]=[];
 const input=await connectPipecat({callId:'x',sampleRate:24000,terms:[],signal:new AbortController().signal,onEvent:e=>events.push(e),url:`ws://127.0.0.1:${a.port}`,token:'test'});
 t.after(()=>input.close());socket.send(JSON.stringify({v:1,type:'ready',model:'smart-turn-v3.2-cpu',callId:'x',seq:1,audioMs:0}));
 socket.send(JSON.stringify({v:1,type:'ready',model:'smart-turn-v3.2-cpu',callId:'other',seq:2,audioMs:0}));
 await new Promise(r=>setTimeout(r,30));assert.equal(events.filter(e=>e.type==='ready').length,1);assert.equal(events.at(-1).type,'error');
});

test('new sidecar negotiates v2 and keeps capabilities out of strict v1 events',async t=>{
 const wss=new WebSocketServer({host:'127.0.0.1',port:0,handleProtocols:offered=>offered.has('voice-input.v2')?'voice-input.v2':false});
 await new Promise<void>(r=>wss.once('listening',r));
 t.after(()=>{for(const ws of wss.clients)ws.terminate();wss.close();});
 wss.on('connection',ws=>ws.once('message',raw=>{
  const start=JSON.parse(raw.toString());assert.equal(start.v,2);
  ws.send(JSON.stringify({v:2,type:'ready',model:'smart-turn-v3.2-cpu',callId:'x',seq:1,audioMs:0,capabilities:{stableHypothesisV1:false,alignPlaybackV1:false}}));
 }));
 const a=wss.address();assert.ok(a&&typeof a==='object');
 const input=await connectPipecat({callId:'x',sampleRate:24000,terms:[],signal:new AbortController().signal,onEvent:e=>assert.equal(e.v,1),url:`ws://127.0.0.1:${a.port}`,token:'test'});
 assert.equal(input.capabilities?.alignPlaybackV1,false);input.close();
});

for(const v of [1,2])test(`v${v} receives complete large Unicode endpoint within the real WebSocket payload limit`,async t=>{
 const wss=new WebSocketServer({host:'127.0.0.1',port:0,handleProtocols:()=>v===2?'voice-input.v2':false});await new Promise<void>(r=>wss.once('listening',r));
 t.after(()=>{for(const socket of wss.clients)socket.terminate();return new Promise<void>(r=>wss.close(()=>r()));});
 const text='Я'.repeat(65530)+' КОНЕЦ',events:VoiceEvent[]=[],hypotheses:any[]=[];
 wss.on('connection',ws=>ws.once('message',()=>{
  const base={v,callId:'long',seq:1,audioMs:0};
  ws.send(JSON.stringify({...base,type:'ready',model:'smart-turn-v3.2-cpu',...(v===2?{capabilities:{stableHypothesisV1:true,alignPlaybackV1:false}}:{})}));
  // Match Python JSON's worst-case escaped Unicode representation, not just UTF-8.
  const send=(event:any)=>ws.send(JSON.stringify(event).replace(/[^\x00-\x7f]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0')));
  send({...base,seq:2,audioMs:200000,utteranceId:1,type:'endpoint',reason:'smart_turn',text});
  if(v===2)send({...base,seq:3,audioMs:200000,utteranceId:1,type:'hypothesis',inputEpoch:0,revision:1,text,stablePrefix:text,full:true,startMs:0,endMs:200000});
 }));
 const a=wss.address();assert.ok(a&&typeof a==='object');
 const input=await connectPipecat({callId:'long',sampleRate:24000,terms:[],signal:new AbortController().signal,url:`ws://127.0.0.1:${a.port}`,token:'test',onEvent:e=>events.push(e),onHypothesis:h=>hypotheses.push(h)});
 t.after(()=>input.close());
 for(let i=0;i<100&&(!events.some(e=>e.type==='endpoint')||(v===2&&!hypotheses.length));i++)await new Promise(r=>setTimeout(r,5));
 assert.equal(events.find(e=>e.type==='endpoint')?.text,text);assert.equal(events.some(e=>e.type==='error'),false);
 if(v===2){assert.equal(hypotheses[0]?.text,text);assert.equal(hypotheses[0]?.stablePrefix,text);}
});

test('v3 negotiates capture boundary and revision with v2 still offered',async t=>{
 const wss=new WebSocketServer({host:'127.0.0.1',port:0,handleProtocols:s=>s.has('voice-input.v2')&&s.has('voice-input.v3')?'voice-input.v3':false});
 await new Promise<void>(r=>wss.once('listening',r));
 t.after(()=>{for(const socket of wss.clients)socket.terminate();wss.close();});
 const boundary={inputEpoch:0,revision:1,endSample:2400,review:'shadow',reviewMs:670};
 wss.on('connection',ws=>ws.once('message',raw=>{
  assert.equal(JSON.parse(raw.toString()).v,3);assert.equal(JSON.parse(raw.toString()).earlyReview,'shadow');
  const common={callId:'v3',v:3,audioMs:105};
  ws.send(JSON.stringify({...common,type:'ready',seq:1,model:'smart-turn-v3.2-cpu',capabilities:{stableHypothesisV1:true,alignPlaybackV1:false}}));
  ws.send(JSON.stringify({...common,type:'endpoint',seq:2,utteranceId:1,reason:'smart_turn',text:'Hi',boundary}));
 }));
 const address=wss.address();assert.ok(address&&typeof address!=='string');const events:VoiceEvent[]=[];
 const input=await connectPipecat({callId:'v3',earlyReview:'shadow',sampleRate:24000,terms:[],signal:new AbortController().signal,url:'ws://127.0.0.1:'+address.port,token:'test',onEvent:e=>events.push(e)});
 t.after(()=>input.close());await tick();
 assert.deepEqual(events.find(e=>e.type==='endpoint')?.boundary,boundary);
});
