import {randomUUID} from 'node:crypto';
import {phraseFamily,phraseMatchesRole,type RecordedPhrase} from './reaction-pack.ts';
import type {VoiceBehaviorContext,ReactionFamily} from './voice-behavior.ts';
import type {VoiceTone} from './voice-delivery.ts';
import type {AppliedDelivery} from './voice-capabilities.ts';
import type {SpeechChunk} from './providers/types.ts';

type Degree='partial'|'finished';
type Source='jev'|'listener'|'glm'|'local_wait'|'talker';
export type ExpressionSlot={inputEpoch:number;utteranceId:number;ordinal:number;turnId?:number;closed:boolean;mainReady:boolean;serious:boolean;tone?:VoiceTone;action?:ExpressionAction};
export type ExpressionAction={id:string;callId:string;behaviorRevision:string;slot:ExpressionSlot;clip:RecordedPhrase;source:Source;durationMs:number;
 state:'proposed'|'admitted'|'started'|'partial'|'finished'|'canceled';dispatched:boolean;heard?:Degree;startedAt?:number};
type HeardFact={actionId:string;turnId?:number;ordinal:number;source:Source;clipId:string;family:ReactionFamily;intent:string;recipe:string;recipeVersion:number;degree:Degree;behaviorRevision:string};
const familyGap:Record<ReactionFamily,number>={acknowledge:2,thinking:3,laugh:5,sigh:5};
export const seriousSituation=/(?:убить себя|убью себя|суицид|покончить с собой|не хочу жить|не перебивай|дай договорить|дослушай|let me finish|замолчи|(?:^|\s)(?:стоп|стой|подожди|stop|wait)(?!\p{L})|(?:^|\s)умер(?:ла|ли)?(?!\p{L})|похорон|горе|трагеди|опасност|самоубий|suicid|kill myself|passed away|funeral|grief|emergency)/iu;

/** Local admission helper of CallSession. It never submits speech, calls a model or owns an endpoint. */
export class VoiceExpressions {
 private slots=new Map<string,ExpressionSlot>();
 private ordinal=0;
 private facts:HeardFact[]=[];
 private uses=new Map<string,{count:number;last:ExpressionSlot}>();
 private families=new Map<ReactionFamily,ExpressionSlot>();
 private recent:ExpressionSlot[]=[];
 private lastHeardAt=-Infinity;
 private main?:AppliedDelivery&{turnId:number;degree:Degree};
 constructor(readonly callId:string,readonly behavior:VoiceBehaviorContext,private now=()=>performance.now(),private responsiveAcks=false){}
 input(inputEpoch:number,utteranceId:number):ExpressionSlot{
  const key=inputEpoch+':'+utteranceId;
  let slot=this.slots.get(key);
  if(!slot){slot={inputEpoch,utteranceId,ordinal:this.ordinal+1,closed:false,mainReady:false,serious:false};this.slots.set(key,slot);}
  while(this.slots.size>64){const old=this.slots.keys().next().value!;this.cancel(this.slots.get(old)!);this.slots.delete(old);}
  return slot;
 }
 bind(slot:ExpressionSlot,turnId:number){
  if(slot.turnId===undefined){slot.turnId=turnId;slot.ordinal=++this.ordinal;
   for(const fact of this.facts)if(fact.actionId===slot.action?.id){fact.turnId=turnId;fact.ordinal=slot.ordinal;}
  }
  return slot;
 }
 setTone(slot:ExpressionSlot,tone:VoiceTone){
  slot.tone=tone;
  if(tone==='empathetic'&&slot.action&&!slot.action.dispatched&&phraseFamily(slot.action.clip)==='laugh')this.cancelAction(slot.action);
 }
 private reason(slot:ExpressionSlot,clip:RecordedPhrase,durationMs:number){
  const policy=this.behavior.policy,family=phraseFamily(clip),record=clip.recording;
  if(slot.closed||slot.mainReady||slot.serious||this.behavior.reason)return 'inactive';
  if(!phraseMatchesRole(clip,policy)||(family==='laugh'&&slot.tone==='empathetic'))return 'role_or_situation';
  if(!record||record.status!=='approved'||record.provider!==this.behavior.voice.provider||record.model!==this.behavior.voice.model||record.voice!==this.behavior.voice.voice||record.language!==this.behavior.voice.language)return 'asset';
  if(!Number.isFinite(durationMs)||durationMs<100||durationMs>policy.maxReactionMs||Math.abs(durationMs-record.durationMs)>1)return 'duration';
  if(this.now()-this.lastHeardAt<policy.minReactionGapMs)return 'time_gap';
  if(slot.ordinal-(this.uses.get(clip.id)?.last.ordinal??-Infinity)<=5)return 'clip_cooldown';
  const gap=this.responsiveAcks&&family==='acknowledge'?1:familyGap[family];
  if(slot.ordinal-(this.families.get(family)?.ordinal??-Infinity)<=gap)return 'family_cooldown';
  if(this.recent.filter(turn=>slot.ordinal-turn.ordinal<=2).length>=2)return 'frequency';
 }
 // Diagnostic only, called for a relevant subset when nothing reached Jev.
 unavailableReason(slot:ExpressionSlot,clips:RecordedPhrase[]){
  if(slot.action)return 'occupied';
  const reasons=new Set(clips.map(c=>this.reason(slot,c,c.recording?.durationMs??NaN)));
  for(const reason of ['inactive','time_gap','family_cooldown','clip_cooldown','frequency'] as const)
    if(reasons.has(reason))return reason;
  return 'no_match';
 }
 candidates(slot:ExpressionSlot,clips:RecordedPhrase[]){
  if(slot.action)return [];
  return clips.filter(c=>!this.reason(slot,c,c.recording?.durationMs??NaN)).map(c=>({...c,heard:this.uses.get(c.id)?.count??0}));
 }
 propose(slot:ExpressionSlot,clip:RecordedPhrase,audio:SpeechChunk,source:Source):ExpressionAction|undefined{
  const durationMs=Buffer.byteLength(audio.pcm,'base64')/2/audio.sampleRate*1000;
  if(slot.action||audio.sampleRate!==clip.recording?.sampleRate||this.reason(slot,clip,durationMs)||
   (source==='listener'?clip.purpose==='waiting':clip.purpose==='listening'))return;
  const action:ExpressionAction={id:randomUUID(),callId:this.callId,behaviorRevision:this.behavior.revision,slot,clip,source,durationMs,state:'proposed',dispatched:false};
  slot.action=action;return action;
 }
 admit(action:ExpressionAction,authorized=true){
  if(!authorized||action.callId!==this.callId||action.behaviorRevision!==this.behavior.revision||action.slot.action!==action||
   action.state!=='proposed'||this.reason(action.slot,action.clip,action.durationMs)){this.cancelAction(action);return false;}
  action.state='admitted';return true;
 }
 /** Called immediately before first PCM send; no await may separate this from that send. */
 dispatch(action:ExpressionAction,authorized=true){
  if(action.state==='proposed'&&!this.admit(action,authorized))return false;
  if(!authorized||action.state!=='admitted'||action.behaviorRevision!==this.behavior.revision||action.callId!==this.callId||this.reason(action.slot,action.clip,action.durationMs)){this.cancelAction(action);return false;}
  action.state='started';action.dispatched=true;action.startedAt=this.now();return true;
 }
 mainReady(slot:ExpressionSlot){slot.mainReady=true;if(slot.action&&!slot.action.dispatched)this.cancelAction(slot.action);}
 private cancelAction(action:ExpressionAction){if(action.state!=='finished')action.state='canceled';}
 cancel(slot:ExpressionSlot){slot.closed=true;if(slot.action)this.cancelAction(slot.action);}
 confirm(action:ExpressionAction,degree:Degree){
  if(action.callId!==this.callId||!action.dispatched||action.behaviorRevision!==this.behavior.revision)return;
  if(action.heard==='finished')return;
  const family=phraseFamily(action.clip),record=action.clip.recording!;
  if(!action.heard){
   // Keep the slot reference: bind may assign the final ordinal after an earlier delayed turn arrives.
   this.uses.set(action.clip.id,{count:(this.uses.get(action.clip.id)?.count??0)+1,last:action.slot});
   this.families.set(family,action.slot);this.lastHeardAt=this.now();
   this.recent.push(action.slot);this.recent=this.recent.filter(t=>action.slot.ordinal-t.ordinal<=2);
   this.facts.push({actionId:action.id,turnId:action.slot.turnId,ordinal:action.slot.ordinal,source:action.source,clipId:action.clip.id,family,intent:action.clip.intent??'verbal',
    recipe:record.recipe.id,recipeVersion:record.recipe.version,degree,behaviorRevision:action.behaviorRevision});
   this.facts=this.facts.slice(-8);
  }else{const fact=this.facts.find(f=>f.actionId===action.id);if(fact)fact.degree=degree;}
  action.heard=degree;
  if(action.state!=='canceled')action.state=degree==='finished'?'finished':'partial';
 }
 confirmMain(turnId:number,delivery:AppliedDelivery,degree:Degree){
  if(this.main&&this.main.turnId>turnId)return;
  if(this.main?.turnId===turnId&&this.main.degree==='finished')return;
  this.main={...delivery,turnId,degree};
 }
 promptFacts(){
  const reactions=this.facts.map(({turnId,source,clipId,family,intent,degree})=>({turnId,source,clipId,family,intent,degree}));
  return {reactions,...(this.main?{main:{...this.main}}:{})};
 }
 snapshot(){return {reactions:this.facts.map(f=>({...f})),...(this.main?{main:{...this.main}}:{})};}
}
