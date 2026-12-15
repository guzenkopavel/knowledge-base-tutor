import type { VoiceEvent } from './voice-input.ts';
import { type RecordedPhrase,type LoadedPhrase,recordingAudio, ReactionHistory } from './reaction-pack.ts';
import { shortAckEligible,type decideReaction,type ReactionContext } from './providers/jev.ts';
import type { Trace } from './diagnostics.ts';
import { avoidUnpromptedReaction } from './conversation-policy.ts';

type Utterance = {
  id: number; since: number; active: boolean; text: string; laughter: boolean;
  tried: boolean; triedLaughter: boolean; sent: boolean;
};
type Settings = {
  pack: RecordedPhrase[]; history: ReactionHistory; key: string; decide: typeof decideReaction;
  context: () => Pick<ReactionContext,'previousAssistant'|'previousUser'|'behavior'|'heard'|'onPrompt'>;
  filterCandidates?:(id:number,candidates:(RecordedPhrase&{heard:number})[])=>(RecordedPhrase&{heard:number})[];
  send: (id:number, clip:LoadedPhrase) => unknown; trace: Trace;
};

// This path never owns a dialogue turn. Only a terminal voice event can submit speech to GLM.
export class ListenerFeedback {
  private current?: Utterance;
  private pending?: AbortController;
  private sent?: {id:number; clip:string; turn:number};
  private carriedTo?:number;
  private lastSentAt=-Infinity;
  constructor(private settings:Settings) {}

  stop() { this.pending?.abort(); this.pending=undefined; this.current=undefined; }
  covered(id:number) { return this.sent?.turn===this.settings.history.nextTurn && (this.sent.id===id || this.carriedTo===id); }
  coveredId(id:number){return this.covered(id)?this.sent?.id:undefined;}
  started(id:number) {
    if(this.sent?.id===id)this.settings.history.heard(this.sent.clip,this.sent.turn);
  }

  observe(event:VoiceEvent, laughterPrefix?:{id:number;text:string}) {
    if(!('utteranceId' in event))return;
    if(event.type==='endpoint' || event.type==='empty_turn') {
      if(this.current?.id===event.utteranceId)this.stop();
      return;
    }
    if(event.type==='vad' && event.phase!=='stop' && this.current?.id!==event.utteranceId){
      this.stop();
      if(laughterPrefix && this.covered(laughterPrefix.id))this.carriedTo=event.utteranceId;
      this.current={id:event.utteranceId,since:event.audioMs,active:true,text:'',laughter:Boolean(laughterPrefix),tried:false,triedLaughter:false,sent:false};
    }
    const u=this.current;
    if(!u || u.id!==event.utteranceId || u.sent || this.covered(u.id))return;
    if(event.type==='vad'){
      u.active=event.phase!=='stop';
      if(!u.active){this.pending?.abort();return;}
      if(event.acousticCue==='laughter')u.laughter=true;
    }
    if(event.type==='transcript')u.text=event.text;
    const age=event.audioMs-u.since;
    if(!u.active || this.pending || performance.now()-this.lastSentAt<15000 || avoidUnpromptedReaction.test(u.text))return;
    if(u.laughter ? (u.triedLaughter || age<(laughterPrefix?250:1000)) : (u.tried || age<3200 || u.text.trim().split(/\s+/).length<6))return;
    const {pack,history}=this.settings;
    let candidates=history.candidates(pack,history.nextTurn).filter(p=>u.laughter?p.whileListening==='laugh':Boolean(p.whileListening));
    if(this.settings.filterCandidates)candidates=this.settings.filterCandidates(u.id,candidates);
    if(!candidates.length)return;
    u.tried=true;
    if(u.laughter)u.triedLaughter=true;
    const controller=new AbortController();
    this.pending=controller;
    const signal=AbortSignal.any([controller.signal,AbortSignal.timeout(1400)]);
    void (async()=>{
      try{
        const context:ReactionContext={
          utterance:[laughterPrefix?.text,u.text].filter(Boolean).join(' '),output:'listening',whileListening:true,candidates,...this.settings.context(),
          ...(u.laughter&&{acousticCue:'laughter' as const}),
        };
        const result=await this.settings.decide(this.settings.key,context,signal);
        if(signal.aborted || this.current!==u || !u.active || avoidUnpromptedReaction.test(u.text))return;
        const candidate=candidates.find(p=>p.id===result.choice);
        const minimumConfidence=candidate?.whileListening==='laugh' && !u.laughter ? .78 : .55;
        const eligible=Boolean(candidate && ((result.suitability??0)>=.50 && result.confidence>=minimumConfidence ||
          shortAckEligible(candidate,result,candidate.recording?.durationMs,{...context,utterance:u.text})));
        this.settings.trace('listener.decision',{utteranceId:u.id,action:result.choice,confidence:result.confidence,suitability:result.suitability??0,status:eligible?'eligible':result.choice==='quiet'?'quiet':'low_confidence'});
        if(!eligible)return;
        const clip=pack.find(p=>p.id===result.choice)!;
        const audio=recordingAudio(clip);if(!audio||Buffer.byteLength(audio.pcm,'base64')/2/audio.sampleRate>1.5)return;
        if(this.settings.send(u.id,{...clip,audio})===false)return;
        u.sent=true;
        this.lastSentAt=performance.now();
        this.sent={id:u.id,clip:clip.id,turn:history.nextTurn};
        this.settings.trace('listener.clip',{utteranceId:u.id,action:clip.id});
      }catch{
        this.settings.trace('listener.skip',{utteranceId:u.id,reason:controller.signal.aborted?'cancelled':signal.aborted?'timeout':'unavailable'});
      }finally{if(this.pending===controller)this.pending=undefined;}
    })();
  }
}
