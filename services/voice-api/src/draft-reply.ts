import type {VoiceReply} from './providers/cloud-reply.ts';
import type {VoiceDelivery,VoiceTone,VoicePace} from './voice-delivery.ts';
import type {SpeechChunk} from './providers/qwen.ts';
import type {Trace} from './diagnostics.ts';

export const normalizedInput=(text:string)=>text.toLocaleLowerCase().match(/[\p{L}\p{N}]+(?:['’-][\p{L}\p{N}]+)*/gu)?.join(' ')??'';
type Group={text:string;delivery?:VoiceDelivery};
export type DraftAudio={text:string;tone?:VoiceTone;pace?:VoicePace;chunks:SpeechChunk[]};
type Work={reply:(signal:AbortSignal,emit:(text:string,delivery?:VoiceDelivery)=>void)=>Promise<VoiceReply>;
 audio?:(text:string,tone:VoiceTone|undefined,signal:AbortSignal,pace?:VoicePace)=>Promise<SpeechChunk[]>};
// Transport/native work owns this slot until its promise actually settles,
// including after abort. There is no waiting queue or timeout-based release.
export class DraftSlot{
 private occupied=false;
 acquire(){if(this.occupied)return;this.occupied=true;return()=>{this.occupied=false;};}
 get busy(){return this.occupied;}
}
export const processDraftSlot=new DraftSlot();

export class DraftReply{
 readonly started=performance.now();readonly deadline=this.started+30000;
 private controller=new AbortController();private audioController=new AbortController();
 private groups:Group[]=[];private bytes=0;private chars=0;private promoted=false;
 private emit?:(text:string,delivery?:VoiceDelivery)=>void;
 private ttl:ReturnType<typeof setTimeout>;private budget:ReturnType<typeof setTimeout>;
 private audioWork:Promise<void>=Promise.resolve();private cached?:DraftAudio;private audioStarted=false;
 private done:Promise<VoiceReply>;
 private settled:Promise<void>;
 constructor(readonly key:string,readonly input:string,readonly context:string,work:Work,release:()=>void,private trace:Trace=()=>{},private stopWork:()=>void=()=>{}){
  this.ttl=setTimeout(()=>this.cancel('ttl'),6000);
  this.budget=setTimeout(()=>this.cancel('deadline'),30000);
  const signal=this.controller.signal;
  this.done=Promise.resolve().then(()=>work.reply(signal,(text,delivery)=>{
   signal.throwIfAborted();
   this.bytes+=Buffer.byteLength(text);this.chars+=text.length;
   if(this.promoted){this.emit?.(text,delivery);return;}
   if(this.bytes>4096||Math.ceil(this.chars/3)>128){this.cancel('text_cap');signal.throwIfAborted();}
   this.groups.push({text,delivery});
   if(!this.audioStarted&&work.audio){
    this.audioStarted=true;
    if(text.length<=120){
     this.trace('draft.tts',{status:'started',characters:text.length,estimated:true});
     this.audioWork=work.audio(text,delivery?.tone,AbortSignal.any([signal,this.audioController.signal]),delivery?.pace)
      .then(chunks=>{
       if(this.audioController.signal.aborted||signal.aborted)return;
       let seconds=0;
       for(const c of chunks){if(c.text!==text)throw new Error('Draft audio text mismatch');seconds+=Buffer.from(c.pcm,'base64').length/2/c.sampleRate;}
       if(!chunks.length||seconds>5)throw new Error('Draft audio cap');
       this.cached={text,tone:delivery?.tone,pace:delivery?.pace,chunks};
       this.trace('draft.tts',{status:'ready',characters:text.length,pcmMs:Math.round(seconds*1000),estimated:true});
      }).catch(()=>this.trace('draft.tts',{status:'discarded',characters:text.length,estimated:true}));
    }
   }
  }));
  // Keep the rejection handled even when a candidate is discarded before claim.
  void this.done.then(stopWork,stopWork);
  void this.done.catch(()=>this.cancel('provider_error'));
  this.settled=this.done.catch(()=>{}).then(()=>this.audioWork).finally(()=>{clearTimeout(this.budget);release();this.trace('draft.usage',{key,estimatedOutputTokens:Math.ceil(this.chars/3),estimated:true});});
  this.trace('draft.start',{key,estimated:true});
 }
 get valid(){return !this.controller.signal.aborted&&!this.promoted&&performance.now()<this.started+6000;}
 cancel(reason:string){if(this.controller.signal.aborted)return;this.stopWork();clearTimeout(this.ttl);this.cached=undefined;this.groups=[];this.controller.abort();this.audioController.abort();this.trace('draft.discard',{key:this.key,reason,estimatedTokens:Math.ceil(this.chars/3),estimated:true});}
 promote(emit:(text:string,delivery?:VoiceDelivery)=>void,signal:AbortSignal){
  if(!this.valid)throw new Error('Draft expired');
  this.promoted=true;clearTimeout(this.ttl);this.emit=emit;
  const abort=()=>this.cancel('turn_cancelled');
  signal.addEventListener('abort',abort,{once:true});if(signal.aborted)abort();
  for(const g of this.groups)emit(g.text,g.delivery);this.groups=[];
  this.trace('draft.promote',{key:this.key,leadMs:Math.round(performance.now()-this.started),estimatedTokens:Math.ceil(this.chars/3),estimated:true});
  // The text stream can finish while speculative TTS is still in flight.
  void this.settled.then(()=>signal.removeEventListener('abort',abort));
  return this.done;
 }
 takeAudio(text:string,tone?:VoiceTone,pace?:VoicePace,compatible=true){
  const cached=this.cached;this.cached=undefined;this.audioController.abort();
  const match=compatible&&cached?.text===text&&cached.tone===tone&&(cached.pace??'normal')===(pace??'normal');
  this.trace('draft.audio',{status:match?'used':'discarded',reason:match?'exact_match':cached?'text_or_delivery':'not_ready'});
  return match?cached:undefined;
 }
}

export class DraftReplies{
 private current?:DraftReply;private attempts=new Map<string,{start:number;end?:number}>();
 constructor(private slot=processDraftSlot,private trace:Trace=()=>{},private now=()=>performance.now()){}
 prepare(key:string,input:string,context:string,work:Work){
  if(this.attempts.has(key))return;
  this.invalidate('new_hypothesis');
  const release=this.slot.acquire();if(!release){this.trace('draft.skip',{reason:'process_busy'});return;}
  // One slot, one attempt per input. The transport may still be closing after cancellation.
  const interval:{start:number;end?:number}={start:this.now()};
  const stop=()=>{
   if(interval.end!==undefined)return;
   interval.end=this.now();
   this.trace('draft.work',{key,durationMs:Math.round(interval.end-interval.start),estimated:true});
  };
  this.attempts.set(key,interval);while(this.attempts.size>128)this.attempts.delete(this.attempts.keys().next().value!);
  this.current=new DraftReply(key,input,context,work,release,this.trace,stop);
 }
 take(key:string|undefined,input:string,context:string){
  const draft=this.current;this.current=undefined;
  const at=key===undefined?undefined:this.attempts.get(key);
  const remainingMs=at===undefined?30000:Math.max(1,Math.floor(30000-((at.end??this.now())-at.start)));
  if(draft?.valid&&draft.key===key&&normalizedInput(draft.input)===normalizedInput(input)&&draft.context===context)return {draft,remainingMs};
  draft?.cancel('final_or_context_changed');return {draft:undefined,remainingMs};
 }
 invalidate(reason:string){this.current?.cancel(reason);this.current=undefined;}
 clear(){this.invalidate('session_end');this.attempts.clear();}
}
