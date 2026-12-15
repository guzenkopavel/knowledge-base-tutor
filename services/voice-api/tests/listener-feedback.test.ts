import assert from 'node:assert/strict';
import test from 'node:test';
import {setImmediate} from 'node:timers/promises';
import {ListenerFeedback} from '../src/listener-feedback.ts';
import {ReactionHistory} from '../src/reaction-pack.ts';
import type {VoiceEvent} from '../src/voice-input.ts';
import type {decideReaction} from '../src/providers/jev.ts';

const common={v:1 as const,callId:'demo',seq:1,utteranceId:1};
const vad=(phase:'start'|'stop',audioMs:number):VoiceEvent=>({...common,type:'vad',audioMs,phase});
const transcript=(text:string, audioMs:number):VoiceEvent=>({...common,type:'transcript',audioMs,text,confidence:null,startMs:null,endMs:null,stable:false});
const story='Хочу рассказать как мы вчера гуляли у реки';
const result={type:'choice' as const,choice:'hum',confidence:.85,suitability:.76,cost:0};
function fixture(decide:typeof decideReaction){
  const clips:string[]=[];
  const history=new ReactionHistory();
  const pack=[{id:'hum',text:'М-м.',when:'слушает',whileListening:'acknowledge' as const,audio:{segmentId:-1,text:'М-м.',pcm:'AQA=',sampleRate:24000}}];
  const listener=new ListenerFeedback({pack,history,key:'test',decide,context:()=>({previousUser:'',previousAssistant:''}),
    send:(id,c)=>clips.push(id+'/'+c.id),trace:()=>{}});
  return {clips,listener,history,pack};
}
test('one quiet source while speaking, counted for the incoming turn only after browser starts',async()=>{
  let count=0;
  const f=fixture(async(_key,context)=>{count++;assert.equal(context.whileListening,true);return result;});
  f.listener.observe(vad('start',100));
  f.listener.observe(transcript(story,2400));assert.equal(count,0);
  f.listener.observe(transcript(story,3500));await setImmediate();
  f.listener.observe(transcript(story+' дальше',4800));await setImmediate();
  assert.deepEqual(f.clips,['1/hum']);assert.equal(count,1);
  assert.equal(f.history.candidates(f.pack).length,1);
  f.listener.started(2);assert.equal(f.history.candidates(f.pack).length,1);
  f.listener.started(1);f.history.advance();
  assert.equal(f.history.candidates(f.pack).length,0);
});
test('late decisions, revised sensitive text and weak choices leave the floor with the speaker',async()=>{
  for(const ending of ['stop','endpoint','sensitive','weak','mute']){
    let finish!: (value:typeof result)=>void;
    const f=fixture(async()=>new Promise(resolve=>{finish=resolve;}));
    f.listener.observe(vad('start',100));
    f.listener.observe(transcript(story,4000));
    if(ending==='stop')f.listener.observe(vad('stop',4100));
    if(ending==='mute')f.listener.stop();
    if(ending==='endpoint')f.listener.observe({...common,type:'endpoint',audioMs:4100,text:story,reason:'smart_turn'});
    if(ending==='sensitive')f.listener.observe(transcript('Мне страшно',4100));
    finish({...result,confidence:ending==='weak'?.1:.85});
    await setImmediate();assert.deepEqual(f.clips,[],ending);
  }
});

test('Liora accepts a quiet listener acknowledgement once, but honors silence, revised text and the end of speech',async()=>{
 const {createVoiceBehavior}=await import('../src/voice-behavior.ts');
 const {readPack}=await import('../src/reaction-pack.ts');
 const {fileURLToPath}=await import('node:url');
 const p=readPack(fileURLToPath(new URL('../../../projects/voice-demo/phrases/tatiana.json',import.meta.url))).find(p=>p.id==='c01-ru')!;
 const recording=p.recordings!.find(r=>r.voice==='liora')!;
 const behavior=createVoiceBehavior({instructions:'A friend.',behavior:{version:1,reactionMode:'responsive',preferShortAcks:true,allowedReactions:['acknowledge']},
   voice:{provider:'grok',model:'grok-voice-tts',voice:'liora',language:'auto'}});
 for(const step of ['ok','quiet','stop','revised']){
  const heard:string[]=[];
  const listener=new ListenerFeedback({pack:[{...p,recording,audio:{segmentId:-1,text:p.text,pcm:Buffer.alloc(26400).toString('base64'),sampleRate:24000}}],
   history:new ReactionHistory(),key:'test',context:()=>({behavior,previousAssistant:''}),trace:()=>{},
   decide:async()=>({...result,choice:step==='quiet'?'quiet':p.id,confidence:.33,suitability:.86}),send:(_,clip)=>heard.push(clip.id)});
  listener.observe(vad('start',100));listener.observe(transcript(story,4000));
  if(step==='stop')listener.observe(vad('stop',4060));
  if(step==='revised')listener.observe(transcript('Стой, подожди',4060));
  await setImmediate();listener.observe(transcript(story,4800));await setImmediate();
  assert.deepEqual(heard,step==='ok'?[p.id]:[],step);
 }
});
