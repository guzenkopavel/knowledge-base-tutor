import type { Config } from '../config.ts';
import type { SpeechOptions } from './types.ts';
import { speechQueue } from './speech-queue.ts';
import { getVoiceCapabilities,plainSpeechText,renderNativeRecipe,resolveDelivery } from '../voice-capabilities.ts';

export function grokSpeechSettings(config: Config) {
  return { language:config.GROK_TTS_LANGUAGE, speed:config.GROK_TTS_SPEED,
    optimize_streaming_latency:config.GROK_TTS_LATENCY };
}

/** HTTP streams PCM as it is generated; the common queue bounds playback and owns cancellation. */
export async function openSpeech(options: SpeechOptions, settings: ReturnType<typeof grokSpeechSettings>, fetcher: typeof fetch = fetch) {
  // Keep the HTTP reader moving through short player stalls. The serial queue
  // owns the 2 s bound and emits segment_end only after ordered delivery.
  const readAhead=options.conversationReply&&options.voice==='liora'&&!options.nativeRecipe;
  return speechQueue(options, async (text, segmentId, signal, onAudio) => {
    signal.throwIfAborted();
    // Grok has no free-form style instructions. Use only its restrained, documented style.
    const capabilities=getVoiceCapabilities({provider:'grok',model:options.model,voice:options.voice,language:settings.language});
    const delivery=options.delivery??resolveDelivery(capabilities,options.tone,options.behavior);
    const input=options.nativeRecipe?renderNativeRecipe(capabilities,options.nativeRecipe,text):
      delivery.recipeVersion!==undefined&&delivery.applied.startsWith('grok.')?renderNativeRecipe(capabilities,{id:delivery.applied,version:delivery.recipeVersion!},text):plainSpeechText('grok',text);
    const delay = segmentId===0 && options.conversationReply && !options.nativeRecipe ? options.firstAudioRetryMs : 0;
    // Keep the same queue lease. A child timeout never cancels the caller or a later segment.
    const run = async (attempt:number, attemptSignal:AbortSignal, timer?:ReturnType<typeof setTimeout>) => {
      const started = performance.now();
      options.trace?.('tts.request', {segmentId,attempt});
      const response = await fetcher(options.url, {
        method:'POST', signal:attemptSignal,
        headers:{ Authorization:`Bearer ${options.key}`, 'Content-Type':'application/json' },
        body:JSON.stringify({ text:input, voice_id:options.voice, ...settings,
          output_format:{codec:'pcm',sample_rate:24000}, text_normalization:true, with_timestamps:false }),
      });
      options.trace?.('tts.headers', {segmentId,attempt,status:response.status,latencyMs:Math.round(performance.now()-started)});
      if (attemptSignal.aborted) { await response.body?.cancel(); attemptSignal.throwIfAborted(); }
      if (!response.ok) {
        clearTimeout(timer);
        await response.body?.cancel();
        throw new Error(`Grok TTS: HTTP ${response.status}. Проверьте ключ xAI, баланс и доступ к голосу.`);
      }
      const format = response.headers.get('content-type') ?? '';
      const rate = format.match(/;\s*rate\s*=\s*"?(\d+)/i)?.[1];
      const channels = format.match(/;\s*channels\s*=\s*"?(\d+)/i)?.[1];
      if (!format.startsWith('audio/pcm') || !response.body || (rate && Number(rate)!==24000) || (channels && Number(channels)!==1)) {
        clearTimeout(timer);
        await response.body?.cancel();
        throw new Error('Grok TTS: ожидается моно PCM16 24000 Гц.');
      }
      const reader = response.body.getReader();
      const cancelRead = () => { void reader.cancel().catch(()=>{}); };
      attemptSignal.addEventListener('abort',cancelRead,{once:true});
      let tail = Buffer.alloc(0), bytes = 0;
      try {
        while (true) {
          const readAt=performance.now();
          const {done,value} = await reader.read();
          attemptSignal.throwIfAborted(); if (done) break;
          const durationMs=Math.round(performance.now()-readAt);
          if(bytes&&durationMs>=250)options.trace?.('tts.read_gap',{segmentId,durationMs});
          const chunk = Buffer.concat([tail,value]), even = chunk.length - chunk.length%2;
          tail = Buffer.from(chunk.subarray(even));
          if (even) {
            if (!bytes) {
              clearTimeout(timer);
              options.trace?.('tts.first_pcm', {segmentId,attempt,sampleRate:24000,latencyMs:Math.round(performance.now()-started)});
            }
            bytes += even;
            await onAudio({pcm:chunk.subarray(0,even).toString('base64'),sampleRate:24000,segmentId,text});
          }
        }
        attemptSignal.throwIfAborted();
        if (!bytes || tail.length) throw new Error('Grok TTS: пустой или неполный PCM-поток.');
        if(!readAhead)options.onSegmentEnd(segmentId,text);
        options.trace?.('tts.segment_done', {segmentId,bytes,latencyMs:Math.round(performance.now()-started)});
      } finally {
        clearTimeout(timer);
        attemptSignal.removeEventListener('abort',cancelRead);
        await reader.cancel().catch(()=>{});
        reader.releaseLock();
      }
    };
    if (!delay) return run(1,signal);
    const stalled = new AbortController();
    const timer = setTimeout(()=>stalled.abort(new DOMException('No initial PCM','TimeoutError')),delay);
    try {
      await run(1,AbortSignal.any([signal,stalled.signal]),timer);
    } catch (error) {
      signal.throwIfAborted();
      if (!stalled.signal.aborted) throw error;
      options.trace?.('tts.retry',{segmentId,attempt:2,reason:'first_pcm_timeout',durationMs:delay});
      await run(2,signal);
    } finally { clearTimeout(timer); }
  },false,0,readAhead?(id,text)=>options.onSegmentEnd(id,text):undefined);
}
