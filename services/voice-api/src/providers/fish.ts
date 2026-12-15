import type { SpeechOptions } from './types.ts';
import { speechQueue } from './speech-queue.ts';
import { plainSpeechText } from '../voice-capabilities.ts';

export async function openSpeech(options: SpeechOptions, fetcher: typeof fetch = fetch) {
  return speechQueue(options, async (text, segmentId, signal, onAudio) => {
    signal.throwIfAborted();
    const response = await fetcher(options.url, {
      method: 'POST',
      signal,
      headers: {
        Authorization: `Bearer ${options.key}`,
        'Content-Type': 'application/json',
        model: options.model,
      },
      body: JSON.stringify({
        text:plainSpeechText('fish',text),
        reference_id: options.voice,
        format: 'pcm',
        sample_rate: 24000,
        latency: 'balanced',
        normalize: false,
        prosody: { speed: 1, volume: 0, normalize_loudness: true },
      }),
    });
    if (signal.aborted) {
      await response.body?.cancel();
      signal.throwIfAborted();
    }
    if (!response.ok) {
      await response.body?.cancel();
      throw new Error(`Fish Audio: HTTP ${response.status}. Проверьте ключ, API-баланс и доступ к модели и голосу.`);
    }
    const format = response.headers.get('content-type') ?? '';
    const rate = format.match(/;\s*rate\s*=\s*"?(\d+)/i)?.[1];
    const channels = format.match(/;\s*channels\s*=\s*"?(\d+)/i)?.[1];
    if (!format.startsWith('audio/pcm') || !response.body ||
        (rate && Number(rate) !== 24000) || (channels && Number(channels) !== 1)) {
      await response.body?.cancel();
      throw new Error('Fish Audio: ожидается моно PCM16 с частотой 24000 Гц.');
    }

    const reader = response.body.getReader();
    let tail = Buffer.alloc(0);
    let bytes = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        signal.throwIfAborted();
        if (done) break;
        const chunk = Buffer.concat([tail, value]);
        const length = chunk.length - chunk.length % 2;
        tail = Buffer.from(chunk.subarray(length));
        if (length) {
          bytes += length;
          await onAudio({ pcm: chunk.subarray(0, length).toString('base64'), sampleRate: 24000, segmentId, text });
        }
      }
      signal.throwIfAborted();
      if (!bytes || tail.length) throw new Error('Fish Audio: пустой или неполный PCM-поток.');
      options.onSegmentEnd(segmentId, text);
    } finally {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  });
}
