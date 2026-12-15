import { editorialOpenings } from './providers/convfill.ts';
import { readSerenaClip } from './serena-bank.ts';
import type { openSpeech, SpeechChunk } from './providers/qwen.ts';
import type { ttsProvider } from './providers/tts.ts';

const maxDurationMs = 4500;
const editorial = new Set<string>(Object.values(editorialOpenings));

// Only finished, short audio competes for the lead. A partial HTTP response can
// fail or stall. Buffer it privately so it cannot leave a half-spoken opening.
export async function openingAudio(text:string, tts:ReturnType<typeof ttsProvider>, synthesize:typeof openSpeech, signal:AbortSignal) {
  signal.throwIfAborted();
  if (editorial.has(text) && tts.model==='qwen/qwen3-tts-1.7b' && tts.voice==='serena' && tts.name==='OpenRouter' && !tts.instruction) {
    const cached=await readSerenaClip(text);
    if(cached) return cached.reduce((ms,c)=>ms+Buffer.byteLength(c.pcm,'base64')/48,0)<=maxDurationMs ? cached : [];
  }
  const chunks:SpeechChunk[]=[];
  let duration=0;
  const speech=await synthesize({key:tts.key,model:tts.model,voice:tts.voice,url:tts.url,instruction:tts.instruction,signal,
    onAudio:chunk=>{
      signal.throwIfAborted();
      duration+=Buffer.byteLength(chunk.pcm,'base64')*500/chunk.sampleRate;
      if(duration>maxDurationMs)throw new Error('Opening exceeds duration limit');
      chunks.push(chunk);
    },onSegmentEnd:()=>{}});
  try { speech.append(text); await speech.finish(); return chunks; }
  finally { speech.close(); }
}
