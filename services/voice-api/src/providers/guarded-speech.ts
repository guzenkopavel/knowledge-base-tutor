import {PcmLoopDetector} from './pcm-loop.ts';
import type {Trace} from '../diagnostics.ts';

type Emit=(pcm:Buffer)=>Promise<void>;
type Read=(signal:AbortSignal,emit:Emit)=>Promise<void>;
type Guard={
  signal:AbortSignal; segmentId:number; trace?:Trace;
  remainingMs:()=>number; claimRetry:()=>boolean;
};

const maxBytes=4*24000*2;
const deliveryMarginMs=700;
const minRetryMs=850;
const maxRetryMs=1350;

// The deadline belongs to the previous phrase, never to the arrival of a
// provider packet. It must release the original even during a stalled read.
export async function guardedSpeech(guard:Guard,read:Read,emit:Emit){
  const {signal,segmentId,trace,remainingMs}=guard;
  const detector=new PcmLoopDetector();
  const budget=segmentId>0 ? Math.min(3200,remainingMs()-deliveryMarginMs) : 0;
  let holding=budget>=minRetryMs;
  const deadline=performance.now()+budget;
  const spare=()=>Math.min(deadline-performance.now(),remainingMs()-deliveryMarginMs);
  let buffered:Buffer[]=[];
  let bytes=0;
  let detected=false;
  let drain:Promise<void>|undefined;
  const release=()=>{
    if(!holding)return;
    holding=false;
    const pending=buffered;
    buffered=[];
    drain=(async()=>{
      for(const pcm of pending){signal.throwIfAborted();await emit(pcm);}
    })();
    // The timer may win while read() awaits the next SSE event.
    void drain.catch(()=>{});
  };
  const timer=holding ? setTimeout(release,budget) : undefined;
  try{
    await read(signal,async pcm=>{
      bytes+=pcm.length;
      if(holding && (bytes>maxBytes || spare()<=0))release();
      if(holding)buffered.push(Buffer.from(pcm));
      else{
        if(drain)await drain;
        signal.throwIfAborted();
        await emit(pcm);
      }
      if(detected)return;
      const hit=detector.push(pcm);
      if(!hit)return;
      detected=true;
      trace?.('tts.pcm_loop',{segmentId,...hit,phase:holding?'held':'streaming'});
    });
    signal.throwIfAborted();
    clearTimeout(timer);
    if(!holding){if(drain)await drain;return;}
    if(detected){
      const timeLeft=spare();
      if(timeLeft>=minRetryMs && guard.claimRetry()){
        const retry=AbortSignal.timeout(Math.floor(Math.min(maxRetryMs,timeLeft)));
        const attempt=AbortSignal.any([signal,retry]);
        // Release fallback independently of HTTP body cancellation/cleanup.
        retry.addEventListener('abort',release,{once:true});
        const candidate:Buffer[]=[];
        const check=new PcmLoopDetector();
        let size=0;
        trace?.('tts.repair',{segmentId,phase:'start',remainingMs:Math.floor(timeLeft)});
        try{
          await read(attempt,async pcm=>{
            attempt.throwIfAborted();
            size+=pcm.length;
            if(size>maxBytes || check.push(pcm))throw new Error('Rejected replacement audio');
            candidate.push(Buffer.from(pcm));
          });
          attempt.throwIfAborted();
          if(!holding || !check.hasSignal || size<bytes/4 || spare()<=0)throw new Error('No safe replacement');
          buffered=candidate;
          trace?.('tts.repair',{segmentId,phase:'replaced',bytes:size});
        }catch{
          signal.throwIfAborted();
          trace?.('tts.repair',{segmentId,phase:'original',reason:retry.aborted?'deadline':'rejected'});
        }finally{retry.removeEventListener('abort',release);}
      }else trace?.('tts.repair',{segmentId,phase:'original',reason:timeLeft<minRetryMs?'deadline':'budget'});
    }
    release();
    await drain;
  }finally{clearTimeout(timer);}
}
