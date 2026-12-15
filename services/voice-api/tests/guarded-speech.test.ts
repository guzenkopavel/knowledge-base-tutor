import {test} from 'node:test';
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
import {guardedSpeech} from '../src/providers/guarded-speech.ts';
import {PlaybackWindow} from '../src/playback-window.ts';
import {ttsProvider} from '../src/providers/tts.ts';
import {readConfig} from '../src/config.ts';
import {sharedTtsBudget} from '../src/providers/tts-budget.ts';
import {encodeClip} from '../src/reaction-pack.ts';

const clean=Buffer.alloc(14400);
let seed=22;
for(let i=0;i<clean.length;i+=2){
  seed=(Math.imul(seed,1664525)+1013904223)>>>0;
  clean.writeInt16LE(Math.round((seed/2**32-0.5)*(7000+6000*Math.sin(i/1160))),i);
}
const bad=Buffer.concat([clean,clean]);
const base={segmentId:1,signal:new AbortController().signal,remainingMs:()=>4300,claimRetry:()=>true};
test('capacity for repair requires current playback progress, no pause or cancellation',async()=>{
  for(const flow of [true,false]){
    const controller=new AbortController();
    const window=new PlaybackWindow(controller.signal,()=>{},undefined,flow);
    await window.write({sampleRate:24000,pcm:Buffer.alloc(192000).toString('base64'),segmentId:0,text:'test'});
    assert.equal(window.remainingMs(),0);
    window.progress(5000);assert.equal(window.remainingMs(),0);
    window.progress(250);assert.equal(window.remainingMs()>3500,flow);
    window.pause(true);assert.equal(window.remainingMs(),0);
    window.pause(false);controller.abort();assert.equal(window.remainingMs(),0);
  }
});
for(const mode of ['first','short','limit','busy','deadline','bad','silent','error','repair','cancel','slow'] as const){
  test('guard '+mode,{timeout:3500},async()=>{
    const sent:Buffer[]=[];
    const controller=new AbortController();
    let tries=0,held=4300,packetsBeforeCleanup=0;const marks:string[]=[];
    const run=guardedSpeech({...base,signal:controller.signal,segmentId:mode==='first'?0:1,
      remainingMs:()=>mode==='short'?600:held,claimRetry:()=>mode!=='busy',
      trace:(name,d)=>marks.push(name+':'+d?.phase)},
      async(signal,emit)=>{
        if(++tries===1){
          await emit(clean);await emit(clean);
          if(mode==='first'||mode==='short')assert.equal(sent.length,2,'never wait for end of stream');
          else assert.equal(sent.length,0);
          if(mode==='limit')await emit(Buffer.alloc(192000));
          if(mode==='deadline')held=500;
          return;
        }
        assert.equal(sent.length,0);
        if(mode==='cancel'){controller.abort();return;}
        if(mode==='error')throw Error('HTTP 429');
        if(mode==='silent'){await emit(Buffer.alloc(clean.length));return;}
        if(mode==='slow'){
          await delay(2000,undefined,{signal}).catch(()=>{});
          // Simulate delayed transport cleanup after the timeout.
          await delay(10);packetsBeforeCleanup=sent.length;
          signal.throwIfAborted();
        }
        await emit(mode==='bad'?bad:clean);
      },async b=>{sent.push(b);});
    if(mode==='cancel'){
      await assert.rejects(run,{name:'AbortError'});assert.equal(sent.length,0);return;
    }
    await run;
    if(mode==='slow')assert.equal(packetsBeforeCleanup,2);
    assert.equal(tries,['repair','bad','silent','error','slow'].includes(mode)?2:1);
    assert.deepEqual(Buffer.concat(sent),mode==='repair'?clean:mode==='limit'?Buffer.concat([bad,Buffer.alloc(192000)]):bad);
    assert.ok(marks.some(e=>e.startsWith('tts.pcm_loop:')));
  });
}
test('deadline flushes the original even during an idle SSE read and preserves order',{timeout:2500},async()=>{
  const sent:Buffer[]=[];
  await guardedSpeech({...base,remainingMs:()=>1560},async(_,emit)=>{
    await emit(clean);await delay(940);assert.equal(sent.length,1);
    await emit(clean);
  },async p=>{sent.push(p);});
  assert.deepEqual(Buffer.concat(sent),bad);
});

test('one re-synthesis for the entire HTTP answer, same voice, emotion, pace, text, slot and segment IDs',async t=>{
  const calls:string[]=[];const out:Buffer[][]=[[],[],[]];const finished:number[]=[];
  const group='endpoint:https://loop.test';
  t.mock.method(globalThis,'fetch',async (_url:string,init:RequestInit)=>{
    calls.push(String(init.body));
    assert.equal(sharedTtsBudget.state(group).running,1);
    const wav=encodeClip(calls.length===1||calls.length===3?clean:bad,24000);
    let s='';
    for(let i=0;i<wav.length;i+=1751)s+='data: '+JSON.stringify({type:'speech.audio.delta',audio_data:wav.subarray(i,i+1751).toString('base64')})+'\n\n';
    return new Response(s+'data: {"type":"speech.audio.done"}\n\n',{headers:{'Content-Type':'text/event-stream'}});
  });
  const session=await ttsProvider(readConfig({TTS_PROVIDER:'mistral'})).openSpeech({
    signal:base.signal,playoutRemainingMs:base.remainingMs,conversationReply:true,
    tone:'happy',pace:'fast',key:'fixture',model:'voxtral-mini-tts-3-0',voice:'voice_3132',url:'https://loop.test',
    onAudio(chunk){out[chunk.segmentId].push(Buffer.from(chunk.pcm,'base64'));},onSegmentEnd(id){finished.push(id);}
  });
  for(const phrase of ['Сначала.','Снова.','Последняя.']){session.append(phrase);await session.done;}
  await session.finish();
  assert.equal(calls.length,4);assert.equal(calls[1],calls[2]);
  assert.deepEqual(JSON.parse(calls[2]),{voice_id:'voice_3132',stream:true,response_format:'wav',model:'voxtral-mini-tts-3-0',expressiveness:3,
    input:'[emotion="happy"]Снова.'});
  assert.deepEqual(finished,[0,1,2]);assert.equal(sharedTtsBudget.state(group).running,0);
  assert.deepEqual(out.map(c=>Buffer.concat(c)),[clean,clean,bad]);
});

test('a late segment after cancellation cannot be revived by the guard',async()=>{
  const controller=new AbortController();
  const emitted:Buffer[]=[];
  await assert.rejects(guardedSpeech({...base,signal:controller.signal},async(_,emit)=>{
    await emit(clean);controller.abort();await emit(clean);
  },async p=>{emitted.push(p);}),{name:'AbortError'});
  assert.equal(emitted.length,0);
});
