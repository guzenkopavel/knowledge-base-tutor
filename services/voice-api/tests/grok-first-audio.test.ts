import test from 'node:test';
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
import {openSpeech} from '../src/providers/grok-tts.ts';

const pcm=(body:BodyInit)=>new Response(body,{headers:{'content-type':'audio/pcm;rate=24000'}});
async function fixture(fetcher:typeof fetch){
  const events:string[]=[], audio:string[]=[], ends:number[]=[];
  const speech=await openSpeech({key:'test',voice:'liora',model:'grok-voice-tts',url:'https://test.invalid/tts',
    firstAudioRetryMs:35,conversationReply:true,signal:new AbortController().signal,
    onAudio:chunk=>audio.push(chunk.pcm),onSegmentEnd:id=>ends.push(id),trace:event=>events.push(event)},
    {language:'auto',speed:1,optimize_streaming_latency:1},fetcher);
  speech.append('Проверка.');
  return {speech,events,audio,ends};
}

for(const before of ['headers','pcm']){
  test('Grok retries a stall before '+before+' only after closing the first attempt',async()=>{
    let closed=false;
    const bodies:unknown[]=[];
    const {speech,events,audio,ends}=await fixture(async(_,init)=>{
      bodies.push(init!.body);
      if(bodies.length===1){
        if(before==='headers')return new Promise<Response>((_,reject)=>{
          init!.signal!.addEventListener('abort',()=>{closed=true;reject(init!.signal!.reason);},{once:true});
        });
        return pcm(new ReadableStream({start(c){c.enqueue(Uint8Array.of(7));},cancel(){closed=true;}}));
      }
      assert.ok(closed);
      return pcm(Uint8Array.of(1,2));
    });
    await speech.finish();
    assert.equal(bodies.length,2);
    assert.equal(bodies[0],bodies[1]);
    assert.deepEqual(audio,['AQI=']);
    assert.deepEqual(ends,[0]);
    assert.equal(events.filter(x=>x==='tts.retry').length,1);
  });
}
test('Grok never retries after a sample, even with a long playout stall or another segment',async()=>{
  let count=0;
  const {speech,audio,ends}=await fixture(async()=>{
    if(++count===2)await delay(80);
    return pcm(new ReadableStream({async start(c){
      c.enqueue(Uint8Array.of(1,2));await delay(80);c.close();
    }}));
  });
  speech.append('Ещё.');
  await speech.finish();
  assert.equal(count,2);assert.equal(audio.length,2);assert.deepEqual(ends,[0,1]);
});
test('Grok does not retry quota denial or call cancellation',async()=>{
  for(const cancelled of [false,true]){
    let count=0;
    const {speech,events}=await fixture(async()=>{
      count++;
      if(cancelled)return pcm(new ReadableStream());
      return new Response(null,{status:429});
    });
    const done=assert.rejects(speech.finish(),cancelled?/abort/i:/429/);
    if(cancelled){await delay(2);speech.close();}
    await done;
    assert.equal(count,1);assert.ok(!events.includes('tts.retry'));
  }
});
test('Grok stops at two attempts even on failure',async()=>{
  let count=0;
  const {speech}=await fixture(async()=>++count===1?pcm(new ReadableStream()):new Response(null,{status:503}));
  await assert.rejects(speech.finish(),/503/);
  assert.equal(count,2);
});

for(const cancel of [false,true])test('Liora reads ahead within two seconds and drains in order, cancel='+cancel,{timeout:3000},async()=>{
  const controller=new AbortController();
  let release!:()=>void,readThird!:()=>void;
  const gate=new Promise<void>(resolve=>{release=resolve;});
  const third=new Promise<void>(resolve=>{readThird=resolve;});
  const output:number[]=[];
  let reads=0;
  const speech=await openSpeech({key:'test',voice:'liora',model:'grok-voice-tts',url:'https://test.invalid/tts',
    conversationReply:true,signal:controller.signal,
    onAudio:async chunk=>{
      output.push(Buffer.from(chunk.pcm,'base64')[0]);
      await gate;
    },onSegmentEnd:()=>output.push(-1)},
    {language:'auto',speed:1,optimize_streaming_latency:1},async()=>pcm(new ReadableStream({
      pull(c){
        c.enqueue(new Uint8Array(48000).fill(++reads));
        if(reads===3)readThird();
        if(reads===4)c.close();
      }
    },{highWaterMark:0})));
  speech.append('Проверка.');
  const done=speech.finish();
  try{
    await third;
    await delay(10);
    // Two seconds queued, one incoming packet waiting for space.
    assert.deepEqual(output,[1]);
    assert.equal(reads,3);
    if(cancel){controller.abort();await assert.rejects(done,/abort/i);}
  }finally{release();}
  if(!cancel)await done;
  await delay(0);
  assert.deepEqual(output,cancel?[1]:[1,2,3,4,-1]);
});
