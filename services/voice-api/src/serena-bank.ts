import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import type { SpeechChunk } from './providers/types.ts';

// Changing model, voice, delivery instructions or PCM format requires a new bank.
export const bankDirectory = new URL('../assets/qwen3-1.7b-serena-ru-pcm24k-v1/', import.meta.url);

export function clipURL(text: string): URL {
  const name = createHash('sha256').update(text).digest('hex');
  return new URL(name + '.pcm', bankDirectory);
}

export async function readSerenaClip(text: string): Promise<SpeechChunk[] | undefined> {
  const audio = await readFile(clipURL(text)).catch(() => undefined);
  if (!audio?.length || audio.length % 2 || audio.length > 48000 * 10) return;
  const chunks: SpeechChunk[] = [];
  for (let offset = 0; offset < audio.length; offset += 4800) {
    chunks.push({ pcm: audio.subarray(offset, offset + 4800).toString('base64'), sampleRate: 24000, segmentId: 0, text });
  }
  return chunks;
}
