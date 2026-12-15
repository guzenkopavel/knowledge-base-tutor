import {readFile,writeFile} from 'node:fs/promises';
import {setTimeout as delay} from 'node:timers/promises';
import {startVoiceWorker} from './run-voice.ts';
import {connectPipecat} from '../services/voice-api/src/voice-input.ts';
const root=process.argv[2];if(!root)throw new Error('Corpus directory required');
const seconds=Number(process.argv[3]??600);if(!Number.isFinite(seconds)||seconds<10||seconds>600)throw new Error('10…600 seconds');
const result:{scope:string;seconds:number;profiles:unknown[]}={scope:'real-time private STT load only; no rendering, LLM or TTS capacity claim',seconds,profiles:[]};
const files=await Promise.all(['ru-story','en-story','mixed-story'].map(async id=>({id,pcm:(await readFile(root+'/'+id+'.wav')).subarray(44)})));
const worker=await startVoiceWorker({env:{...process.env,STT_PROVIDER:'whisper-mlx',VOICE_ANALYSIS_ENABLED:'0'},port:'4392',onExit:()=>{}});
try{
 for(const count of [1,3]){
  const rows:unknown[]=[];const controllers=Array.from({length:count},()=>new AbortController());
  const voices=await Promise.all(controllers.map(async(c,index)=>{
   const at=performance.now();
   return connectPipecat({url:'ws://127.0.0.1:4392',token:worker.token,callId:'load-'+count+'-'+index,sampleRate:24000,terms:[],signal:c.signal,acousticCues:true,liveLaughter:true,
    onEvent:e=>{if(e.type!=='metric')rows.push({session:index,receivedMs:Math.round(performance.now()-at),...e});}});
  }));
  const started=performance.now(),cycleSamples=24000*20;let packets=0,maxLag=0;
  for(let sample=0;sample<seconds*24000;sample+=480){
   const target=started+sample/24;maxLag=Math.max(maxLag,performance.now()-target);
   for(let index=0;index<count;index++){
    const cycle=Math.floor(sample/cycleSamples),fixture=files[(cycle+index)%files.length],offset=sample%cycleSamples-24000;
    const pcm=Buffer.alloc(960);
    if(offset>=0&&offset<fixture.pcm.length/2)fixture.pcm.copy(pcm,0,offset*2,Math.min(fixture.pcm.length,offset*2+960));
    voices[index].sendAudio(pcm,sample);packets++;
   }
   await delay(Math.max(0,started+(sample+480)/24-performance.now()));
  }
  for(const voice of voices)voice.close();for(const c of controllers)c.abort();
  result.profiles.push({sessions:count,packets,maxSendLagMs:Math.round(maxLag),rows});
  await writeFile('KnowledgeBase/SDD/changes/natural-conversation/inputs/load-stt.json',JSON.stringify(result,null,2)+'\n');
  console.log(JSON.stringify({sessions:count,packets,maxLag:Math.round(maxLag),events:rows.length}));await delay(1000);
 }
}finally{await worker.stop();}
