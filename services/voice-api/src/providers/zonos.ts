import type { SpeechOptions } from './types.ts';
import { speechQueue } from './speech-queue.ts';

export const zonosOrigin = 'http://127.0.0.1:1919';

export async function zonosReady() {
  try {
    const response = await fetch(zonosOrigin + '/v2/health', {signal: AbortSignal.timeout(1500)});
    return response.ok && (await response.json()).status === 'ok';
  } catch { return false; }
}

export async function openSpeech(options: SpeechOptions, fetcher: typeof fetch = fetch) {
  return speechQueue(options, async (text, segmentId, signal, onAudio) => {
    const response = await fetcher(options.url, {
      method: 'POST', signal, headers: {'Content-Type':'application/json'},
      body: JSON.stringify({text, language:'ru', stream:true, format:'pcm', speaker_mode:'embedding',
        speaker_embedding_id: options.voice}),
    });
    if (!response.ok || !response.body || response.headers.get('x-audio-format') !== 'float32' ||
        response.headers.get('x-audio-channels') !== '1' || response.headers.get('x-audio-sample-rate') !== '44100') {
      await response.body?.cancel();
      throw new Error(`Zonos: неожиданный ответ синтезатора (HTTP ${response.status})`);
    }
    const reader = response.body.getReader();
    let tail = Buffer.alloc(0);
    let received = false;
    try {
      while (true) {
        const {done, value} = await reader.read();
        signal.throwIfAborted();
        if (done) break;
        const data = Buffer.concat([tail, value]);
        const samples = Math.floor(data.length / 4);
        tail = Buffer.from(data.subarray(samples * 4));
        if (!samples) continue;
        const pcm = Buffer.alloc(samples * 2);
        for (let i = 0; i < samples; i++) {
          const sample = Math.round(data.readFloatLE(i * 4) * 32768);
          pcm.writeInt16LE(Math.max(-32768, Math.min(32767, sample)), i * 2);
        }
        await onAudio({pcm:pcm.toString('base64'), sampleRate:44100, segmentId, text});
        received = true;
      }
    } finally { await reader.cancel().catch(() => {}); reader.releaseLock(); }
    if (!received || tail.length) throw new Error('Zonos: неполный аудиопоток');
    options.onSegmentEnd(segmentId, text);
  });
}
