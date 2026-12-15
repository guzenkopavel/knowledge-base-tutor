import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,writeFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createHash} from 'node:crypto';
import {readConfig} from '../src/config.ts';
import {createVoiceBehavior} from '../src/voice-behavior.ts';
import {ClipCache,describePhrase,recordedPhrases,recordingParameters,phraseSourceHash,encodeClip,readPack,type ReactionPhrase} from '../src/reaction-pack.ts';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';

const hash=(data:string|Buffer)=>createHash('sha256').update(data).digest('hex');
async function fixture(t:any){
 const dir=await mkdtemp(join(tmpdir(),'reaction-preflight-'));t.after(()=>rm(dir,{recursive:true,force:true}));
 const config=readConfig({TTS_PROVIDER:'grok',VOICE_EXPRESSION_MODE:'pilot',VOICE_CLIP_DIR:dir});
 config.VOICE_BEHAVIOR=createVoiceBehavior({instructions:'Calm.',voice:{provider:'grok',model:'grok-voice-tts',voice:'carina',language:'auto'},behavior:{version:1,allowedReactions:['acknowledge','thinking','laugh']}});
 const wav=encodeClip(Buffer.alloc(9600,1),24000),file=hash('test-asset')+'.wav';await writeFile(join(dir,file),wav);
 const phrase:ReactionPhrase={id:'laugh',text:'(смешок)',when:'Harmless joke.',family:'laugh',intent:'short_laugh',language:'multilingual',register:'neutral',purpose:'either'};
 phrase.recordings=[{provider:'grok',model:'grok-voice-tts',voice:'carina',language:'auto',parametersHash:recordingParameters(config),sourceHash:phraseSourceHash(phrase),
   recipe:{id:'grok.chuckle',version:1},file,sha256:hash(wav),durationMs:200,sampleRate:24000,status:'approved',reviewer:'test owner',reviewedAt:'2026-12-07T10:00:00Z',source:'test fixture, never a production approval'}];
 return {dir,config,phrase,file,wav};
}

test('preflight distinguishes approval, identity, policy, duration and a missing asset',async t=>{
 const {dir,config,phrase,file}=await fixture(t);
 assert.equal(describePhrase(config,phrase).status,'ready');
 assert.equal(describePhrase(config,{...phrase,recordings:phrase.recordings!.map(r=>({...r,status:'candidate'}))}).status,'unapproved');
 assert.equal(describePhrase(config,{...phrase,recordings:phrase.recordings!.map(r=>({...r,voice:'another'}))}).status,'incompatible');
 const banned={...config,VOICE_BEHAVIOR:createVoiceBehavior({instructions:'Formal.',voice:config.VOICE_BEHAVIOR!.voice,behavior:{version:1,allowedReactions:['thinking']}})};
 assert.equal(describePhrase(banned,phrase).status,'role-forbidden');
 assert.equal(describePhrase(config,{...phrase,recordings:phrase.recordings!.map(r=>({...r,durationMs:1501}))}).status,'too-long');
 await rm(join(dir,file));assert.equal(describePhrase(config,phrase).status,'missing');
});

test('approved cached clip remains usable when its native effect cannot currently be generated',async t=>{
 const {config,phrase}=await fixture(t);config.GROK_TTS_VOICE='future';
 phrase.recordings![0]={...phrase.recordings![0],voice:'future',parametersHash:recordingParameters(config)};
 const report=describePhrase(config,phrase);assert.equal(report.status,'ready');assert.equal(report.canGenerate,false);
});

test('checksum, source edit and changed voice parameters invalidate a recording',async t=>{
 const {config,phrase}=await fixture(t);
 assert.equal(describePhrase(config,{...phrase,recordings:phrase.recordings!.map(r=>({...r,sha256:'0'.repeat(64)}))}).status,'incompatible');
 assert.equal(describePhrase(config,{...phrase,text:'Another sound.'}).status,'incompatible');
 assert.equal(describePhrase({...config,GROK_TTS_SPEED:1.2},phrase).status,'incompatible');
});

test('explicit human rejection also prevents legacy fallback to the same rejected asset',async t=>{
 const {config,phrase}=await fixture(t);phrase.recordings![0].status='rejected';
 const result=describePhrase({...config,VOICE_EXPRESSION_MODE:'legacy'},phrase);
 assert.equal(result.status,'unapproved');assert.equal(result.reason,'human_rejected');
});

test('descriptors are lazy and a removed/corrupt clip yields silence rather than crashing selection',async t=>{
 const {dir,config,phrase,file}=await fixture(t),cache=new ClipCache();
 const descriptors=recordedPhrases(config,[phrase],cache);
 assert.equal(descriptors.length,1);assert.equal(cache.stats.entries,0);
 assert.equal(descriptors[0].loadAudio!()?.sampleRate,24000);assert.equal(cache.stats.entries,1);
 await rm(join(dir,file));assert.equal(descriptors[0].loadAudio!(),undefined);
});

test('LRU keeps a bounded shared immutable audio cache, with caller text outside the key',async t=>{
 const {dir,wav}=await fixture(t),cache=new ClipCache(30000);
 for(let i=0;i<3;i++){const file=join(dir,i+'.wav');await writeFile(file,wav);assert.ok(cache.get(file,'text '+i,hash(wav)));}
 assert.ok(cache.stats.bytes<=30000);assert.equal(cache.stats.entries,1);
 assert.equal(cache.get(join(dir,'2.wav'),'different transcript',hash(wav))?.text,'different transcript');
});

test('approved manifest needs an explicit reviewer and timestamp',async t=>{
 const {dir,phrase}=await fixture(t),file=join(dir,'pack.json');
 await writeFile(file,JSON.stringify({phrases:[{...phrase,recordings:phrase.recordings!.map(({reviewer,...r})=>r)}]}));
 assert.throws(()=>readPack(file),/human review/);
});

test('report-only CLI reads local metadata without any network synthesis',async t=>{
 const {dir}=await fixture(t),deny=join(dir,'deny-network.mjs');
 await writeFile(deny,"globalThis.fetch=()=>{throw new Error('report attempted network')};");
 const run=spawnSync(process.execPath,['--import','tsx','--import',deny,'scripts/voice-phrases.ts','--project','projects/voice-demo/project.json','--persona','companion','--json'],{encoding:'utf8',cwd:fileURLToPath(new URL('../../../',import.meta.url))});
 assert.equal(run.status,0,run.stderr);const report=JSON.parse(run.stdout);
 assert.equal(report.baseTts.voice,'carina');assert.equal(report.clips.length,19);
 assert.ok(report.clips.some((p:any)=>p.status==='too-long'));
 assert.ok(report.clips.some((p:any)=>p.status==='role-forbidden'));
});
