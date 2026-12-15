import {MAX_UTTERANCE_CHARS,INPUT_TOO_LONG} from '@voice/voice-protocol';
import type {VoiceEvent} from './voice-input.ts';
export type PolicyContext={addressPending?:boolean;addressAuthorized?:boolean;joinLaughter?:boolean;turnId:number;output:'idle'|'processing'|'speaking';replyHasQuestion:boolean;muted:boolean};
export type PolicyInput=VoiceEvent|{type:'tick'}|{type:'reset'}|{type:'address_background';utteranceId:number}|{type:'address_pending'|'address_cancelled';utteranceId:number;revision:number};
export type PolicyAction=
 |{type:'presence'}
 |{type:'pause'|'resume';turnId:number}
 |{type:'cancel';turnId:number;reason:'confirmed_speech'}
 |{type:'submit';text:string;utteranceId:number}
 |{type:'say';kind:'ack_wait'|'clarify'|'ready_check'}
 |{type:'wait';untilMs:number}|{type:'end';reason:'silence'}|{type:'error';message:string};
export const isPresence=(text:string)=>/^(алло|вы здесь|вы на связи|слышите меня)[?.!\s]*$/iu.test(text.trim());
export const avoidUnpromptedReaction = /(?:убить себя|убью себя|покончить с собой|суицид|умереть|не хочу жить|страшно|от нервов|не перебивай|дай договорить|замолчи|(?:^|\s)стоп(?!\p{L}))/iu;
const normalize=(text:string)=>text.toLocaleLowerCase('ru').replace(/[.,!?…]/g,'').replace(/\s+/g,' ').trim();
const quickYield=(text:string)=>normalize(text.replace(/\p{P}+/gu,' '))==='стой подожди';
export const asksToYield=(text:string,allowQuickYield=false)=>/^(стоп|стоп дай (я (поясню|договорю)|мне договорить)|стоп да я (поясню|пояснил[а]?)|дай (мне )?договорить|не отвечай( пока)?|пока не отвечай|stop( please)?|please stop|wait( please)?|let me finish|wait дай мне договорить|не отвечай yet)$/.test(normalize(text))||(allowQuickYield&&quickYield(text));
export function russianTurnHint(text:string):'complete'|'incomplete'|'opening'|'wait'|'backchannel'{
 const s=normalize(text);
 if(/^(секунду|минутку|сейчас посмотрю|секунду сейчас посмотрю|подождите я посмотрю|one moment|just a second|hold on|let me check)$/.test(s))return 'wait';
 if(/^(скажите пожалуйста|я хотел уточнить|я хотела уточнить)$/.test(s)||/ (из|до|через|в|про|о|об)$/.test(s))return 'incomplete';
 if(/^(здравствуйте|добрый день)$/.test(s))return 'opening';
 if(/^(угу|ага|uh[- ]?huh|mhm|yeah|aha)$/.test(s))return 'backchannel';
 return 'complete';
}
const interruptionRecoveryMs = 700;
const addressQuietRecoveryMs = 1200;
const continuousSpeechTimeoutMs = 8000;
const quickYieldFreshnessMs = 1500;
// Clock skew at the ASR/VAD boundary can only open a temporary hold.
const leadToleranceMs=40, leadMaxAgeMs=400;
// The worker can take five seconds after speech stops to resolve the final transcript.
type Evidence={id:number;start:number;stop:number|null;active:boolean;activeSince:number|null;ranges:{start:number;end:number}[];transcriptOnly?:boolean;beganWhileListening:boolean;originTurn?:number;confirmed:boolean;earlyYield?:boolean;partial?:{text:string;at:number;startMs?:number};pausedTurn?:number;tentativeAt?:number;recovered?:boolean;addressRouting?:number};
type PolicyTiming={finalTimeoutMs:number;vadPauseMs:number;requireSpokenInterruption?:boolean};
export class ConversationPolicy{
 constructor(private readonly timing:PolicyTiming={finalTimeoutMs:6000,vadPauseMs:180}){}
 private evidence?:Evidence;private closed=new Set<number>();private recoverable=new Set<number>();
 private latestUtteranceId=-1;
 private pending?:{text:string;id:number;until:number;kind:'incomplete'|'opening'|'laughter'};
 private waitingSince?:number;private checked=false;
 get pendingId(){return this.pending?.id;}
 get laughterPrefix(){return this.pending?.kind==='laughter'?this.pending:undefined;}
 get holding(){return this.evidence?.pausedTurn!==undefined;}
 get userActive(){return Boolean(this.evidence?.confirmed||this.pending||this.waitingSince!==undefined);}
 get speechCandidate(){return Boolean(this.evidence&&(this.evidence.active||this.evidence.stop!==null));}
 get waiting(){return this.waitingSince!==undefined;}
 wait(now:number){this.reset();this.waitingSince=now;}
 reset(){this.evidence=undefined;this.latestUtteranceId=-1;this.pending=undefined;this.waitingSince=undefined;this.checked=false;this.closed.clear();this.recoverable.clear();}
 private finish(id:number,recoverable=false){this.closed.add(id);if(recoverable)this.recoverable.add(id);if(this.closed.size>128){const first=this.closed.values().next().value!;this.closed.delete(first);this.recoverable.delete(first);}if(this.evidence?.id===id)this.evidence=undefined;}
 step(input:PolicyInput,c:PolicyContext,now:number):PolicyAction[]{
  const out:PolicyAction[]=[];
  const spokenInterruption=this.timing.requireSpokenInterruption;
  if(input.type==='reset'){this.reset();return out;}
  if(c.muted)return out;
  if(input.type==='error')return [{type:'error',message:input.message}];
  if(input.type==='tick'){
   const e=this.evidence;
   if(e&&!e.confirmed&&e.originTurn!==undefined&&e.originTurn!==c.turnId){this.finish(e.id);return out;}
   if(!spokenInterruption&&e&&!e.confirmed&&e.active&&e.activeSince!==null&&now-e.activeSince>=this.timing.vadPauseMs&&e.pausedTurn===undefined&&!e.recovered&&c.output!=='idle'){
    e.pausedTurn=c.turnId;out.push({type:'pause',turnId:c.turnId});
   }
   if(e?.tentativeAt!==undefined&&e.pausedTurn!==undefined&&!e.confirmed&&!e.addressRouting&&
      now-e.tentativeAt>=interruptionRecoveryMs){
    out.push({type:'resume',turnId:e.pausedTurn});
    e.pausedTurn=undefined;e.recovered=true;
   }
   // A continuously noisy/stalled input must not hold an unknown speaker's
   // reply forever. Fresh words renew this watchdog; ordinary speech does not
   // resume merely because a timer elapsed since its start.
   if(c.addressPending&&e&&!e.confirmed&&e.active&&e.activeSince!==null&&!e.addressRouting&&e.pausedTurn!==undefined&&
      now-Math.max(e.activeSince,e.partial?.at??e.activeSince)>=continuousSpeechTimeoutMs){
    out.push({type:'resume',turnId:e.pausedTurn});e.pausedTurn=undefined;e.recovered=true;
   }
   if(!spokenInterruption&&!c.addressPending&&e&&!e.confirmed&&e.active&&e.activeSince!==null&&now-e.activeSince>=continuousSpeechTimeoutMs){this.finish(e.id);return [{type:'error',message:'Распознавание не подтвердило речь за восемь секунд непрерывной активности. Повторите звонок.'}];}
   if(e&&(!e.confirmed||e.earlyYield||this.pending)&&!e.active&&e.stop!==null&&!e.addressRouting){
    const recoveryMs=c.addressPending?(e.partial?this.timing.finalTimeoutMs:addressQuietRecoveryMs):interruptionRecoveryMs;
    if(now-e.stop>=recoveryMs&&e.pausedTurn!==undefined){
     out.push({type:'resume',turnId:e.pausedTurn});e.pausedTurn=undefined;e.recovered=true;
    }
    if(now-e.stop>=this.timing.finalTimeoutMs){
     this.finish(e.id,true);
    }
   }
   const awaitingContinuation=this.pending&&this.evidence&&this.evidence.id!==this.pending.id&&
    (this.evidence.ranges.length>0||this.evidence.addressRouting!==undefined);
   if(this.pending&&!this.evidence?.active&&!awaitingContinuation&&now>=this.pending.until){
    const p=this.pending;this.pending=undefined;
    out.push(p.kind!=='incomplete'?{type:'submit',text:p.text,utteranceId:p.id}:{type:'say',kind:'clarify'});
   }
   if(this.waitingSince!==undefined){
    if(now-this.waitingSince>=60000){this.waitingSince=undefined;out.push({type:'end',reason:'silence'});}
    else if(now-this.waitingSince>=30000&&!this.checked){this.checked=true;out.push({type:'say',kind:'ready_check'});}
   }
   return out;
  }
  if(!('utteranceId' in input))return out;
  if(input.type==='address_cancelled'){
   // A cancelled endpoint owns only its own wait. A new VAD burst or final
   // request may already have taken over the same acoustic utterance ID.
   const e=this.evidence;
   if(e?.id!==input.utteranceId||e.addressRouting!==input.revision)return out;
   if(!e.confirmed&&e.pausedTurn===c.turnId)out.push({type:'resume',turnId:c.turnId});
   this.finish(e.id,true);return out;
  }
  if((input.type==='address_pending'||input.type==='address_background')&&this.evidence?.id!==input.utteranceId)return out;
  // The worker numbers acoustic turns in order. A delayed final must not replace a newer turn's evidence.
  if(input.utteranceId<this.latestUtteranceId)return out;
  this.latestUtteranceId=input.utteranceId;
  if(this.closed.has(input.utteranceId)){
    if(input.type==='vad'&&input.phase==='start'&&this.recoverable.has(input.utteranceId)){this.closed.delete(input.utteranceId);this.recoverable.delete(input.utteranceId);}else return out;
  }
  let e=this.evidence;
  if(!e&&this.pending&&now>=this.pending.until){
   const expired=this.pending;this.pending=undefined;
   out.push(expired.kind==='incomplete'?{type:'say',kind:'clarify'}:{type:'submit',text:expired.text,utteranceId:expired.id});
  }
  if(!e||e.id!==input.utteranceId){
   // Acoustically sequential input; recover a stale tentative output before a new candidate.
   if(e?.pausedTurn===c.turnId&&!e.confirmed)out.push({type:'resume',turnId:e.pausedTurn});
   e={id:input.utteranceId,start:now,stop:null,active:false,activeSince:null,ranges:[],beganWhileListening:false,confirmed:false};this.evidence=e;
  }
  if(!e.confirmed&&e.originTurn!==undefined&&e.originTurn!==c.turnId){this.finish(e.id);return out;}
  if((!e.confirmed||this.pending)&&e.stop!==null&&!e.active&&!e.addressRouting&&now-e.stop>=this.timing.finalTimeoutMs){
   if(e.pausedTurn===c.turnId)out.push({type:'resume',turnId:c.turnId});
   this.finish(e.id,true);return out;
  }
  if(input.type==='address_pending'){
   // CallSession's final router has its own two-second deadline. Keep the
   // already-arrived endpoint alive until that verdict, not a second STT wait.
   e.addressRouting=input.revision;return out;
  }
  if(input.type==='address_background'){
   if(e.pausedTurn===c.turnId&&!e.confirmed)out.push({type:'resume',turnId:c.turnId});
   e.pausedTurn=undefined;e.recovered=true;return out;
  }
  if(input.type==='vad'){
   e.transcriptOnly=false;
   if(input.phase==='start'||input.phase==='activity'){
    if(!e.active){
     e.addressRouting=undefined;
     if(c.addressPending)e.recovered=false;
     if(!e.ranges.length){e.start=now;e.beganWhileListening=c.output==='idle';e.originTurn=c.output==='idle'?undefined:c.turnId;}
     e.active=true;e.activeSince=now;e.stop=null;e.ranges.push({start:input.audioMs,end:Infinity});
    }
   }else{
    // A short command can start and stop between timer ticks. Observe its
    // duration here too, before clearing the active interval.
    if(!spokenInterruption&&!e.confirmed&&e.activeSince!==null&&now-e.activeSince>=this.timing.vadPauseMs&&e.pausedTurn===undefined&&!e.recovered&&c.output!=='idle'){
     e.pausedTurn=c.turnId;out.push({type:'pause',turnId:c.turnId});
    }
    e.active=false;e.activeSince=null;e.stop=now;if(e.ranges.length)e.ranges.at(-1)!.end=input.audioMs;

   }
   return out;
  }
  const recent=e.ranges.length>0&&(e.active||(e.stop!==null&&now-e.stop<this.timing.finalTimeoutMs));
  const confirm=()=>{
   if(e!.confirmed)return;e!.confirmed=true;this.waitingSince=undefined;this.checked=false;
   if(c.output!=='idle')out.push({type:'cancel',turnId:c.turnId,reason:'confirmed_speech'});
   e!.pausedTurn=undefined;
  };
  if(input.type==='transcript'){
   if(!/[\p{L}\p{N}]/u.test(input.text))return out;
   const hint=russianTurnHint(input.text);
   const backchannel=hint==='backchannel'&&c.output==='speaking'&&!c.replyHasQuestion&&(e.stop??now)-e.start<=600;
   if(spokenInterruption&&backchannel)return out;
   const range=input.startMs!==null&&input.endMs!==null&&input.startMs<=input.endMs&&input.endMs<=input.audioMs
    ?{start:input.startMs,end:input.endMs}:undefined;
   const rangeAge=range?input.audioMs-range.end:Infinity;
   const fastYield=spokenInterruption&&c.output!=='idle'&&rangeAge<=quickYieldFreshnessMs&&quickYield(input.text);
   if(spokenInterruption&&!c.addressPending&&(!e.ranges.length||e.transcriptOnly)){
    // Audio ranges let the recognizer establish a candidate before local VAD.
    // Without VAD, ordinary speech can pause but waits for a verified turn.
    if(!range||rangeAge>=this.timing.finalTimeoutMs)return out;
    if(!e.transcriptOnly){
     e.transcriptOnly=true;e.start=now;e.beganWhileListening=c.output==='idle';e.originTurn=c.output==='idle'?undefined:c.turnId;
    }
    if(e.stop===null||range.end>e.ranges[0]?.end)e.stop=now;
    e.ranges=[range];
   }
   if(c.addressPending){
    // Streaming ASR can hear quiet speech that the local VAD misses. Its
    // bounded capture range permits a reversible pause, never authorization.
    if(!range||rangeAge>=this.timing.finalTimeoutMs)return out;
    if(!e.ranges.length){
     e.transcriptOnly=true;e.start=now;e.beganWhileListening=c.output==='idle';e.originTurn=c.output==='idle'?undefined:c.turnId;
    }
    if(e.transcriptOnly){e.ranges=[range];e.stop=now;}
    if(!e.partial||normalize(e.partial.text)!==normalize(input.text)||e.partial.startMs!==range.start){
     // Recovery applies to the checked words, not the whole Smart Turn.
     // The final ASR update may extend endMs without adding any new speech.
     e.partial={text:input.text,at:now,startMs:range.start};e.recovered=false;
    }
    if(!e.confirmed&&e.pausedTurn===undefined&&!e.recovered&&c.output!=='idle'){
     e.pausedTurn=c.turnId;out.push({type:'pause',turnId:c.turnId});
    }
    return out;
   }
   const overlap=input.startMs!==null&&input.endMs!==null
    ?e.ranges.some(r=>input.startMs!<=r.end&&input.endMs!>=r.start):recent;
   if(!overlap){
    const first=e.ranges[0];
    if(spokenInterruption&&e.active&&first&&range&&range.start>=0&&range.start<range.end&&
       first.start>range.end&&first.start-range.end<=leadToleranceMs&&rangeAge<=leadMaxAgeMs&&
       (input.confidence===null||input.confidence>=.65)&&!e.confirmed&&e.pausedTurn===undefined&&
       !e.recovered&&e.tentativeAt===undefined&&c.output!=='idle'){
     e.tentativeAt=now;e.pausedTurn=c.turnId;
     out.push({type:'pause',turnId:c.turnId});
    }
    // Never use a near miss as the first half of a growing transcript.
    return out;
   }
   if(e.tentativeAt!==undefined){e.tentativeAt=undefined;e.recovered=false;}
   const words=normalize(input.text).split(' '),previous=e.partial;
   const growing=previous&&now-previous.at>=300&&now-e.start>=500&&words.length>normalize(previous.text).split(' ').length&&words.slice(0,2).join(' ')===normalize(previous.text).split(' ').slice(0,2).join(' ')&&words.length>=3;
   const canConfirm=!spokenInterruption||!e.transcriptOnly||c.addressAuthorized;
   if(fastYield&&!e.confirmed){e.earlyYield=true;confirm();}
   else if(canConfirm&&!(c.output==='processing'&&isPresence(input.text))&&!backchannel&&((input.stable&&(input.confidence===null||input.confidence>=.65))||growing))confirm();
   else if(!e.confirmed&&e.pausedTurn===undefined&&!e.recovered&&c.output!=='idle'){e.pausedTurn=c.turnId;out.push({type:'pause',turnId:c.turnId});}
   if(!previous||normalize(previous.text)!==normalize(input.text))e.partial={text:input.text,at:now};
   return out;
  }
  if(input.type==='empty_turn'){
   if(e.earlyYield){this.finish(e.id,true);return out;}
   if(e.confirmed&&!this.pending){this.finish(e.id);return [{type:'say',kind:'clarify'}];}
   if(e.pausedTurn===c.turnId)out.push({type:'resume',turnId:c.turnId});
   this.finish(e.id,true);return out;
  }
  if(input.type==='endpoint'){
   const text=input.text.trim();if(!/[\p{L}\p{N}]/u.test(text)){
    if(e.pausedTurn===c.turnId)out.push({type:'resume',turnId:c.turnId});this.finish(e.id,true);return out;
   }
   if(spokenInterruption&&e.transcriptOnly&&!c.addressAuthorized&&
      (input.reason!=='smart_turn'||!e.ranges.length||input.audioMs<e.ranges[0].end||input.audioMs-e.ranges[0].end>=this.timing.finalTimeoutMs)){
    if(!e.confirmed&&e.pausedTurn===c.turnId)out.push({type:'resume',turnId:c.turnId});
    this.finish(e.id);return out;
   }
   if(!e.ranges.length&&!e.confirmed){this.finish(e.id);return out;}
   const hint=russianTurnHint(text);
   if(hint==='backchannel'&&c.output==='speaking'&&!c.replyHasQuestion&&(e.stop??now)-e.start<=600){
    if(e.pausedTurn!==undefined)out.push({type:'resume',turnId:e.pausedTurn});this.finish(e.id);return out;
   }
   if(c.output==='processing'&&isPresence(text)){if(e.pausedTurn!==undefined)out.push({type:'resume',turnId:e.pausedTurn});this.finish(e.id);out.push({type:'presence'});return out;}
   confirm();this.finish(e.id);
   if(hint==='wait'){this.pending=undefined;this.waitingSince=now;out.push({type:'say',kind:'ack_wait'},{type:'wait',untilMs:now+30000});return out;}
   const combined=this.pending?`${this.pending.text} ${text}`:text;
   this.pending=undefined;
   if(combined.length>MAX_UTTERANCE_CHARS)return [{type:'error',message:INPUT_TOO_LONG}];
   const combinedHint=russianTurnHint(combined);
   // A completed, recognized thought does not expire because speaking took
   // longer than thirty seconds. Bound missing finals and continuations by
   // their own silence windows instead of discarding valid long speech.
   if(c.joinLaughter && input.acousticCue==='laughter' && text!=='(смех)' && e.beganWhileListening){
    this.pending={text:combined,id:input.utteranceId,kind:'laughter',until:now+1200};return out;
   }
   if(combinedHint==='incomplete'||combinedHint==='opening'){
    this.pending={text:combined,id:input.utteranceId,kind:combinedHint,until:now+(combinedHint==='opening'?1200:2000)};return out;
   }
   out.push({type:'submit',text:combined,utteranceId:input.utteranceId});
  }
  return out;
 }
}
