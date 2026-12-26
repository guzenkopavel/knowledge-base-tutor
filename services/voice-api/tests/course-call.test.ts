import test,{type TestContext} from 'node:test';
import {once} from 'node:events';
import {setTimeout as delay} from 'node:timers/promises';
import assert from 'node:assert/strict';
import {WebSocket} from 'ws';
import {courseServer} from '../src/course-call.ts';
import {courseOutput,type CourseEvent,type CourseOutput} from '@voice/voice-protocol/course-v1';
import type {VoiceEvent} from '../src/voice-input.ts';

const origin='http://127.0.0.1:18650';
const open={type:'course.v1.open',ticket:'single-use',callId:'call'};
async function fixture(t:TestContext,receipt?:Promise<void>,speak?:(n:number)=>unknown,lease?:Promise<void>){
  const events:CourseEvent[]=[],messages:CourseOutput[]=[];
  let revoked=false,speaks=0;
  let emit:(e:VoiceEvent)=>void=()=>assert.fail();
  const server=courseServer({origin,port:0,inputUrl:'',inputToken:'',
    ingress:async event=>{
      events.push(event);
      if(event.type==="course.v1.final")await receipt;
      if(event.type==='course.v1.lease')await lease;
      if(revoked)throw Error('Revoked');
      if(event.type==='course.v1.open'||event.type==='course.v1.lease')return {status:'accepted',scopeRev:'r',generation:1,deliveryId:'card'};
      if(event.type==='course.v1.speak')return speak?speak(++speaks):{status:'accepted',contentRev:'v1',text:'First. Second.',protected:false};
      return {status:'accepted'};
    },
    connect:async options=>{
      emit=options.onEvent;
      return {version:2,sendAudio(){},mute(){},close(){}};
    },
    synthesize:async()=>Buffer.alloc(speak?7000:70000),
  });
  await once(server,'listening');
  const address=server.address();
  assert.ok(address&&typeof address!=='string');
  const url='ws://127.0.0.1:'+address.port+'/course.v1';
  const client=new WebSocket(url,{origin});
  t.after(()=>{client.terminate();server.close();});
  client.on('message',raw=>messages.push(courseOutput.parse(JSON.parse(raw.toString()))));
  const send=(data:unknown)=>client.send(JSON.stringify(data));
  async function until(predicate:()=>boolean){
    for(let n=0;n<200;n++){
      if(predicate())return;
      await delay(20);
    }
    assert.fail('Timed out');
  }
  await once(client,'open');send(open);await until(()=>messages.some(e=>e.type==='course.v1.ready'));
  return {events,messages,send,until,emit,url,client,revoke:()=>{revoked=true;}};
}
const base={callId:'call',v:1,seq:1,audioMs:1200,utteranceId:1} as const;
const start={...base,type:'vad',phase:'start'} as const;
const end={...base,type:'endpoint',reason:'smart_turn'} as const;

test('course socket rejects foreign origin and client-authored final',async t=>{
  const {url,client,send,events}=await fixture(t);
  const foreign=new WebSocket(url,{origin:'http://127.0.0.1:9999'});
  await once(foreign,'error');
  const closed=once(client,'close');
  send({type:'course.v1.final',author:'verified',text:'Tea'});
  await closed;
  assert.ok(!events.some(e=>e.type==='course.v1.final'));
});
test('VAD continuation replaces one draft, no submission on silence or partial',async t=>{
  const {emit,events,until}=await fixture(t);
  emit(start);
  emit({...base,type:'transcript',text:'Can I',stable:false,confidence:null,startMs:null,endMs:null});
  emit({...end,text:'Can I have one'});
  await delay(500);
  assert.ok(!events.some(e=>e.type==='course.v1.final'));
  emit({...start,utteranceId:2});emit({...end,utteranceId:2,text:'sorry, two towels?'});
  await until(()=>events.some(e=>e.type==='course.v1.final'));
  const finals=events.filter(e=>e.type==='course.v1.final');
  assert.equal(finals.length,1);assert.equal(finals[0].end,'uncertain');
  assert.equal(finals[0].text,'Can I have one sorry, two towels?');
  assert.equal(events.filter(e=>e.type==='course.v1.start').length,1);
});
test('playback requires continuous samples, complete sentence boundaries and one receipt',async t=>{
  const {send,messages,until,events}=await fixture(t);
  send({type:'course.v1.speak',deliveryId:'card'});
  await until(()=>messages.some(e=>e.type==='course.v1.audioEnd'));
  const packets=messages.filter(e=>e.type==='course.v1.audio');
  assert.equal(packets.length,4);
  assert.equal(Buffer.byteLength(packets[0].pcm,'base64'),48000);
  assert.equal(events.filter(e=>e.type==='course.v1.speak').length,1);
  const ack=(segment:number,playedSamples=Buffer.byteLength(packets[segment].pcm,'base64')/2)=>
    send({type:'course.v1.played',playbackId:packets[segment].playbackId,segment,playedSamples});
  ack(2);ack(0,25000);ack(0);ack(0);ack(1);ack(2);ack(3);ack(3);
  await until(()=>events.some(e=>e.type==='course.v1.playback'&&e.complete));
  const receipts=events.filter(e=>e.type==='course.v1.playback');
  assert.deepEqual(receipts.map(e=>[e.segment,e.spanEnd,e.complete]),[[0,0,false],[1,7,false],[2,7,false],[3,14,true]]);
});
test('interrupt cancels audio, stale playback and echo cannot reach submission',async t=>{
  const {send,messages,until,events,emit}=await fixture(t);
  send({type:'course.v1.speak',deliveryId:'card'});
  await until(()=>messages.some(e=>e.type==='course.v1.audio'));
  const audio=messages.find(e=>e.type==='course.v1.audio')!;
  emit(start);emit({...end,text:'First'});
  send({type:'course.v1.played',playbackId:audio.playbackId,segment:0,playedSamples:2400});
  await until(()=>messages.some(e=>e.type==='course.v1.final'));
  assert.ok(messages.some(e=>e.type==='course.v1.interrupted'));
  assert.ok(!events.some(e=>e.type==='course.v1.playback'));
  const final=events.find(e=>e.type==='course.v1.final');
  assert.equal(final?.author,'echo');assert.equal(final.text,'');
});
test('lease loss closes session and stops further microphone traffic',async t=>{
  const {client,revoke,emit,events}=await fixture(t);
  revoke();await once(client,'close');emit(start);
  assert.ok(!events.some(e=>e.type==='course.v1.start'));
});
test('a slow final does not let the next VAD obscure an accepted answer',async t=>{
  let release!:()=>void;
  const pending=new Promise<void>(resolve=>{release=resolve;});
  const {emit,events,until,messages}=await fixture(t,pending);
  emit(start);emit({...end,text:'Tea'});
  await until(()=>events.some(e=>e.type==='course.v1.final'));
  emit({...start,utteranceId:2});
  release();
  await until(()=>messages.some(e=>e.type==='course.v1.final'));
  assert.equal(messages.filter(e=>e.type==='course.v1.start').length,1);
});

const privateMessage={status:'accepted',contentRev:'v1',text:'First. Second.',protected:true};
test('private TTS rechecks every packet and stops before the second sentence when revoked',async t=>{
  // Initial read, two packets of the first sentence, second sentence authorization.
  const {send,messages,events,until}=await fixture(t,undefined,n=>n===4?{status:'stale'}:privateMessage);
  send({type:'course.v1.speak',deliveryId:'private'});
  await until(()=>messages.some(e=>e.type==='course.v1.interrupted'));
  const audio=messages.filter(e=>e.type==='course.v1.audio');
  assert.equal(audio.length,2);
  assert.equal(events.filter(e=>e.type==='course.v1.speak').length,4);
  assert.ok(!messages.some(e=>e.type==='course.v1.audioEnd'));
  send({type:'course.v1.played',playbackId:audio[0].playbackId,segment:0,playedSamples:2400});
  await delay(30);
  assert.ok(!events.some(e=>e.type==='course.v1.playback'));
});
for(const reason of ['revision','unavailable','downgrade','changed text']){
  test('private TTS cancels queued speech on '+reason,async t=>{
    const {send,messages,until}=await fixture(t,undefined,n=>{
      if(n!==3)return privateMessage;
      if(reason==='unavailable')throw Error('Denied');
      if(reason==='revision')return {...privateMessage,contentRev:'v2'};
      if(reason==='changed text')return {...privateMessage,text:'Other.'};
      return {...privateMessage,protected:false};
    });
    send({type:'course.v1.speak',deliveryId:'private'});
    await until(()=>messages.some(e=>e.type==='course.v1.interrupted'));
    assert.equal(messages.filter(e=>e.type==='course.v1.audio').length,1);
    assert.ok(!messages.some(e=>e.type==='course.v1.audioEnd'));
  });
}
test('private playback rechecks after flow control and confirms only the last acknowledged packet',async t=>{
  const {send,messages,events,until}=await fixture(t,undefined,()=>privateMessage);
  send({type:'course.v1.speak',deliveryId:'private'});
  const audio=()=>messages.filter(e=>e.type==='course.v1.audio');
  await until(()=>audio().length===2);
  await delay(50);
  assert.equal(audio().length,2);
  for(let i=0;i<4;i++){
    await until(()=>audio().length>i);
    const frame=audio()[i];
    send({type:'course.v1.played',playbackId:frame.playbackId,segment:i,playedSamples:Buffer.byteLength(frame.pcm,'base64')/2});
  }
  await until(()=>events.some(e=>e.type==='course.v1.playback'&&e.complete));
  assert.equal(events.filter(e=>e.type==='course.v1.speak').length,6);
  assert.deepEqual(events.filter(e=>e.type==='course.v1.playback').map(e=>e.complete),[false,false,false,true]);
});
test('pending lease blocks delivery, revocation prevents queued audio',async t=>{
  let finish!:()=>void;
  const lease=new Promise<void>(resolve=>{finish=resolve;});
  const {events,send,until,messages,revoke,client}=await fixture(t,undefined,undefined,lease);
  await until(()=>events.some(e=>e.type==='course.v1.lease'));
  send({type:'course.v1.speak',deliveryId:'card'});
  await delay(1050);
  assert.ok(!events.some(e=>e.type==='course.v1.speak'));
  const closed=once(client,'close');
  revoke();finish();
  await closed;
  assert.equal(events.filter(e=>e.type==='course.v1.lease').length,1);
  assert.ok(!events.some(e=>e.type==='course.v1.speak'));
  assert.ok(!messages.some(e=>e.type==='course.v1.audio'));
  assert.ok(messages.some(e=>e.type==='course.v1.error'&&e.code==='authority'));
});

import * as v2 from '@voice/voice-protocol/course-v2'
function deferred(){
  let resolve!:()=>void
  const promise=new Promise<void>(r=>{resolve=r})
  return {resolve,promise}
}
async function liveFixture(t:TestContext,block?:Promise<void>,receipt?:Promise<void>){
  const events:v2.CourseEvent[]=[], messages:v2.CourseOutput[]=[], languages:string[]=[]
  let emit:(e:VoiceEvent)=>void=()=>assert.fail()
  let revoked=false
  const server=courseServer({
    origin,port:0,inputUrl:'',inputToken:'',ingress:async()=>assert.fail(),
    liveIngress:async event=>{
      events.push(event)
      if(event.type==='course.v2.open'||event.type==='course.v2.lease')
        return {status:'accepted',scopeRev:'r',generation:1,deliveryId:'d'}
      if(event.type==='course.v2.speak'){
        if(revoked)return {status:'stale'}
        return {status:'accepted',contentRev:'h',text:'Верно. Tea.',protected:true,
          parts:[{text:'Верно.',lang:'ru',start:0,end:6},{text:'Tea.',lang:'en',start:7,end:11}]}
      }
      if(event.type==='course.v2.playback')await receipt
      return {status:'accepted'}
    },
    connect:async o=>{
      emit=o.onEvent
      return {version:2,sendAudio(){},mute(){},close(){}}
    },
    synthesize:async(_,lang)=>{
      languages.push(lang)
      if(languages.length===1)await block
      return Buffer.alloc(9600)
    },
  })
  await once(server,'listening')
  const address=server.address()
  assert.ok(address&&typeof address!=='string')
  const ws=new WebSocket('ws://127.0.0.1:'+address.port+'/course.v2',{origin})
  t.after(()=>{ws.terminate();server.close()})
  ws.on('message',raw=>messages.push(v2.courseOutput.parse(JSON.parse(raw.toString()))))
  const send=(e:unknown)=>ws.send(JSON.stringify(e))
  async function until(fn:()=>boolean){
    for(let i=0;i<300;i++){
      if(fn())return
      await delay(10)
    }
    assert.fail('Timed out waiting for live event')
  }
  await once(ws,'open')
  send({...open,type:'course.v2.open'})
  await until(()=>messages.some(e=>e.type==='course.v2.ready'))
  const speak=(requestId:string)=>send({type:'course.v2.speak',requestId,deliveryId:'d',contentRev:'h'})
  const stop=(requestId:string)=>send({type:'course.v2.stop',requestId})
  const audio=()=>messages.filter(e=>e.type==='course.v2.audio')
  const play=(i:number)=>send({type:'course.v2.played',requestId:'r',playbackId:audio()[i].playbackId,segment:i,playedSamples:2400})
  return {events,messages,languages,emit,ws,send,until,speak,stop,audio,play,revoke:()=>{revoked=true}}
}

test('v2 stop before PCM is terminal, delayed stop cannot cancel another request',async t=>{
  const blocked=deferred()
  const f=await liveFixture(t,blocked.promise)
  f.speak('old')
  await f.until(()=>f.languages.length===1)
  f.stop('old');f.speak('old');f.speak('r');f.stop('old')
  await f.until(()=>f.audio().length===2)
  blocked.resolve()
  f.play(1);f.play(0);f.play(0);f.play(1)
  await f.until(()=>f.audio().length===4)
  f.play(2);f.play(3)
  await f.until(()=>f.events.some(e=>e.type==='course.v2.playback'&&e.complete))
  assert.ok(f.audio().every(e=>e.requestId==='r'))
  assert.deepEqual(f.languages,['ru','ru','en'])
  assert.deepEqual(f.events.filter(e=>e.type==='course.v2.playback').map(e=>e.segment),[0,1,2,3])
  assert.equal(f.events.filter(e=>e.type==='course.v2.speak'&&e.requestId==='r').length,5)
  assert.equal(f.events.filter(e=>e.type==='course.v2.interrupted').length,1)
})

test('v2 queued cursor cannot stall input or bypass revocation',async t=>{
  const blocked=deferred()
  const f=await liveFixture(t,undefined,blocked.promise)
  f.speak('r')
  await f.until(()=>f.audio().length===2)
  f.play(0)
  await f.until(()=>f.audio().length===3)
  f.revoke();f.play(1)
  await f.until(()=>f.messages.some(e=>e.type==='course.v2.interrupted'))
  f.emit(start);f.emit({...end,text:'Two towels, please.'})
  await f.until(()=>f.messages.some(e=>e.type==='course.v2.final'))
  blocked.resolve()
  assert.equal(f.audio().length,3)
  const first=f.events.find(e=>e.type==='course.v2.start')
  assert.ok(first?.type==='course.v2.start' && first.seq===1)
})

test('v2 VAD during preparation aborts output before final, old ticket shape fails closed',async t=>{
  const blocked=deferred()
  const f=await liveFixture(t,blocked.promise)
  f.speak('r')
  await f.until(()=>f.languages.length===1)
  f.emit(start)
  await f.until(()=>f.messages.some(e=>e.type==='course.v2.interrupted'))
  blocked.resolve()
  f.speak('repeat')
  await f.until(()=>f.messages.some(e=>e.type==='course.v2.error'&&e.code==='stale'))
  const closed=once(f.ws,'close')
  f.send(open)
  await closed
  assert.equal(f.audio().length,0)
})

test('v2 does not verify a speaker from non-echo text alone',async t=>{
  const f=await liveFixture(t)
  f.emit(start)
  f.emit({...end,text:'A new learner answer.'})
  await f.until(()=>f.events.some(e=>e.type==='course.v2.final'))
  const final=f.events.find(e=>e.type==='course.v2.final')
  assert.ok(final?.type==='course.v2.final')
  assert.equal(final.author,'unknown')
  assert.equal(final.text,'')
})

test('v2 one 100 ms grant per packet, stop freezes prefix and replay needs a new request',async t=>{
  const f=await liveFixture(t)
  f.speak('r')
  await f.until(()=>f.audio().length===2)
  f.speak('r')
  const id=f.audio()[0].playbackId
  const cursor=(n:number)=>f.send({type:'course.v2.played',requestId:'r',playbackId:id,segment:0,playedSamples:n})
  cursor(2401)
  cursor(1600)
  f.stop('r')
  cursor(2400)
  f.play(1)
  f.speak('r')
  f.speak('new')
  await f.until(()=>f.audio().some(e=>e.requestId==='new'))
  await f.until(()=>f.events.some(e=>e.type==='course.v2.interrupted' && e.requestId==='r'))
  assert.ok(f.audio().every(e=>Buffer.byteLength(e.pcm,'base64')/2<=e.sampleRate/10))
  assert.equal(f.audio().filter(e=>e.requestId==='r').length,2)
  assert.equal(f.events.filter(e=>e.type==='course.v2.speak' && e.requestId==='r').length,3)
  assert.deepEqual(f.events.filter(e=>e.type==='course.v2.playback').map(e=>[e.playedSamples,e.complete]),[[1600,false]])
  assert.notEqual(f.audio().at(-1)?.playbackId,id)
  assert.equal(f.messages.filter(e=>e.type==='course.v2.speaking'&&e.requestId==='r').length,1)
})

test('v2 final local cursor does not turn a failed receipt into success',async t=>{
  let reject!:()=>void
  const receipt=new Promise<void>((_,fail)=>{reject=()=>fail(Error('Unavailable'))})
  const f=await liveFixture(t,undefined,receipt)
  f.speak('r')
  await f.until(()=>f.audio().length===2)
  f.play(0);f.play(1)
  await f.until(()=>f.audio().length===4)
  f.play(2);f.play(3)
  // A pong follows the preceding cursor frames on the same connection.
  const processed=once(f.ws,'pong')
  f.ws.ping()
  await processed
  await f.until(()=>f.events.some(e=>e.type==='course.v2.playback'))
  reject()
  await f.until(()=>f.messages.some(e=>e.type==='course.v2.error'&&e.code==='unavailable'))
  assert.equal(f.events.filter(e=>e.type==='course.v2.playback'&&e.complete).length,0)
})

import {spokenPhrases,speechReading} from '../src/course-live.ts'
test('spoken quantities keep decimals and units while cursors use the original text',()=>{
  const ru='Скорость 1,67 м/с, ускорение 2,5 м/с².'
  assert.equal(speechReading(ru,'ru'),
    'Скорость 1 запятая 6 7 метров в секунду, ускорение 2 запятая 5 метров в секунду в квадрате.')
  assert.equal(speechReading('Speed 1.67 m/s and 20 km/h.','en'),
    'Speed 1 point 6 7 meters per second and 20 kilometers per hour.')
  assert.equal(speechReading('5 км/с, 3 см/с, 2 м/с^3, 4 км/ч.','ru'),
    '5 км/с, 3 см/с, 2 м/с^3, 4 километров в час.')
  assert.equal(speechReading('5 cm/s, 2 mm/s, 3 m/s^3, 4 km/h.','en'),
    '5 cm/s, 2 mm/s, 3 m/s^3, 4 kilometers per hour.')
  assert.equal(spokenPhrases(ru).at(-1)?.end,[...ru].length)
})
test('mixed dialogue preserves negation, quantity, every code point and voice changes',()=>{
  const text='Нет, скажи two towels, пожалуйста. 🧑‍🎓 Не одно.'
  const phrases=spokenPhrases(text)
  assert.equal(phrases.map(p=>p.text).join(''),text)
  let offset=0
  for(const part of phrases){
    assert.equal([...text].slice(offset,part.end).join(''),part.text)
    offset=part.end
  }
  assert.deepEqual(phrases.slice(0,3).map(p=>p.voice),['ru','en','ru'])
})

test('paragraph whitespace and Markdown never become empty synthesis requests',()=>{
  const text='Первая строка.\n\n**Вторая** строка.\n\nПроверьте `x` и 1,67 м/с.'
  const phrases=spokenPhrases(text)
  assert.equal(phrases.map(p=>p.text).join(''),text)
  let start=0
  for(const phrase of phrases){
    assert.match(phrase.text,/[\p{L}\p{N}]/u)
    assert.equal([...text].slice(start,phrase.end).join(''),phrase.text)
    assert.match(speechReading(phrase.text,phrase.voice),/[\p{L}\p{N}]/u)
    start=phrase.end
  }
  assert.equal(speechReading('**Ответ** и `x`','ru'),'Ответ и x')
  assert.deepEqual(spokenPhrases('\n\n***'),[])
})

test('v2 next phrase is prepared locally, not issued before progress or a fresh check',async t=>{
  const blocked=deferred()
  const f=await liveFixture(t,undefined,blocked.promise)
  f.speak('r')
  await f.until(()=>f.audio().length===2)
  assert.deepEqual(f.languages,['ru','en'])
  await delay(260)
  assert.equal(f.audio().length,2)
  assert.equal(f.events.filter(e=>e.type==='course.v2.speak').length,3)
  f.play(0)
  await f.until(()=>f.audio().length===3)
  f.play(1)
  await f.until(()=>f.audio().length===4)
  assert.equal(f.events.filter(e=>e.type==='course.v2.playback').length,1)
  assert.equal(f.events.filter(e=>e.type==='course.v2.speak').length,5)
  blocked.resolve()
  f.play(2);f.play(3)
  await f.until(()=>f.events.some(e=>e.type==='course.v2.playback'&&e.complete))
})
