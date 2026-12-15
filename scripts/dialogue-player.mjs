// npm run build && node --import tsx scripts/dialogue-player.mjs
// Local fault injection. No keys, real microphone, external providers or saved audio.
import {createRequire} from 'node:module';
import {once} from 'node:events';
import assert from 'node:assert/strict';
import {setTimeout as delay} from 'node:timers/promises';
import {readConfig} from '../services/voice-api/src/config.ts';
import {createVoiceServer} from '../services/voice-api/src/index.ts';
import {speechQueue} from '../services/voice-api/src/providers/speech-queue.ts';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_PATH||'playwright');
const config=readConfig({PORT:'4349',LLM_PROVIDER:'openrouter',OPENROUTER_API_KEY:'local',
 STT_PROVIDER:'grok',TTS_PROVIDER:'grok',XAI_API_KEY:'local',GLM_VOICE_OUTPUT:'whole',JEV_MODE:'off'});
const inputs=[];
const service=createVoiceServer(config,{engine:'pipecat',ready:true,model:'fixture',error:null},{
 staticRoot:'apps/voice-web/dist',
 callDependencies:{
  voice:async o=>{
   const state={o,samples:0,seq:0,turn:0};inputs.push(state);
   await delay(250);
   return {sendAudio(buf){state.samples+=buf.length/2;},mute(){},close(){}};
  },
  llm:{chat:async messages=>({role:'assistant',content:messages.at(-1).content.includes('long')?'long':'short'})},
  phrases:{get:()=>undefined},
  speech:async options=>speechQueue(options,async(text,segmentId,signal,emit)=>{
   const count=text==='long'?60:2;
   for(let i=0;i<count;i++){
    signal.throwIfAborted();
    await emit({text,pcm:Buffer.alloc(4800).toString('base64'),sampleRate:24000,segmentId});
   }
  },false,0,options.onSegmentEnd)
 }
});
const browser=await chromium.launch({channel:'chrome',headless:true,args:['--autoplay-policy=no-user-gesture-required']});
try{
 service.server.listen(config.PORT,'127.0.0.1');await once(service.server,'listening');
 const pages=[];
 for(let n=0;n<3;n++){
  const page=await browser.newPage();pages.push(page);
  await page.addInitScript(()=>{
   navigator.mediaDevices.getUserMedia=async()=>new AudioContext().createMediaStreamDestination().stream;
   window.before=0;window.done=0;window.stall=false;
   window.WebSocket=class extends WebSocket{
    constructor(...args){super(...args);this.addEventListener('message',e=>{
     const m=JSON.parse(e.data);
     if(m.type==='call_info')window.call=m.callId;
     if(m.type==='state'){window.state=m.state;if(m.inputReady)window.ready=true;}
     if(m.type==='error')window.failure=m.component;
    });}
    send(raw){
     const m=typeof raw==='string'?JSON.parse(raw):{};
     if(!window.ready&&(m.type==='input_audio'||typeof raw!=='string'))window.before++;
     if(window.stall&&['playback_progress','playback_done','playback_cursor','played'].includes(m.type))return;
     if(m.type==='playback_done')window.done++;
     super.send(raw);
    }
   };
  });
  await page.goto('http://127.0.0.1:'+config.PORT);
  await page.getByRole('button',{name:'Начать разговор'}).click({timeout:5000});
  await page.waitForFunction(()=>window.done===1&&window.state==='listening',null,{timeout:5000});
  assert.equal(await page.evaluate(()=>window.before),0);
 }
 function speak(n,text){
  const s=inputs[n],utteranceId=++s.turn;
  const event=fields=>s.o.onEvent({v:1,seq:++s.seq,callId:s.o.callId,utteranceId,audioMs:Math.round(s.samples/24),...fields});
  event({type:'vad',phase:'start'});event({type:'vad',phase:'stop'});
  event({type:'endpoint',reason:'smart_turn',text});
 }
 const wait=(n,k)=>pages[n].waitForFunction(done=>window.done>=done&&window.state==='listening',k,{timeout:10000});
 for(let round=0;round<2;round++){
  await pages[1].evaluate(stall=>window.stall=stall,round===1);
  speak(0,'long story');speak(1,'long story');speak(2,'short story');
  await Promise.all([wait(0,round+2),wait(2,round+2),round===0?wait(1,2):
    pages[1].waitForFunction(()=>window.failure==='dialogue',null,{timeout:7000})]);
 }
 await pages[1].evaluate(()=>window.stall=false);
 speak(1,'next story');await wait(1,3);
 for(let n=0;n<3;n++){
  const page=pages[n],id=await page.evaluate(()=>window.call);
  const journal=await (await page.request.get('http://127.0.0.1:'+config.PORT+'/api/diagnostics/'+id)).json();
  const outcomes=journal.turnsV1.turns.map(r=>r.reason==='player_timeout'?'stalled':r.outcome);
  console.log(n,outcomes,inputs[n].samples);
  assert.ok(inputs[n].samples>0);
  assert.deepEqual(outcomes,n===1?['complete','stalled','complete']:['complete','complete']);
 }
}finally{await browser.close();await service.close();}
