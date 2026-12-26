// Run against an isolated local Whisper sidecar. The ingress below is a
// synthetic authorization fixture. Synthesis and recognition are real.
import {once} from 'node:events';
import {setTimeout as delay} from 'node:timers/promises';
import assert from 'node:assert/strict';
import {WebSocket} from 'ws';
import {courseServer} from '../../services/voice-api/src/course-call.ts';
import {courseLocal} from '../../services/voice-api/src/providers/course-local.ts';
import {speakerFactory} from '../../services/voice-api/src/course-speaker.ts';
import {courseChannel} from '../../services/voice-api/src/course-channel.ts';
import type {CourseEvent, CourseOutput} from '@voice/voice-protocol/course-v2';

const token=process.env.VOICE_INPUT_TOKEN;
if(!token)throw Error('VOICE_INPUT_TOKEN required');
const origin='http://127.0.0.1:18650';
const events:CourseEvent[]=[];
const messages:CourseOutput[]=[];
const real=process.env.COURSE_PROBE_GRANT?{
  grant:JSON.parse(process.env.COURSE_PROBE_GRANT) as {callId:string;ticket:string},
  speech:JSON.parse(process.env.COURSE_PROBE_SPEECH||'{}') as {deliveryId:string;contentRev:string},
  channel:courseChannel(process.env.COURSE_SERVER||'',process.env.COURSES_VOICE_SECRET||''),
}:undefined;
const timings:number[]=[];
const server=courseServer({origin,port:0,inputUrl:'ws://127.0.0.1:'+(process.env.VOICE_INPUT_PORT||'18564'),
  inputToken:token,speaker:speakerFactory('.venv/cv-speaker/voice.onnx'),
  ingress:async()=>{throw Error('Unexpected v1');},
  liveIngress:async event=>{
    events.push(event);
    if(real){
      const start=performance.now();
      try{return await real.channel(event,AbortSignal.timeout(15000));}
      finally{timings.push(performance.now()-start);}
    }
    if(event.type==='course.v2.open'||event.type==='course.v2.lease')
      return {status:'accepted',scopeRev:'scope',generation:1,deliveryId:'delivery'};
    if(event.type==='course.v2.speak')
      return {status:'accepted',contentRev:'revision',protected:true,
        text:'Please consider the first example carefully. Then explain your reasoning in your own words.'};
    return {status:'accepted',intent:'clarify'};
  }});
await once(server,'listening');
const address=server.address();
assert.ok(address&&typeof address!=='string');
const client=new WebSocket('ws://127.0.0.1:'+address.port+'/course.v2',{origin});
const connected=once(client,'open');
const send=(value:unknown)=>client.send(JSON.stringify(value));
client.on('message',raw=>messages.push(JSON.parse(raw.toString())));
async function until(condition:()=>boolean,ms=30000){
  const limit=performance.now()+ms;
  while(!condition()){
    if(performance.now()>limit)throw Error('Timed out: '+JSON.stringify(messages.map(m=>m.type)));
    await delay(20);
  }
}
try{
  const pcm=await courseLocal('Please repeat the question.','en',AbortSignal.timeout(20000));
  await connected;
  send({type:'course.v2.open',callId:real?.grant.callId??'probe',ticket:real?.grant.ticket??'fixture'});
  await until(()=>messages.some(m=>m.type==='course.v2.ready'));
  send({type:'course.v2.mute',muted:false});
  send({type:'course.v2.speak',requestId:'request',deliveryId:real?.speech.deliveryId??'delivery',
    contentRev:real?.speech.contentRev??'revision'});
  await until(()=>messages.some(m=>m.type==='course.v2.audio'));
  const first=messages.find(m=>m.type==='course.v2.audio')!;
  assert.equal(first.type,'course.v2.audio');
  if(first.type!=='course.v2.audio')throw Error('Missing audio');
  send({type:'course.v2.played',requestId:first.requestId,playbackId:first.playbackId,
    segment:first.segment,playedSamples:Math.min(1200,Buffer.from(first.pcm,'base64').length/2)});
  // Feed actual synthesized learner speech through the microphone path in
  // real time, followed by silence for VAD and endpoint detection.
  const capture=Buffer.concat([Buffer.alloc(9600),pcm,Buffer.alloc(48000*4)]);
  const start=performance.now();
  for(let at=0;at<capture.length;at+=960){
    if(client.readyState!==WebSocket.OPEN)throw Error('Call closed');
    client.send(capture.subarray(at,at+960));
    await delay(Math.max(0,start+(at+960)/48-performance.now()));
  }
  await until(()=>events.some(e=>e.type==='course.v2.final'));
  const final=events.find(e=>e.type==='course.v2.final');
  assert.ok(final?.type==='course.v2.final'&&final.author==='verified'&&/repeat/i.test(final.text));
  assert.ok(messages.some(m=>m.type==='course.v2.interrupted'));
  const interrupted=messages.findIndex(m=>m.type==='course.v2.interrupted');
  assert.ok(!messages.slice(interrupted+1).some(m=>m.type==='course.v2.audio'));
  assert.equal(events.filter(e=>e.type==='course.v2.final').length,1);
  console.log(JSON.stringify({final,interrupted:true,
    playbackReceipts:events.filter(e=>e.type==='course.v2.playback').length,
    interruptedReceipts:events.filter(e=>e.type==='course.v2.interrupted').length,
    httpRequests:timings.length,maxHttpMs:timings.length?Math.round(Math.max(...timings)):null}));
}finally{client.terminate();server.close();}
