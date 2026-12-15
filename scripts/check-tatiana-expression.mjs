// npm run build && node --import tsx scripts/check-tatiana-expression.mjs
// Offline Chrome regression. Optional WAV fixtures replace synthetic PCM, never contact providers.
import {createRequire} from 'node:module';
import {once} from 'node:events';
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
import {readFileSync, mkdtempSync, writeFileSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {readConfig} from '../services/voice-api/src/config.ts';
import {createVoiceServer} from '../services/voice-api/src/index.ts';
import {encodeClip,decodeClip} from '../services/voice-api/src/reaction-pack.ts';

const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH||'playwright');
const warm='[emotion="warm"]',happy='[emotion="happy"]';
const turns=[
  {user:'Полежать в сугробе.',header:'amused;pace:fast;reaction:short_laugh',
   text:['В сугробе — это оригинально.','Свежий снег или уже утоптанный?'],prefix:warm,strength:3,laugh:true},
  {user:'Я наконец закончила проект!',header:'happy;pace:fast;reaction:none',
   text:['Ого, ты закончила проект!'],prefix:happy,strength:3},
  {user:'Расскажи о своих планах.',header:'warm;pace:fast;reaction:none',
   text:['Так что всё-таки хотели обсудить?'],prefix:warm,strength:3}
];
// An optional replay uses the original direct API controls only to verify the audio path.
// These are NOT samples synthesized with the new parameters.
const replay=process.argv[2]==='--historical';
if(replay){
  turns[0].text.length=1;
  turns[1].text.push('Теперь можно выдохнуть и наконец-то отметить.');
  turns.length=2;
}
const expected=turns.flatMap(t=>t.text.map(text=>({input:t.prefix+text,expressiveness:t.strength})));
const pcm=expected.map((_,i)=>{
  if(process.argv[2]){
    const path=replay
      ? (i===0?'output/playwright/tatiana-first-segment/A2.wav':'output/playwright/tatiana-studio-wire/exact-http-studio-1.wav')
      : join(process.argv[2],(i+1)+'.wav');
    const clip=decodeClip(readFileSync(path),'');
    assert.equal(clip?.sampleRate,24000,path);
    const audio=Buffer.from(clip.pcm,'base64');
    // The Studio control contains two sentences in one WAV. Split at its silent boundary.
    if(replay&&i>0)return i===1?audio.subarray(0,1850*48):audio.subarray(1850*48);
    return audio;
  }
  return Buffer.alloc(24000,31+i);
});
const dir=mkdtempSync(join(tmpdir(),'tatiana-expression-'));
const manifest=JSON.parse(readFileSync('projects/voice-demo/project.json','utf8'));
manifest.defaultPersonaId='tatiana';
manifest.personas=manifest.personas.filter(v=>v.id==='tatiana');
for(const person of manifest.personas)person.phrasePack=resolve('projects/voice-demo',person.phrasePack);
const project=join(dir,'project.json');
writeFileSync(project,JSON.stringify(manifest),{mode:0o600});
const config=readConfig({PORT:'4354',LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'local',
 STT_PROVIDER:'grok',TTS_PROVIDER:'mistral',XAI_API_KEY:'local',MISTRAL_API_KEY:'local',
 GLM_VOICE_OUTPUT:'stream',JEV_MODE:'active',VOICE_EXPRESSION_MODE:'pilot',VOICE_JEV_CONTEXT:'1',
 MISTRAL_TTS_PRECONNECT:'0',MISTRAL_TTS_LOOP_GUARD:'1',WAITING_PHRASES_MODE:'off',VOICE_PROJECT_CONFIG:project});
const requests=[];
const original=globalThis.fetch;
globalThis.fetch=async (url,{body})=>{
  assert.equal(url,'https://api.mistral.ai/v1/audio/speech');
  const message=JSON.parse(body);
  const index=requests.length-1; // The first request is the greeting.
  requests.push(message);
  assert.ok(index<expected.length,"unexpected extra synthesis");
  const wav=encodeClip(index<0?Buffer.alloc(4800,121):pcm[index],24000);
  const stream=new ReadableStream({async start(c){
    for(let i=0;i<wav.length;i+=4800){
      c.enqueue(Buffer.from('data: '+JSON.stringify({type:'speech.audio.delta',audio_data:wav.subarray(i,i+4800).toString('base64')})+'\n\n'));
      if(!i)await delay(60);
    }
    c.enqueue(Buffer.from('data: {"type":"speech.audio.done"}\n\n'));c.close();
  }});
  return new Response(stream,{headers:{'Content-Type':'text/event-stream'}});
};
let input,turn;
const service=createVoiceServer(config,{engine:'pipecat',ready:true,model:'fixture',error:null},{
 staticRoot:'apps/voice-web/dist',callDependencies:{
  decision:async()=>({type:'choice',choice:'c01-ru',confidence:0.2,suitability:.72,cost:0}),
  voice:async o=>{input=o;return {sendAudio(){},mute(){},close(){}};},
  llm:{chat:async (_messages,_tools,_signal,delta)=>{
   assert.match(_messages[0].content,/Allowed paces: normal, slow\./);
   assert.doesNotMatch(_messages[0].content,/\bfast\b/);
   // Simulate a stale model response even though the current prompt no longer offers fast.
   const a='[[voice:'+turn.header+']]\n'+turn.text[0],b=turn.text[1]?' '+turn.text[1]:'';
   await delay(530);delta(a);
   if(b){await delay(100);delta(b);}
   return {role:'assistant',content:a+b};
  }},
  phrases:{get:()=>undefined}
 }
});
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--autoplay-policy=no-user-gesture-required','--mute-audio']});
try{
 service.server.listen(config.PORT,'127.0.0.1');await once(service.server,'listening');
 const page=await browser.newPage();
 page.setDefaultTimeout(5000);
 await page.addInitScript(()=>{
   navigator.mediaDevices.getUserMedia=async()=>new AudioContext().createMediaStreamDestination().stream;
   window.done=0;window.buffers=[];
   const start=AudioBufferSourceNode.prototype.start;
   AudioBufferSourceNode.prototype.start=function(at,...args){
     window.buffers.push({at,length:this.buffer.length,rate:this.buffer.sampleRate,samples:this.buffer.getChannelData(0)});
     return start.call(this,at,...args);
   };
   window.WebSocket=class extends WebSocket{
    constructor(...args){super(...args);this.addEventListener('message',e=>{
     const m=JSON.parse(e.data);
     if(m.type==='call_info')window.call=m.callId;
     if(m.type==='state')window.state=m.state;
    });}
    send(raw){if(typeof raw==='string'&&JSON.parse(raw).type==='playback_done')window.done++;super.send(raw);}
   };
 });
 const root='http://127.0.0.1:'+service.server.address().port;
 await page.goto(root);
 const click=name=>page.getByRole('button',{name,exact:true}).click();
 await click('Начать разговор');
 await page.waitForFunction(()=>window.done===1&&window.state==='listening');
 let seq=0,offset=0;
 for(const [i,scenario] of turns.entries()){
   turn=scenario;
   await page.evaluate(()=>window.buffers=[]);
   const send=fields=>input.onEvent({v:1,seq:++seq,callId:input.callId,utteranceId:i+1,audioMs:seq*100,...fields});
   send({type:'vad',phase:'start'});send({type:'vad',phase:'stop'});
   send({type:'endpoint',reason:'smart_turn',text:turn.user});
   await page.waitForFunction(n=>window.done===n&&window.state==='listening',i+2,{timeout:18000}).catch(async error=>{
     console.error('Requests',requests.map(r=>r.input),'state',await page.evaluate(()=>[window.state,window.done]));
     throw error;
   });
   const id=await page.evaluate(()=>window.call);
   const journal=await (await page.request.get(root+'/api/diagnostics/'+id)).json();
   const events=journal.events.filter(e=>e.detail.turnId===i+2);
   const clips=events.filter(e=>e.event==='jev.clip');
   const scheduled=await page.evaluate(()=>{
     let samples=[],maxGap=0,end;
     for(const b of window.buffers){
       if(end)maxGap=Math.max(maxGap,b.at-end);
       end=b.at+b.length/b.rate;
       for(const x of b.samples)samples.push(Math.round(x*32768));
     }
     return {samples,maxGap};
   });
   const main=Buffer.concat(pcm.slice(offset,offset+turn.text.length));
   const played=Buffer.from(Int16Array.from(scheduled.samples).buffer);
   const clipMs=(played.length-main.length)/48;
   const route=requests.slice(1+offset).map(({input,expressiveness,voice_id})=>{
     assert.equal(voice_id,'voice_3132');return {input,expressiveness};
   });
   console.log({route,clipMs,maxGapMs:Math.round(scheduled.maxGap*1000),samples:main.length/2});
   assert.deepEqual(route,expected.slice(offset,offset+turn.text.length));
   assert.equal(clips.length,turn.laugh?1:0);
   if(turn.laugh){
     assert.equal(clips[0].detail.action,'e04');assert.equal(clips[0].detail.reason,'glm');
   }
   assert.equal(clipMs,turn.laugh?560:0);
   assert.ok(scheduled.maxGap<1/24000,'No gaps longer than one sample');
   assert.ok(played.subarray(-main.length).equals(main),'Chrome must schedule the exact main PCM');
   assert.ok(!events.some(e=>['tts.repair','tts.pcm_loop','playback.underrun','tts.failure'].includes(e.event)));
   offset+=turn.text.length;
 }
 await click('Завершить');
 console.log('Chrome',browser.version(),replay?'historical PCM':process.argv[2]?'local fixtures':'synthetic PCM');
}finally{globalThis.fetch=original;await browser.close();await service.close();rmSync(dir,{recursive:true,force:true});}
