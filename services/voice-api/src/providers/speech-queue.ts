import type { SpeechOptions, SpeechChunk } from './types.ts';
import { sharedTtsBudget,speechQuota,TtsBudgetError } from './tts-budget.ts';

type SpeechGroup = {text:string; count:number};
export function speechQueue(options: Pick<SpeechOptions, 'signal' | 'onAudio'> & Partial<Pick<SpeechOptions,'url'|'owner'|'quota'|'trace'>>, synthesize: (text: string, id: number, signal: AbortSignal, onAudio: (chunk: SpeechChunk) => Promise<void>, count:number) => Promise<void>, prefetch = false, combinePendingChars = 0, bufferedEnd?:(id:number,text:string)=>void) {
  options.signal.throwIfAborted();
  const controller = new AbortController();
  const signal = AbortSignal.any([options.signal, controller.signal]);
  const identity=speechQuota(options);let inFlight=0;
  let pending: SpeechGroup | undefined;
  const run = async (group: SpeechGroup, id: number, previous: Promise<void>) => {
    const kind=options.quota?.kind??(prefetch&&inFlight>0?'prefetch':'useful');inFlight++;
    const queuedAt=performance.now();
    let lease:Awaited<ReturnType<typeof sharedTtsBudget.acquire>>;
    try{lease=await sharedTtsBudget.acquire({...identity,kind,signal});}
    catch(error){inFlight--;options.trace?.('tts.budget',{segmentId:id,phase:'rejected',mode:kind,
      durationMs:Math.round(performance.now()-queuedAt),reason:error instanceof TtsBudgetError?error.code:'canceled'});throw error;}
    const requestSignal=lease.signal;
    options.trace?.('tts.budget',{segmentId:id,phase:'dispatch',mode:kind,durationMs:Math.round(performance.now()-queuedAt),...sharedTtsBudget.state(identity.group)});
    let timer: ReturnType<typeof setTimeout> | undefined;
    const arm = () => { timer = setTimeout(() => controller.abort(new DOMException('Speech provider timeout', 'TimeoutError')), 30000); };
    // Only serial streams may read ahead. Do not retain a second group's PCM.
    let drain=previous,queuedMs=0;
    const onAudio = async (chunk: SpeechChunk) => {
      requestSignal.throwIfAborted();
      clearTimeout(timer);
      // Network time excludes backpressure from the player.
      // Those waits must not spend the provider's network timeout.
      let abort!: () => void;
      const aborted = new Promise<never>((_resolve, reject) => {
        abort = () => reject(requestSignal.reason);
        requestSignal.addEventListener('abort', abort, { once: true });
      });
      try {
        const duration=Buffer.byteLength(chunk.pcm,'base64')*500/chunk.sampleRate;
        const buffer=bufferedEnd&&!prefetch&&duration<=2000;
        if(buffer&&queuedMs+duration>2000)await Promise.race([drain,aborted]);
        queuedMs+=duration;
        drain=drain.then(async()=>{
          requestSignal.throwIfAborted();
          await options.onAudio(chunk);
          queuedMs-=duration;
        });
        if(buffer)void drain.catch(error=>controller.abort(error));
        else await Promise.race([drain,aborted]);
      } finally { requestSignal.removeEventListener('abort', abort); if (!requestSignal.aborted) arm(); }
      requestSignal.throwIfAborted();
    };
    try {
      if (pending === group) pending = undefined;
      requestSignal.throwIfAborted();
      arm();
      await synthesize(group.text, id, requestSignal, onAudio, group.count);
    }
    finally { clearTimeout(timer);inFlight--;lease.release();options.trace?.('tts.budget',{segmentId:id,phase:'release',mode:kind}); }
    // Return the provider slot after transport cleanup, before local playout drains.
    if(bufferedEnd){
      requestSignal.throwIfAborted();
      let abort!:()=>void;
      const aborted=new Promise<never>((_,reject)=>{
        abort=()=>reject(requestSignal.reason);
        requestSignal.addEventListener('abort',abort,{once:true});
      });
      try{await Promise.race([drain,aborted]);requestSignal.throwIfAborted();bufferedEnd(id,group.text);}
      finally{requestSignal.removeEventListener('abort',abort);}
    }
  };
  let queue = Promise.resolve();
  let startAfter = queue;
  let failure: { error: unknown } | undefined;
  let nextId = 0;
  let ending = false;
  return {
    append(text:string){
      signal.throwIfAborted();if(ending)throw new Error('Speech input is finished');
      const trimmed=text.trim();
      if(!trimmed)return;
      if (pending && pending.text.length + 1 + trimmed.length <= combinePendingChars) {
        pending.text += ' ' + trimmed;
        pending.count++;
        return;
      }
      const group = {text:trimmed,count:1};
      if (combinePendingChars) pending = group;
      const id=nextId++, previous=queue;
      // At most the current stream and one future stream may be in flight.
      const ready=prefetch?startAfter:previous;startAfter=previous;
      const task=ready.then(()=>{
        signal.throwIfAborted();if(failure)throw failure.error;
        return run(group,id,previous);
      }).catch(error=>{failure??={error};throw error;});
      void task.catch(()=>{});
      queue=previous.then(()=>task);void queue.catch(error=>controller.abort(error));
    },
    finish(){ending=true;return queue;},
    get done(){return queue;},
    close(){controller.abort();},
  };
}
