import {readFile,writeFile} from 'node:fs/promises';
import {setTimeout as delay} from 'node:timers/promises';
import {startVoiceWorker} from './run-voice.ts';
import {connectPipecat} from '../services/voice-api/src/voice-input.ts';
const root=process.argv[2];if(!root)throw new Error('Corpus directory required');
const worker=await startVoiceWorker({env:{...process.env,STT_PROVIDER:'whisper-mlx',VOICE_ANALYSIS_ENABLED:'0'},port:'4391',onExit:()=>{}});
const rows:unknown[]=[];
try{
 for(const cues of [false,true]){
  const controller=new AbortController(),start=performance.now();
  const voice=await connectPipecat({url:'ws://127.0.0.1:4391',token:worker.token,callId:'probe-'+cues,sampleRate:24000,terms:[],signal:controller.signal,
   acousticCues:cues,liveLaughter:cues,onEvent:e=>{rows.push({cues,receivedMs:Math.round(performance.now()-start),...e});},onTrace:(name,detail)=>rows.push({name,detail})});
  const wav=await readFile(root+'/ru-story.wav'),pcm=Buffer.concat([Buffer.alloc(48000),wav.subarray(44),Buffer.alloc(48000*5)]);
  for(let at=0;at<pcm.length;at+=960){voice.sendAudio(pcm.subarray(at,at+960),at/2);await delay(20);}
  await delay(1000);voice.close();controller.abort();await delay(500);
 }
}finally{await worker.stop();await writeFile('KnowledgeBase/SDD/changes/natural-conversation/inputs/input-probe.json',JSON.stringify(rows,null,2)+'\n');}
console.log(rows.filter((e:any)=>e.type!=='metric'));
