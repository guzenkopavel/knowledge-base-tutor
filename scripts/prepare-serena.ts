// Run explicitly for new editorial lines. This command bills the configured OpenRouter account.
import { mkdir, writeFile, rename, rm } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { editorialOpenings } from '../services/voice-api/src/providers/convfill.ts';
import { phraseVariants } from '../services/voice-api/src/waiting-phrases.ts';
import { bankDirectory, clipURL, readSerenaClip } from '../services/voice-api/src/serena-bank.ts';
import { openSpeech } from '../services/voice-api/src/providers/openrouter.ts';

const key = process.env.OPENROUTER_API_KEY;
if (!key) throw new Error('OPENROUTER_API_KEY required');
await mkdir(bankDirectory, {recursive: true});
for (const text of new Set([...Object.values(phraseVariants).flat(), ...Object.values(editorialOpenings)])) {
  if (await readSerenaClip(text)) continue;
  const chunks: Buffer[] = [];
  const speech = await openSpeech({
    key, model: 'qwen/qwen3-tts-1.7b', voice: 'serena', url: 'https://openrouter.ai/api/v1/audio/speech',
    signal: AbortSignal.timeout(30000), onAudio: chunk => chunks.push(Buffer.from(chunk.pcm, 'base64')), onSegmentEnd: () => {},
  });
  speech.append(text);
  await speech.finish();
  const pcm = Buffer.concat(chunks);
  if (pcm.length > 480000 || !pcm.some(byte => byte !== 0)) throw new Error('Unusable editorial clip');
  const target = clipURL(text);
  const temp = new URL('.' + randomUUID() + '.tmp', bankDirectory);
  try {
    await writeFile(temp, pcm);
    await rename(temp, target);
  } finally {
    await rm(temp, {force: true});
  }
  console.log(text, Math.round(pcm.length / 48), 'ms');
}
