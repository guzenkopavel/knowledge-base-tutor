import { mkdir, writeFile, rename, rm,readFile } from 'node:fs/promises';
import {existsSync} from 'node:fs';
import { spawnSync } from 'node:child_process';
import { randomUUID,createHash } from 'node:crypto';
import { dirname,basename } from 'node:path';
import { parseArgs } from 'node:util';
import { readConfig } from '../services/voice-api/src/config.ts';
import { loadProject } from '../services/voice-api/src/project.ts';
import { describePhrase,generationRecipe,newClipPath,recordingParameters,phraseSourceHash,encodeClip,decodeClip,type ClipRecording } from '../services/voice-api/src/reaction-pack.ts';
import { ttsProvider } from '../services/voice-api/src/providers/tts.ts';
import type { SpeechChunk,SpeechOptions } from '../services/voice-api/src/providers/types.ts';
import {mistralSpeechControls} from '../services/voice-api/src/providers/mistral-tts.ts';
import {quotaGroup} from '../services/voice-api/src/providers/tts-budget.ts';
import {claimTtsOwner} from '../services/voice-api/src/providers/tts-owner.ts';

const {values}=parseArgs({options:{project:{type:'string'},persona:{type:'string'},generate:{type:'boolean'},only:{type:'string'},jobs:{type:'string'},approve:{type:'boolean'},reviewer:{type:'string'},json:{type:'boolean'}}});
const base=readConfig({...process.env,...(values.project&&{VOICE_PROJECT_CONFIG:values.project})});
const project=loadProject(base),id=values.persona??project.catalog.defaultPersonaId;
const config=project.configs.get(id);if(!config)throw new Error('В проекте нет личности '+id);
const phrases=project.packs.get(id),packFile=project.packFiles.get(id);if(!phrases||!packFile)throw new Error('У личности '+id+' нет набора фраз.');
if(values.approve&&(!values.only||!values.reviewer?.trim()||values.reviewer.trim().length>120||values.generate))
 throw new Error('--approve требует --only и имя того, кто прослушал клипы, в --reviewer.');
const jobs=Number(values.jobs??1);
if(!Number.isInteger(jobs)||jobs<1||jobs>4)throw new Error('--jobs принимает целое число от 1 до 4.');
const pilot={...config,VOICE_EXPRESSION_MODE:'pilot' as const},speaker=ttsProvider(pilot);
const ids=values.only?.split(',').map(id=>id.trim());
if(ids?.some(id=>!phrases.some(phrase=>phrase.id===id)))throw new Error('В --only указан неизвестный ID.');
const rows=phrases.filter(phrase=>!ids||ids.includes(phrase.id)).map(phrase=>({
 phrase, report:describePhrase(pilot,phrase),
 asset:describePhrase(pilot,phrase,true,undefined,true),
}));
const packGroup='pack:'+createHash('sha256').update(packFile).digest('hex');
async function saveManifest(path:string,data:unknown){
 const temporary=path+'.'+randomUUID()+'.tmp';
 try{await writeFile(temporary,JSON.stringify(data,null,2)+'\n');await rename(temporary,path);}
 finally{await rm(temporary,{force:true});}
}
if(values.approve){
 const releaseOwner=await claimTtsOwner({kind:'offline',groups:[packGroup]});
 try{
  const data=JSON.parse(await readFile(packFile,'utf8')) as {phrases:typeof phrases};
  const reviewedAt=new Date().toISOString();
  for(const id of ids!){
   const phrase=data.phrases.find(phrase=>phrase.id===id)!;
   const asset=describePhrase(pilot,phrase,true,undefined,true);
   const record=asset.recording;
   if(asset.status==='ready')continue;
   if(asset.status!=='unapproved'||record?.status!=='candidate'||!asset.path)
    throw new Error('Клип нельзя одобрить: '+id+' ('+asset.status+')');
   record.status='approved';record.reviewer=values.reviewer!.trim();record.reviewedAt=reviewedAt;
  }
  await saveManifest(packFile,data);
  console.log('Подтверждена проверка слухом:',ids!.join(', '));
 }finally{await releaseOwner();}
}
const report={project:project.catalog.projectId,persona:id,runtimeMode:config.VOICE_EXPRESSION_MODE,
 behaviorRevision:config.VOICE_BEHAVIOR?.revision,profileReason:config.VOICE_BEHAVIOR?.reason??null,
 baseTts:{provider:speaker.name,model:speaker.model,voice:speaker.voice,configured:speaker.configured},
 tones:speaker.capabilities.toneRecipes,cacheLimitBytes:64*1024*1024,
 clips:rows.map(({phrase,report:r,asset})=>({id:phrase.id,intent:phrase.intent??'verbal',family:phrase.family??null,status:r.status,
  canGenerate:asset.canGenerate,reason:r.reason??null,durationMs:asset.recording?.durationMs??null,sha256:asset.recording?.sha256??null,recipe:asset.recording?.recipe??asset.nativeRecipe??null}))};
if(!values.approve&&values.json)console.log(JSON.stringify(report,null,2));
if(!values.approve&&!values.json){
 console.log(report.project,'/',id,'·',speaker.model,'·',speaker.voice,'· runtime',config.VOICE_EXPRESSION_MODE);
 console.log('Base TTS credentials in environment:',speaker.configured?'configured':'not loaded; report does not read Keychain');
 console.log('Tone recipes:',Object.keys(speaker.capabilities.toneRecipes).join(', ')||'ordinary only','· profile:',report.profileReason??'valid');
 for(const row of report.clips)console.log(row.status.padEnd(15),row.id,'·',row.durationMs??'?','ms · generation',row.canGenerate?'supported':'unsupported',row.reason??'');
 console.log('Ready:',report.clips.filter(c=>c.status==='ready').length+'/'+rows.length,'· human approval required for new assets.');
}
const needsRecording=(r:ReturnType<typeof describePhrase>)=>r.canGenerate&&
 ['missing','unapproved','incompatible'].includes(r.status)&&(r.status==='incompatible'||!r.path||!existsSync(r.path));
function trimClip(pcm:Buffer,rate:number){
 const window=Math.floor(rate/100)*2;
 if(!window)return pcm;
 let start=pcm.length,end=0;
 for(let offset=0;offset+1<pcm.length;offset+=window){
  for(let i=offset;i<Math.min(pcm.length,offset+window);i+=2){
   if(Math.abs(pcm.readInt16LE(i))<82)continue;
   start=Math.min(start,offset);
   end=Math.min(pcm.length,offset+window);
   break;
  }
 }
 if(!end)return pcm;
 return pcm.subarray(Math.max(0,start-3*window),Math.min(pcm.length,end+5*window));
}
if(values.generate&&rows.some(({asset})=>needsRecording(asset))){
 if(jobs>speaker.budget.maxConcurrent)throw new Error('--jobs превышает разрешённую параллельность TTS.');

 const releaseOwner=await claimTtsOwner({kind:'offline',groups:[quotaGroup(speaker.url,config.TTS_QUOTA_GROUP),packGroup]});
 try{
  let key=speaker.key;
  if(!key&&process.platform==='darwin'&&['openrouter','fish','grok','mistral'].includes(config.TTS_PROVIDER)){
   const entry=spawnSync('security',['find-generic-password','-s','local.golos.'+(config.TTS_PROVIDER==='grok'?'xai':config.TTS_PROVIDER),'-a','voice-api','-w'],{encoding:'utf8'});
   if(entry.status===0)key=entry.stdout.trim();
  }
  if(!speaker.configured&&!key)throw new Error('Для генерации настройте серверный доступ к TTS.');
  const data=JSON.parse(await readFile(packFile,'utf8')) as {phrases:typeof phrases};
  const missing=data.phrases.filter(phrase=>(!ids||ids.includes(phrase.id))&&needsRecording(describePhrase(pilot,phrase,true,undefined,true)));
  const generate=async (phrase:typeof missing[number])=>{
   const recipe=generationRecipe(pilot,phrase),path=newClipPath(pilot,phrase,recipe);
   await mkdir(dirname(path),{recursive:true});
   const chunks:Buffer[]=[];let rate=0;
   const options:SpeechOptions={...speaker,key,pace:phrase.pace&&speaker.capabilities.paces.includes(phrase.pace)?phrase.pace:undefined,instruction:[speaker.instruction,phrase.delivery].filter(Boolean).join(' ')||undefined,signal:AbortSignal.timeout(35000),
    onAudio(chunk:SpeechChunk){if(rate&&rate!==chunk.sampleRate)throw new Error('TTS changed sample rate');rate=chunk.sampleRate;chunks.push(Buffer.from(chunk.pcm,'base64'));},onSegmentEnd(){}};
   if(config.TTS_PROVIDER==='mistral'&&phrase.intent==='laugh'&&recipe){
    const controls=mistralSpeechControls({...options,nativeRecipe:recipe});
    const response=await fetch('https://api.mistral.ai/v1/audio/speech',{
     method:'POST',signal:options.signal,headers:{Authorization:'Bearer '+key,'Content-Type':'application/json'},
     body:JSON.stringify({model:speaker.model,voice_id:speaker.voice,input:controls.render(phrase.text,true),
      response_format:'wav',stream:false,...(controls.expressiveness!==undefined&&{expressiveness:controls.expressiveness})}),
    });
    if(!response.ok){await response.body?.cancel();throw new Error('Mistral: HTTP '+response.status);}
    const {audio_data}=await response.json() as {audio_data?:unknown};
    const audio=typeof audio_data==='string'?decodeClip(Buffer.from(audio_data,'base64'),phrase.text):undefined;
    if(!audio||audio.sampleRate!==24000)throw new Error('Mistral: недействительная запись вокализации.');
    rate=audio.sampleRate;
    chunks.push(Buffer.from(audio.pcm,'base64'));
   }else if(recipe)await speaker.renderRecipe(recipe,options,phrase.text);
   else{const session=await speaker.openSpeech(options);try{session.append(phrase.text);await session.finish();}finally{session.close();}}
   const pcm=Buffer.concat(chunks);
   const wav=encodeClip(config.TTS_PROVIDER==='mistral'||speaker.capabilities.plainVerbalClips?trimClip(pcm,rate):pcm,rate),temporary=path+'.'+randomUUID()+'.tmp';
   try{await writeFile(temporary,wav);await rename(temporary,path);}finally{await rm(temporary,{force:true});}
   const record:ClipRecording={provider:config.TTS_PROVIDER,model:speaker.model,voice:speaker.voice,
    language:config.TTS_PROVIDER==='grok'?config.GROK_TTS_LANGUAGE:'auto',parametersHash:recordingParameters(pilot),sourceHash:phraseSourceHash(phrase),
    recipe:recipe??{id:'ordinary',version:1},file:basename(path),sha256:createHash('sha256').update(wav).digest('hex'),
    durationMs:Math.round((wav.length-44)/rate/2*1000),sampleRate:rate,status:'candidate',source:'Explicit offline generation via voice:phrases; '+new Date().toISOString()};
   return {id:phrase.id,record};
  };
  let failures=0;
  for(let offset=0;offset<missing.length;offset+=jobs){
   const batch=missing.slice(offset,offset+jobs);
   const results=await Promise.allSettled(batch.map(generate));
   for(const [index,result] of results.entries()){
    if(result.status==='rejected'){
     failures++;
     console.error('Failed:',batch[index].id,result.reason instanceof Error?result.reason.message:'TTS failed');
     continue;
    }
    const {id,record}=result.value;
    const item=data.phrases.find(p=>p.id===id)!;
    item.recordings=[...(item.recordings??[]),record];
    await saveManifest(packFile,data);
    console.log('Recorded candidate:',id,record.durationMs+' ms',record.sha256);
   }
   if(results.every(result=>result.status==='rejected'))break;
  }
  if(failures)process.exitCode=1;
 }finally{await releaseOwner();}
}
