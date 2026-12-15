import {readFile,writeFile} from 'node:fs/promises';import {setTimeout as delay} from 'node:timers/promises';
import {startVoiceWorker} from './run-voice.ts';import {connectPipecat} from '../services/voice-api/src/voice-input.ts';
const root=process.argv[2];if(!root)throw new Error('Corpus directory required');
const report:{scope:string;profiles:unknown[]}={scope:'actual PCM/MLX/Smart Turn, three concurrent private sessions per batch; synthetic boundaries, no human end-of-thought labels or rendered TTS',profiles:[]};
const corpus=JSON.parse(await readFile('KnowledgeBase/SDD/changes/natural-conversation/inputs/corpus.json','utf8'));
const ids=corpus.cases.filter((c:any)=>['pause','correction','long'].includes(c.kind)).map((c:any)=>c.id) as string[];
if(!ids.length)throw new Error('Missing corpus cases');
for(const mode of ['smart','text_aware']){
 const worker=await startVoiceWorker({env:{...process.env,STT_PROVIDER:'whisper-mlx',VOICE_ANALYSIS_ENABLED:'0',VOICE_EOU_MODE:mode},port:'4393',onExit:()=>{}});
 const rows:unknown[]=[];
 try{
  for(let repetition=0;repetition<3;repetition++)for(let at=0;at<ids.length;at+=3){
   await Promise.all(ids.slice(at,at+3).map(async id=>{
    const raw=(await readFile(root+'/'+id+'.wav')).subarray(44),pcm=Buffer.concat([Buffer.alloc(48000),raw,Buffer.alloc(6*48000)]),controller=new AbortController();const events:unknown[]=[];const begun=performance.now();
    const voice=await connectPipecat({url:'ws://127.0.0.1:4393',token:worker.token,callId:`eou-${mode}-${id}-${repetition}`,sampleRate:24000,terms:[],signal:controller.signal,
     onEvent:e=>{if(e.type!=='metric')events.push({...e,receivedMs:Math.round(performance.now()-begun)});},
     onHypothesis:e=>events.push({...e,receivedMs:Math.round(performance.now()-begun)})});
    const start=performance.now();
    for(let sample=0;sample<pcm.length/2;sample+=480){const frame=Buffer.alloc(960);pcm.copy(frame,0,sample*2,Math.min(pcm.length,(sample+480)*2));voice.sendAudio(frame,sample);await delay(Math.max(0,start+(sample+480)/24-performance.now()));}
    await delay(500);voice.close();controller.abort();rows.push({id,repetition,speechEndMs:1000+raw.length/48,events});
   }));
  }
 }finally{await worker.stop();}
 report.profiles.push({mode,rows});await writeFile('KnowledgeBase/SDD/changes/natural-conversation/inputs/eou-comparison.json',JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({mode,cases:rows.length}));
}
