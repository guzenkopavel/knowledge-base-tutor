import {connectPipecat} from '../../services/voice-api/src/voice-input.ts';
import {courseLocal} from '../../services/voice-api/src/providers/course-local.ts';
import {randomUUID} from 'node:crypto';
import {setTimeout as wait} from 'node:timers/promises';

const token=process.env.VOICE_INPUT_TOKEN;
if(!token)throw Error('VOICE_INPUT_TOKEN required');
const url='ws://127.0.0.1:'+(process.env.VOICE_INPUT_PORT||'18564');
const stop=new AbortController();
const events:string[]=[];
let errors=0;
try {
  const input=await connectPipecat({callId:randomUUID(),sampleRate:24000,url,token,terms:[],signal:stop.signal,
    onEvent(e){
      if(e.type==='endpoint')events.push(e.text);
      if(e.type==='vad'&&e.phase!=='activity'||e.type==='empty_turn'||e.type==='endpoint')console.log(e.type,e.audioMs);
      if(e.type==='error')errors++;
    }});
  for(const [phrase,language] of [['Tea.','en'],['Can I have two towels please?','en'],['Повтори вопрос, пожалуйста.','ru'],['Скажи ещё раз, please.','ru']] as const){
    const audio=await courseLocal(phrase,language,stop.signal);
    const buf=Buffer.concat([Buffer.alloc(24000),audio,Buffer.alloc(48000*6)]);
    const before=events.length,t=performance.now();
    for(let i=0;i<buf.length;i+=1920){
      input.sendAudio(buf.subarray(i,i+1920));
      await wait(Math.max(0,t+i/48+40-performance.now()));
    }
    console.log({fixture:phrase,hypotheses:events.slice(before),ms:Math.round(performance.now()-t)});
    if(events.length===before)errors++;
  }
  if(errors)process.exitCode=1;
}finally{stop.abort();}
