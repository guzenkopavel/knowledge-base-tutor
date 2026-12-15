import { speechQueue } from './speech-queue.ts';
import type { SpeechOptions } from './types.ts';
import { getVoiceCapabilities,plainSpeechText,renderNativeRecipe } from '../voice-capabilities.ts';

const geminiFlashLite = 'google/gemini-3.8-flash-lite-tts';
export function speechInstruction(model: string, override?: string) {
  if (model === geminiFlashLite) {
    return override ?? 'Говори по-русски, как взрослая собеседница в обычном разговоре. Голос тёплый, спокойный, интонация сдержанная. Говори слитно, чуть быстрее среднего разговорного темпа. На запятых делай едва заметную паузу, между предложениями — короткую, на один вдох. Чётко произноси окончания слов.';
  }
  if (model.startsWith('qwen/') && model !== 'qwen/qwen3-tts-1.7b') {
    return override ?? 'Speak in Russian in a calm conversational tone. Keep intonation restrained and pitch steady, with a moderate conversational pace and short natural pauses. No theatrical emotion, singing, breathiness, exaggerated cheerfulness or advertising delivery. Read only the supplied text.';
  }
}

/** One HTTP audio stream per appended utterance. Each turn owns its abort controller. */
export async function openSpeech(options: SpeechOptions, fetcher:typeof fetch=fetch) {
  // OpenRouter reserves credit for each in-flight request. Finish downloading
  // the current stream before starting another; its audio may still be playing.
  return speechQueue(options, async (text, segmentId, signal, onAudio) => {
    signal.throwIfAborted();
    const started=performance.now();
    options.trace?.('tts.request',{segmentId});
    const fish=options.model.startsWith('fish-audio/');
    const qwenTogether = options.model === 'qwen/qwen3-tts-1.7b';
    let provider;
    if (options.model === geminiFlashLite) {
      // Same model and voice on both endpoints. Interleaved local probes found
      // lower first-PCM latency on Vertex; keep Studio available on failure.
      provider = { order: ['google-vertex/global','google-ai-studio'], allow_fallbacks: true };
    } else if (qwenTogether) {
      provider = { only: ['together'], allow_fallbacks: false };
    } else if (fish) {
      provider = { only: ['fish-audio'], allow_fallbacks: false };
    } else if (options.model === 'x-ai/grok-voice-tts-1.0') {
      provider = { options: { xai: { language: 'ru', output_format: { codec: 'pcm', sample_rate: 24000 } } } };
    } else if (options.model.startsWith('qwen/') && options.instruction) {
      provider = { options: { alibaba: { instruction: options.instruction } } };
    }
    const response=await fetcher(options.url,{
      method:'POST',headers:{Authorization:`Bearer ${options.key}`,'Content-Type':'application/json'},
      body:JSON.stringify({model:options.model,input:options.nativeRecipe?
        renderNativeRecipe(getVoiceCapabilities({provider:'openrouter',model:options.model,voice:options.voice,language:options.language??'auto'}),options.nativeRecipe,text):plainSpeechText('openrouter',text),voice:options.voice,response_format:'pcm',
        ...(options.model === geminiFlashLite && options.instruction ? {instructions: options.instruction} : {}),
        ...(provider?{provider}:{}),
      }),signal,
    });
    options.trace?.('tts.headers',{segmentId,status:response.status,latencyMs:Math.round(performance.now()-started)});
    if(signal.aborted){await response.body?.cancel();signal.throwIfAborted();}
    if(!response.ok){await response.body?.cancel();throw new Error(`OpenRouter TTS: HTTP ${response.status}. Проверьте ключ, баланс и доступ к модели.`);}
    if(!response.headers.get('content-type')?.startsWith('audio/pcm') || !response.body){await response.body?.cancel();throw new Error('OpenRouter TTS: expected PCM audio');}
    const format=response.headers.get('content-type')!;
    const rate=format.match(/;\s*rate\s*=\s*"?(\d+)/i)?.[1],channels=format.match(/;\s*channels\s*=\s*"?(\d+)/i)?.[1];
    const sampleRate=rate?Number(rate):(fish || qwenTogether)?NaN:24000;
    if(!(fish?[24000,44100]:[24000]).includes(sampleRate)||(channels&&Number(channels)!==1)){
      await response.body.cancel();throw new Error('OpenRouter TTS: incompatible PCM format; expected mono PCM at a supported sample rate');
    }
    const reader=response.body.getReader();let tail=Buffer.alloc(0);let bytes=0;
    try {
      while(true){
        const {done,value}=await reader.read();signal.throwIfAborted();if(done)break;
        const chunk=Buffer.concat([tail,Buffer.from(value)]);const even=chunk.length-(chunk.length%2);
        tail=Buffer.from(chunk.subarray(even));
        if(even){
          if(!bytes)options.trace?.('tts.first_pcm',{segmentId,latencyMs:Math.round(performance.now()-started),sampleRate});
          bytes+=even;await onAudio({pcm:chunk.subarray(0,even).toString('base64'),sampleRate,segmentId,text});
        }
      }
      if(!bytes || tail.length)throw new Error('OpenRouter TTS: empty or incomplete PCM stream');
      options.onSegmentEnd(segmentId,text);
      options.trace?.('tts.segment_done',{segmentId,latencyMs:Math.round(performance.now()-started),bytes});
    } finally {await reader.cancel().catch(()=>{});reader.releaseLock();}
  });
}
