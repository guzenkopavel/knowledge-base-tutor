import { readConfig } from '../services/voice-api/src/config.ts';
import {createLlm,llmConfigured} from '../services/voice-api/src/providers/llm.ts';
import { connectDeepgram } from '../services/voice-api/src/providers/deepgram.ts';
import { ttsProvider } from '../services/voice-api/src/providers/tts.ts';
import { sttProvider } from '../services/voice-api/src/providers/stt.ts';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';
const config=readConfig();let failed=false;
async function check(name:string,configured:boolean,fn:()=>Promise<string>){
  if(!configured){console.log(`${name}: NOT CONFIGURED`);failed=true;return;}
  try{console.log(`${name}: ${await fn()}`);}catch(e){console.log(`${name}: FAILED — ${e instanceof Error?e.message:'connection error'}`);failed=true;}
}
await check(config.LLM_PROVIDER,llmConfigured(config),async()=>{
  const started=performance.now();const answer=await createLlm(config).chat([
    {role:'system',content:'Ответь по-русски одним словом: готово.'},{role:'user',content:'Проверка связи.'}],[],AbortSignal.timeout(10000));
  if(!answer.content)throw new Error('empty model response');return `MODEL RESPONDED (${Math.round(performance.now()-started)} ms)`;
});
const input=sttProvider(config);
await check(input.name,input.configured,async()=>{
  if(config.STT_PROVIDER !== 'deepgram'){
    try{
      const {stdout}=await promisify(execFile)('uv',['run','--locked','--directory','services/voice-input','python','-m','voice_input','--check-stt'],
        {timeout:12000});
      if(JSON.parse(stdout).ready!==true)throw new Error('Not ready');
    }catch{throw new Error(input.name + ': проверка распознавания не прошла.');}
    return config.STT_PROVIDER === 'vosk' ? 'LOCAL MODEL LOADED' : 'CONNECTION AUTHORIZED (speech accuracy not tested)';
  }
  const controller=new AbortController();let error='';
  const stt=await connectDeepgram({key:config.DEEPGRAM_API_KEY,model:config.DEEPGRAM_MODEL,sampleRate:16000,terms:[],
    signal:controller.signal,onEvent:event=>{if(event.kind==='error')error=event.text;}});
  try{for(let i=0;i<12;i++){stt.sendAudio(Buffer.alloc(2560));await new Promise(r=>setTimeout(r,80));}if(error)throw new Error(error);}
  finally{stt.close();controller.abort();}
  return 'STREAM ACCEPTED (silence only; speech accuracy not tested)';
});
const tts=ttsProvider(config);
await check(tts.model+' via '+tts.name,tts.configured,async()=>{
  let bytes=0;const started=performance.now();let first:number|undefined;
  const speech=await tts.openSpeech({key:tts.key,model:tts.model,voice:tts.voice,url:tts.url,instruction:tts.instruction,
    signal:AbortSignal.timeout(10000),onAudio:chunk=>{first??=performance.now()-started;bytes+=Buffer.from(chunk.pcm,'base64').length;},onSegmentEnd:()=>{}});
  speech.append('Здравствуйте! С чем могу помочь?');await speech.finish();
  if(!bytes)throw new Error('no audio');return `AUDIO RECEIVED (${bytes} bytes, first ${Math.round(first!)} ms; voice not yet listened to)`;
});
if(failed)process.exitCode=1;
