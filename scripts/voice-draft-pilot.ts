import {execFileSync} from 'node:child_process';import {writeFile} from 'node:fs/promises';import {setTimeout as delay} from 'node:timers/promises';
import {CallSession,type CallDependencies} from '../services/voice-api/src/call.ts';import {readConfig} from '../services/voice-api/src/config.ts';
import {createLlm} from '../services/voice-api/src/providers/llm.ts';import {ttsProvider} from '../services/voice-api/src/providers/tts.ts';
import {phraseText} from '../services/voice-api/src/waiting-phrases.ts';import type {VoiceInputOptions} from '../services/voice-api/src/voice-input.ts';
const key=(name:string)=>execFileSync('security',['find-generic-password','-s','local.golos.'+name,'-a','voice-api','-w'],{encoding:'utf8'}).trim();
const credentials={CHUTES_API_KEY:process.env.CHUTES_API_KEY||key('chutes'),OPENROUTER_API_KEY:process.env.OPENROUTER_API_KEY||key('openrouter')};
const leadMs=Number(process.argv[2]??1500),output=process.argv[3]??'KnowledgeBase/SDD/changes/natural-conversation/inputs/draft-pilot.json';
if(!Number.isInteger(leadMs)||leadMs<0||leadMs>5000)throw new Error('0…5000 ms lead');
const report:{scope:string;leadMs:number;rows:unknown[]}={scope:'real GLM/Sulafat provider component pilot with forced eligible hypotheses; no microphone, Jev or browser rendering; token cost is a character-based estimate, not billed usage',leadMs,rows:[]};
for(const mode of ['off','llm','llm_tts'] as const)for(const correction of [false,true])for(let repetition=0;repetition<3;repetition++){
 const config=readConfig({...process.env,...credentials,LLM_PROVIDER:'chutes',STT_PROVIDER:'whisper-mlx',VOICE_ENGINE:'pipecat',TTS_PROVIDER:'openrouter',OPENROUTER_TTS_MODEL:'google/gemini-3.8-flash-lite-tts',OPENROUTER_TTS_VOICE:'Sulafat',VOICE_PREEMPTIVE:mode,CONVFILL_MODE:'off',JEV_MODE:'off'});
 const actual=createLlm(config),tts=ttsProvider(config);let input!:VoiceInputOptions;
 const events:any[]=[],trace:any[]=[];let calls=0,cancelled=0,inputChars=0,outputChars=0,ttsChars=0,synthPcmMs=0;
 const begun=performance.now(),at=()=>Math.round(performance.now()-begun);
 const llm:CallDependencies['llm']={async chat(messages,tools,signal,onText,options){
  calls++;inputChars+=messages.reduce((n,m)=>n+m.content.length,0);const abort=()=>cancelled++;signal.addEventListener('abort',abort,{once:true});
  try{return await actual.chat(messages,tools,signal,text=>{outputChars+=text.length;onText?.(text);},options);}finally{signal.removeEventListener('abort',abort);}
 }};
 const call=new CallSession(config,e=>events.push({...e,...(e.type==='audio'?{pcm:undefined}:{}),at:at()}),()=>{},
  {llm,voice:async o=>{input=o;return {capabilities:{stableHypothesisV1:true,alignPlaybackV1:false},sendAudio(){},mute(){},close(){}};},
   phrases:{get:kind=>kind==='greeting'?{text:phraseText.greeting,chunks:[{text:phraseText.greeting,pcm:'AQA=',sampleRate:24000,segmentId:0}]}:undefined},
   speech:async options=>{const speech=await tts.openSpeech({...options,onAudio:async c=>{synthPcmMs+=Buffer.from(c.pcm,'base64').length/2/c.sampleRate*1000;await options.onAudio(c);}});return {...speech,append(text:string){ttsChars+=text.length;speech.append(text);}};}
  },(name,detail)=>trace.push({name,detail,at:at()}));
 let finalAt=0;
 try{
  await call.start({mode:'voice',sampleRate:24000,greeting:phraseText.greeting,instructions:'Ты спокойная доброжелательная собеседница. Отвечай на русском двумя короткими предложениями по существу.'});call.playbackDone(call.diagnosticContext.turnId);
  const candidate=correction?'Объясни, почему нужно запускать 15 серверов.':'Объясни, почему снег белый.';
  const final=correction?'Не запускай 15 серверов. Объясни, почему снег белый.':candidate;
  const b={v:1 as const,callId:input.callId,seq:1,audioMs:0,utteranceId:1};
  input.onEvent({...b,type:'vad',phase:'start'});input.onEvent({...b,seq:2,audioMs:400,type:'vad',phase:'stop'});
  input.onHypothesis?.({...b,v:2,type:'hypothesis',seq:3,audioMs:400,inputEpoch:0,revision:1,text:candidate,full:true,stablePrefix:candidate.toLocaleLowerCase().replace(/[.,!?]/g,''),startMs:0,endMs:400});
  await delay(leadMs);finalAt=at();
  const earlyAudio=events.filter(e=>e.type==='audio'&&e.turnId>1).length;
  input.onEvent({...b,seq:4,audioMs:400,type:'transcript',text:final,stable:true,confidence:null,startMs:0,endMs:400});
  input.onEvent({...b,seq:5,audioMs:400,type:'endpoint',text:final,reason:'smart_turn'});
  const deadline=performance.now()+40000;
  while(!events.some(e=>e.type==='audio_end'&&e.turnId>1)&&!events.some(e=>e.type==='error')&&performance.now()<deadline)await delay(20);
  report.rows.push({mode,correction,repetition,earlyAudio,finalAt,firstAudioAfterFinalMs:events.find(e=>e.type==='audio'&&e.turnId>1)?.at-finalAt,calls,cancelled,estimatedInputTokens:Math.ceil(inputChars/3),estimatedOutputTokens:Math.ceil(outputChars/3),ttsChars,synthPcmMs:Math.round(synthPcmMs),events,trace});
 }finally{call.end('pilot_complete');}
 await writeFile(output,JSON.stringify(report,null,2)+'\n');
 console.log(JSON.stringify({mode,correction,repetition,calls,cancelled,ttsChars}));await delay(100);
}
