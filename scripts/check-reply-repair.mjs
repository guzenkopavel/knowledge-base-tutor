// npm run build && node --import tsx scripts/check-reply-repair.mjs
// Local real-time Chrome. Synthetic mic, synthetic SSE, no audio outside the tab.
import {createRequire} from 'node:module';
import {once} from 'node:events';
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
import {readConfig} from '../services/voice-api/src/config.ts';
import {createVoiceServer} from '../services/voice-api/src/index.ts';
import {encodeClip} from '../services/voice-api/src/reaction-pack.ts';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH||'playwright');
const control=process.argv.includes('--control');
const config=readConfig({MISTRAL_TTS_LOOP_GUARD:control?'0':'1',PORT:'4354',LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'local',
 STT_PROVIDER:'grok',TTS_PROVIDER:'mistral',XAI_API_KEY:'local',MISTRAL_API_KEY:'local',
 GLM_VOICE_OUTPUT:'stream',JEV_MODE:'off',WAITING_PHRASES_MODE:'off'});
let seed=542;
function noise(length){
 const b=Buffer.alloc(length*2);
 for(let i=0;i<length;i++){
   seed=(Math.imul(seed,1664525)+1013904223)>>>0;
   b.writeInt16LE(Math.round((seed/2**32-0.5)*(5900+5000*Math.sin(i/532))),i*2);
 }
 return b;
}
const part=noise(7488),bad=Buffer.concat([part,part,noise(74880-14976)]);
const signals=[noise(4800),noise(147840),bad,noise(74880)];
const requests=[];
const original=globalThis.fetch;
globalThis.fetch=async (url,{body})=>{
 assert.equal(url,'https://api.mistral.ai/v1/audio/speech');
 const pcm=signals[requests.length];
 requests.push(JSON.parse(body));
 const wav=encodeClip(pcm,24000);
 const stream=new ReadableStream({async start(c){
   for(let i=0;i<wav.length;i+=4800){
     c.enqueue(Buffer.from('data: '+JSON.stringify({type:'speech.audio.delta',audio_data:wav.subarray(i,i+4800).toString('base64')})+'\n\n'));
     if(i===0)await delay(60);
   }
   c.enqueue(Buffer.from('data: {"type":"speech.audio.done"}\n\n'));c.close();
 }});
 return new Response(stream,{headers:{'Content-Type':'text/event-stream'}});
};
let input;
const service=createVoiceServer(config,{engine:'pipecat',ready:true,model:'fixture',error:null},{
 staticRoot:'apps/voice-web/dist',callDependencies:{
  voice:async o=>{input=o;return {sendAudio(){},mute(){},close(){}};},
  llm:{chat:async (_messages,_tools,_signal,delta)=>{
   const a='[[voice:warm]]\nДавай разберём это по порядку. ',b='Что бы ты хотела обсудить?';
   delta(a);await delay(100);delta(b);return {role:'assistant',content:a+b};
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
 const root='http://127.0.0.1:'+config.PORT;
 await page.goto(root);
 const click=name=>page.getByRole('button',{name,exact:true}).click();
 await click('Начать разговор');
 await page.waitForFunction(()=>window.done===1&&window.state==='listening');
 await page.evaluate(()=>window.buffers=[]);
 let seq=0;
 const send=fields=>input.onEvent({v:1,seq:++seq,callId:input.callId,utteranceId:1,audioMs:seq*100,...fields});
 send({type:'vad',phase:'start'});send({type:'vad',phase:'stop'});
 send({type:'endpoint',reason:'smart_turn',text:'Мне интересно, о чём сегодня поговорим?'});
 await page.waitForFunction(()=>window.done===2&&window.state==='listening',null,{timeout:14500});
 const id=await page.evaluate(()=>window.call);
 const journal=await (await page.request.get(root+'/api/diagnostics/'+id)).json();
 const events=journal.events.filter(e=>e.detail.turnId===2);
 const at=name=>events.find(e=>e.event===name)?.atMs;
 console.log('events',events.filter(e=>['tts.repair','tts.pcm_loop','playback.underrun','tts.failure'].includes(e.event)).map(e=>[e.event,e.detail]));
 assert.equal(requests.length,control?3:4);
 if(!control)assert.deepEqual(requests[2],requests[3]);
 assert.ok(at('audio.first_chunk')<at('tts.segment_done'));assert.equal(at('playback.underrun'),undefined);
 assert.equal(events.some(e=>e.event==='tts.repair'&&e.detail.phase==='replaced'),!control);
 assert.ok(!JSON.stringify(journal).includes('"pcm":'));
 const check=await page.evaluate(()=>{
   let worst=0;
   for(let i=1;i<window.buffers.length;i++){
    const prev=window.buffers[i-1];
    worst=Math.max(worst,Math.abs(window.buffers[i].at-prev.at-prev.length/prev.rate));
   }
   return {chunks:window.buffers.length,worstGapMs:worst*1000};
 });
 assert.equal(check.chunks,94);assert.ok(check.worstGapMs<0.01);
 await click('Настройки');
 assert.equal(await page.getByRole('button',{name:'Переслушать'}).isDisabled(),true);
 await click('Закрыть настройки');await click('Выключить микрофон');await click('Настройки');
 assert.equal(await page.getByRole('button',{name:'Переслушать'}).isEnabled(),true);
 await click('Закрыть настройки');await click('Завершить');await click('Настройки');await click('Переслушать');
 await page.waitForFunction(()=>window.buffers.length===95);
 const result=await page.evaluate(()=>{
   const replay=window.buffers.pop().samples;let i=0,mismatches=0;
   for(const chunk of window.buffers)for(const v of chunk.samples){if(v!==replay[i++])mismatches++;}
   return {samples:i,replay:replay.length,mismatches};
 });
 assert.deepEqual(result,{samples:222720,replay:222720,mismatches:0});
 await click('Остановить');await click('Удалить звук');
 assert.equal(await page.getByRole('button',{name:'Переслушать'}).count(),0);
 assert.equal(requests.length,control?3:4);
 console.log('Chrome OK',control?'control':'guard',check,result,{firstPcmToSendMs:at('audio.first_chunk')-at('tts.first_pcm'),
   firstAudioPlanMs:events.find(e=>e.event==='playback.scheduled')?.detail.startDelayMs});
}finally{globalThis.fetch=original;await browser.close();await service.close();}
