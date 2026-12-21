import {spawn,type ChildProcess} from 'node:child_process';
import {randomBytes} from 'node:crypto';
import {resolve,dirname} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {readConfig} from '../services/voice-api/src/config.ts';
import {createVoiceServer,prepareAccounts} from '../services/voice-api/src/index.ts';
import type {Accounts} from '../services/voice-api/src/accounts.ts';
import {preparePersonalMemory,type PersonalMemoryRuntime} from '../services/voice-api/src/personal-memory-runtime.ts';
import {loadProject} from '../services/voice-api/src/project.ts';
import {ttsProvider} from '../services/voice-api/src/providers/tts.ts';
import {quotaGroup} from '../services/voice-api/src/providers/tts-budget.ts';
import {claimTtsOwner} from '../services/voice-api/src/providers/tts-owner.ts';
const root=resolve(dirname(fileURLToPath(import.meta.url)),'..');
export async function stopChild(child:ChildProcess){
 if(!child.pid||child.exitCode!==null||child.signalCode!==null)return;
 const signal=(s:NodeJS.Signals)=>{try{process.kill(-child.pid!,s);}catch{child.kill(s);}};
 await new Promise<void>(done=>{
  const kill=setTimeout(()=>signal('SIGKILL'),3000);
  child.once('exit',()=>{clearTimeout(kill);done();});signal('SIGTERM');
 });
}
export function waitWorkerReady(child:ChildProcess,timeoutMs=45000):Promise<void>{
 return new Promise((resolve,reject)=>{
  let buffer='';
  const clean=()=>{clearTimeout(timer);child.stdout?.off('data',data);child.off('exit',exit);child.off('error',error);};
  const fail=()=>{clean();reject(new Error('Не удалось запустить Pipecat. Выполните npm run voice:doctor.'));};
  const data=(chunk:Buffer)=>{
   buffer+=chunk.toString();if(buffer.length>16384){fail();return;}
   for(let at=buffer.indexOf('\n');at>=0;at=buffer.indexOf('\n')){
    const line=buffer.slice(0,at);buffer=buffer.slice(at+1);
    try{const event=JSON.parse(line);if(event.type==='ready'&&event.ready===true){clean();resolve();return;}}catch{}
   }
  };
  const exit=()=>fail(),error=()=>fail();const timer=setTimeout(fail,timeoutMs);
  child.stdout?.on('data',data);child.once('exit',exit);child.once('error',error);
 });
}
/** The speech worker needs speech credentials, never product or memory credentials. */
export function voiceWorkerEnvironment(env:NodeJS.ProcessEnv):NodeJS.ProcessEnv{
 const result={...env};
 for(const key of ['CHUTES_API_KEY','OPENROUTER_API_KEY','MISTRAL_API_KEY',
  'VOICE_MEMORY_PROVISION_TOKEN','VOICE_MEMORY_RUNTIME_TOKEN',
  'VOICE_PROFILE_PROVISION_TOKEN','VOICE_PROFILE_READ_TOKEN'])delete result[key];
 return result;
}
export async function startVoiceWorker(options:{env:NodeJS.ProcessEnv;port:string;onExit:(code:number|null)=>void}){
 const token=randomBytes(32).toString('hex');
 const workerRoot=resolve(root,'services/voice-input');
 const workerEnv=voiceWorkerEnvironment(options.env);
 let analysis:ChildProcess|undefined;
 if(options.env.VOICE_ANALYSIS_ENABLED==='1'){
  const analysisPort=options.env.VOICE_ANALYSIS_PORT??'4388';
  if(!/^\d+$/.test(analysisPort)||Number(analysisPort)<1024||Number(analysisPort)>65535)throw new Error('Invalid analysis port');
  analysis=spawn('uv',['run','--locked','python','-m','voice_analysis'],{cwd:resolve(root,'services/voice-analysis'),detached:true,
   env:{PATH:process.env.PATH,HOME:process.env.HOME,VOICE_INPUT_TOKEN:token,VOICE_ANALYSIS_PORT:analysisPort,
    ...(options.env.VOICE_ALIGNER_MODEL?{VOICE_ALIGNER_MODEL:options.env.VOICE_ALIGNER_MODEL}:{})},stdio:['ignore','pipe','inherit']});
  try{await waitWorkerReady(analysis,15000);workerEnv.VOICE_ANALYSIS_URL=`ws://127.0.0.1:${analysisPort}`;}
  catch{await stopChild(analysis);analysis=undefined;console.warn('Optional voice analysis unavailable; continuing with primary STT.');}
 }
 const worker=spawn('uv',['run','--locked','python','-m','voice_input'],{
  cwd:workerRoot,detached:true,env:{...workerEnv,VOICE_INPUT_TOKEN:token,VOICE_INPUT_PORT:options.port,PIPECAT_SMART_TURN_LOG_DATA:'0'},stdio:['ignore','pipe','inherit'],
 });
 let stopping=false;
 worker.once('exit',code=>{if(!stopping)options.onExit(code);});
 try{await waitWorkerReady(worker);}catch(e){stopping=true;await stopChild(worker);if(analysis)await stopChild(analysis);throw e;}
 return {token,stop:async()=>{stopping=true;await stopChild(worker);if(analysis)await stopChild(analysis);}};
}
export async function runVoice(){
 const config=readConfig();let app:ReturnType<typeof createVoiceServer>|undefined;
 const project=loadProject(config);
 const releaseOwner=await claimTtsOwner({kind:'api',groups:[...new Set([...project.configs.values()].map(c=>quotaGroup(ttsProvider(c).url,c.TTS_QUOTA_GROUP)))]});
 const voice={engine:config.VOICE_ENGINE,ready:config.VOICE_ENGINE==='legacy',model:config.VOICE_ENGINE==='pipecat'?'smart-turn-v3.2-cpu':null,error:null as string|null};
 let worker:Awaited<ReturnType<typeof startVoiceWorker>>|undefined;let accounts:Accounts|undefined;let stopping=false;
 let personalMemory:PersonalMemoryRuntime|undefined;
 const stop=async()=>{
  if(stopping)return;stopping=true;
  try{
   if(app)await app.close();
   else await Promise.allSettled([accounts?.close(),personalMemory?.close()]);
  }finally{try{await worker?.stop();}finally{await releaseOwner();}}
 };
 try{
 accounts=await prepareAccounts(config);
 personalMemory=await preparePersonalMemory(config,project);
 if(config.VOICE_ENGINE==='pipecat'){
  worker=await startVoiceWorker({port:new URL(config.PIPECAT_URL).port,env:{...process.env,MAX_CONCURRENT_CALLS:String(config.MAX_CONCURRENT_CALLS)},onExit:()=>{voice.ready=false;voice.error='Речевой движок остановлен';app?.voiceFailed('Локальный речевой движок остановлен. Перезапустите сервис.');process.exitCode=1;void stop();}});
  config.VOICE_INPUT_TOKEN=worker.token;voice.ready=true;
 }
   app=createVoiceServer(config,voice,{staticRoot:resolve(root,'apps/voice-web/dist'),accounts,personalMemory});
   await new Promise<void>((r,j)=>{app!.server.once('error',j);app!.server.listen(config.PORT,config.BIND_HOST,r);});}
 catch(e){await stop();throw e;}
 console.log(`Голос · http://127.0.0.1:${config.PORT} · ${config.VOICE_ENGINE}`);
 void app.warmup();
 for(const sig of ['SIGINT','SIGTERM'] as const)process.once(sig,()=>{void stop();});
 return {stop,voice};
}
if(process.argv[1]&&import.meta.url===pathToFileURL(resolve(process.argv[1])).href){
 runVoice().catch((error:Error)=>{console.error('Не удалось запустить голосовой стек.', error.message);process.exitCode=1;});
}
