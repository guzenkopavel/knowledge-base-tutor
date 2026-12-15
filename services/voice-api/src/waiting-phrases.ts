import { defaultGreeting } from '@voice/voice-protocol/default-persona';
import { readSerenaClip } from './serena-bank.ts';
import type {Config} from './config.ts';
import {ttsProvider} from './providers/tts.ts';
import type {SpeechChunk} from './providers/qwen.ts';
export const phraseText = {
  greeting: defaultGreeting,
  presence: 'Да, я здесь.',
  generic: 'Секунду.',
  ack_wait: 'Хорошо.',
  clarify: 'Я не расслышала. Повторишь?',
  ready_check: 'Я здесь. Продолжим?',
} as const;
export type PhraseKind = keyof typeof phraseText;
export const phraseVariants: Record<PhraseKind, readonly string[]> = {
  greeting: [phraseText.greeting],
  presence: [phraseText.presence],
  generic: [phraseText.generic, 'Один момент.', 'Сейчас.'],
  ack_wait: [phraseText.ack_wait],
  clarify: [phraseText.clarify],
  ready_check: [phraseText.ready_check],
};
export type CachedSpeech={text:string;chunks:SpeechChunk[]};
export class WaitingPhrases{
 private cache=new Map<string,CachedSpeech>();private key='';
 // The caller supplies its last phrase: rotation never leaks between conversations.
 get(kind:PhraseKind,previousText?:string){
  const available=phraseVariants[kind].flatMap(text=>{const speech=this.cache.get(text);return speech?[speech]:[];});
  if(!available.length)return;
  const next=available[(available.findIndex(s=>s.text===previousText)+1)%available.length];
  return next.text===previousText&&phraseVariants[kind].length>1?undefined:next;
 }
 async prepare(config:Config){
  if (config.WAITING_PHRASES_MODE === 'off') {
    this.key = '';
    this.cache.clear();
    return;
  }
  const tts=ttsProvider(config);if(!tts.configured)return;
  const key=`${tts.name}:${tts.model}:${tts.voice}:${tts.instruction}:${'cacheKey' in tts?tts.cacheKey:''}`;
  const texts=[...new Set(Object.values(phraseVariants).flat())];
  if(this.key===key&&this.cache.size===texts.length)return;
  this.key=key;this.cache.clear();
  const worker=async()=>{for(let text=texts.shift();text;text=texts.shift()){
   const chunks:SpeechChunk[]=[];
   try{
    if (tts.name === 'OpenRouter' && tts.model === 'qwen/qwen3-tts-1.7b' && tts.voice === 'serena' && !tts.instruction) {
      const prepared = await readSerenaClip(text);
      if (prepared) {
        if (this.key === key) this.cache.set(text, {text, chunks: prepared});
        continue;
      }
    }
    const speech=await tts.openSpeech({key:tts.key,model:tts.model,voice:tts.voice,url:tts.url,instruction:tts.instruction,signal:AbortSignal.timeout(10000),onAudio:c=>chunks.push(c),onSegmentEnd:()=>{}});
    speech.append(text);await speech.finish();if(this.key===key&&chunks.length)this.cache.set(text,{text,chunks});
   }catch{/* An unavailable filler must never block an answer. */}
  }};
  await Promise.all([worker(),worker()]);
 }
}
