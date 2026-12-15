// Browser regression for the Jev playout gate. No external accounts or microphone.
// PLAYWRIGHT_PATH=... node --import tsx scripts/dialogue-reaction.mjs
import {createRequire} from 'node:module';
import {once} from 'node:events';
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
import {createVoiceServer} from '../services/voice-api/src/index.ts';
import {readConfig} from '../services/voice-api/src/config.ts';
import {speechQueue} from '../services/voice-api/src/providers/speech-queue.ts';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH||'playwright');
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--autoplay-policy=no-user-gesture-required']});
const url='http://127.0.0.1:4349';
async function control(mode,decisionMs,replyMs,ack=false,lines=1){
 const config=readConfig({PORT:'4349',LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'local',
   VOICE_PROJECT_CONFIG:'projects/voice-demo/project.json',XAI_API_KEY:'local',MISTRAL_API_KEY:'local',
   STT_PROVIDER:'grok',TTS_PROVIDER:'grok',JEV_MODE:'active',VOICE_TALKER_MODE:'off',
   VOICE_JEV_CONTEXT:ack?'1':'0',VOICE_JEV_DELAYED_ACK:ack?'1':'0',
   VOICE_EXPRESSION_MODE:'pilot',VOICE_JEV_TIMING:mode,GLM_VOICE_OUTPUT:'stream',
   VOICE_JEV_BASELINE:ack?'[]':JSON.stringify([{stage:'submit',route:'reasoner',load:1,samplesMs:Array(6).fill(1344)}])});
 const inputs=[];let decisions=0;
 const service=createVoiceServer(config,{engine:'pipecat',ready:true,model:'fixture',error:null},{
  staticRoot:'apps/voice-web/dist',callDependencies:{
   voice:async input=>{
    let samples=0,seq=0;
    inputs.push(fields=>input.onEvent({v:3,seq:++seq,callId:input.callId,utteranceId:1,audioMs:Math.round(samples/24),...fields}));
    return {version:3,sendAudio(buf){samples+=buf.length/2;},mute(){},close(){}};
   },
   llm:{chat:async (_messages,_tools,_signal,onText)=>{
    await delay(replyMs);
    const content=ack?'[[voice:neutral;reaction:none]]\nПроверим скорость ответа.':'[[voice:happy;reaction:none]]\nПоздравляю с экзаменом!';
    onText?.(content);return {role:'assistant',content};
   }},
   decision:async (_key,context)=>{
    decisions++;
    await delay(decisionMs);
    if(ack){
      assert.ok(context.candidates.every(c=>['neutral','feedback'].includes(c.cue)));
      const choice=context.candidates.find(c=>c.id==='c02-ru')?.id??'quiet';
      return {type:'choice',choice,confidence:.50,suitability:.60};
    }
    const choice=context.candidates.find(c=>c.id==='e04')?.id??'quiet';
    return {type:'choice',choice,confidence:1,suitability:1};
   },
   speech:async options=>speechQueue(options,async(text,segmentId,signal,emit)=>{
    signal.throwIfAborted();
    options.trace?.('tts.first_pcm',{segmentId});
    await emit({text,pcm:Buffer.alloc(9600).toString('base64'),sampleRate:24000,segmentId});
   },false,0,options.onSegmentEnd)
  }
 });
 const pages=await Promise.all(Array.from({length:lines},()=>browser.newPage()));
 try{
  service.server.listen(config.PORT,'127.0.0.1');await once(service.server,'listening');
  const wait=(page,n)=>page.waitForFunction(k=>window.done===k&&window.phase==='listening',n,{timeout:8000});
  await Promise.all(pages.map(async page=>{
   await page.addInitScript(()=>{
    navigator.mediaDevices.getUserMedia=async()=>new AudioContext().createMediaStreamDestination().stream;
    window.done=0;
    window.WebSocket=class extends WebSocket{
     constructor(...args){super(...args);this.addEventListener('message',e=>{
      const m=JSON.parse(e.data);
      if(m.type==='call_info')window.call=m.callId;
      if(m.type==='state')window.phase=m.state;
     });}
     send(data){if(typeof data==='string'&&JSON.parse(data).type==='playback_done')window.done++;super.send(data);}
    };
   });
   await page.goto(url);
   await page.getByRole('button',{name:'Настройки'}).click();
   await page.locator('#persona').selectOption('tatiana');
   await page.getByRole('button',{name:'Закрыть настройки'}).click();
   await page.getByRole('button',{name:'Начать разговор'}).click();
   await wait(page,1);
  }));
  assert.equal(inputs.length,lines);
  for(const event of inputs){
   event({type:'vad',phase:'start'});event({type:'vad',phase:'stop'});
   event({type:'endpoint',reason:'smart_turn',text:ack?'Почему ты отвечаешь с такой задержкой?':'Слушай, я сдал экзамен, который так долго готовил! Что скажешь?'});
  }
  const results=await Promise.all(pages.map(async page=>{
   await wait(page,2);
   const id=await page.evaluate(()=>window.call);
   const data=await (await page.request.get(url+'/api/diagnostics/'+id)).json();
   assert.equal(data.models.configuredJevContext,ack?'1':'0');
   assert.equal(data.models.configuredDelayedAck,ack?'1':'0');
   const [r]=data.turnsV1.turns;
   console.log(lines,mode,decisionMs,replyMs,r.outcome,r.decision,r.clips.map(c=>c.ms),r.clipPlayed,r.behindClipMs,r.at.content-r.at.submit);
   if(ack){
    assert.equal(r.load,lines);
    assert.equal(r.choice,'c02-ru');
    if(r.clipPlayed)assert.equal(r.behindClipMs,0);
   }
   assert.equal(r.outcome,'complete');
   assert.equal(r.clipPlayed,ack?replyMs>1200:decisionMs<700&&replyMs>400);
   if(ack)assert.equal(r.decision,replyMs>1200?'deferred_ack':'main_ready');
   if(decisionMs===840)assert.equal(r.decision,'too_late');
   if(replyMs===290)assert.equal(r.decision,'main_ready');
   if(mode==='active')assert.ok(r.clips.every(c=>c.ms<=700));
   if(r.clipPlayed)assert.equal(r.source,'jev');
   return r;
  }));
  assert.equal(decisions,lines);
  return results[0];
 } finally {await Promise.all(pages.map(page=>page.close()));await service.close();}
}
try{
 const original=await control('off',300,1100);
 const earlier=await control('active',300,1100);
 assert.ok(original.behindClipMs>0);
 assert.equal(earlier.behindClipMs,0);
 await control('active',840,1100);
 await control('active',200,290);
 await control('shadow',300,2100,true);
 await control('shadow',300,850,true);
 await control('shadow',300,2100,true,3);
 await control('shadow',300,850,true,3);
}finally{await browser.close();}
