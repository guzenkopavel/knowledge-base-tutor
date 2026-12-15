import type { SpeechOptions } from './types.ts';
import { readNDJSON } from './ollama.ts';
import { speechQueue } from './speech-queue.ts';

/** SpeechKit v3 returns NDJSON with base64 PCM, interleaved with text/timing events. */
export async function openSpeech(options:SpeechOptions,fetcher:typeof fetch=fetch){
  return speechQueue(options,async (text,segmentId,signal,onAudio)=>{
    signal.throwIfAborted();
    const response=await fetcher(options.url,{
      method:'POST',headers:{Authorization:`Api-Key ${options.key}`,'Content-Type':'application/json'},signal,
      // v3 otherwise rejects answers longer than 250 normalized characters.
      body:JSON.stringify({model:options.model,text,unsafeMode:true,
        hints:[{voice:options.voice},...(options.instruction?[{role:options.instruction}]:[])],
        outputAudioSpec:{rawAudio:{audioEncoding:'LINEAR16_PCM',sampleRateHertz:'24000'}},
      }),
    });
    if(signal.aborted){await response.body?.cancel();signal.throwIfAborted();}
    if(!response.ok||!response.body){await response.body?.cancel();throw new Error(`SpeechKit: HTTP ${response.status}. Проверьте ключ, права SpeechKit и баланс.`);}
    let tail=Buffer.alloc(0),bytes=0;
    try{
      for await(const event of readNDJSON(response.body)){
        signal.throwIfAborted();
        if(!event.result||typeof event.result!=='object')throw new Error('Missing result');
        const data=event.result.audioChunk?.data;
        if(data===undefined||data==='')continue;
        if(typeof data!=='string'||!/^[A-Za-z0-9+/]+={0,2}$/.test(data))throw new Error('Invalid audio');
        const chunk=Buffer.concat([tail,Buffer.from(data,'base64')]),even=chunk.length-(chunk.length%2);
        tail=Buffer.from(chunk.subarray(even));
        if(even){bytes+=even;await onAudio({pcm:chunk.subarray(0,even).toString('base64'),sampleRate:24000,segmentId,text});}
      }
    }catch{
      signal.throwIfAborted();throw new Error('SpeechKit: invalid synthesis stream');
    }
    signal.throwIfAborted();
    if(!bytes||tail.length)throw new Error('SpeechKit: empty or incomplete PCM stream');
    options.onSegmentEnd(segmentId,text);
  });
}
