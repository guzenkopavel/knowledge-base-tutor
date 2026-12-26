// Web Audio primitives shared by the personal and lesson players.
// The caller owns the cursor, the policy for pausing, and the amount of lead.
export type AudioBufferLike = {
  getChannelData(channel: number): Float32Array
}

export type AudioSourceLike = {
  buffer: AudioBufferLike | null
  onended: ((event: Event) => void) | null
  connect(node: unknown): void
  start(when?: number): void
  stop(): void
  disconnect?(): void
}

export type AudioContextLike = {
  sampleRate: number
  currentTime: number
  destination: unknown
  createBuffer(channels: number, length: number, sampleRate: number): AudioBufferLike
  createBufferSource(): AudioSourceLike
  close(): Promise<void> | void
}

export function base64ToInt16(base64: string): Int16Array {
  const binary = atob(base64)
  if (binary.length % 2) throw new RangeError('Incomplete PCM16 sample')
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index)
  const result = new Int16Array(Math.floor(bytes.length / 2))
  for (let index = 0; index < result.length; index += 1) {
    result[index] = (bytes[index * 2 + 1] << 8) | bytes[index * 2]
  }
  return result
}

export function createPcmBuffer(
  context: AudioContextLike,
  pcm: Int16Array,
  sampleRate: number,
): AudioBufferLike {
  const buffer = context.createBuffer(1, pcm.length, sampleRate)
  const channel = buffer.getChannelData(0)
  for (let index = 0; index < pcm.length; index += 1) channel[index] = pcm[index] / 32768
  return buffer
}

export function preparePcmSource<S extends AudioSourceLike>(
  context: Omit<AudioContextLike, 'createBufferSource'> & { createBufferSource(): S },
  destination: unknown,
  pcm: Int16Array,
  sampleRate: number,
  nextStartAt: number,
  leadSeconds: number,
  minimumLead = false,
) {
  const source = context.createBufferSource()
  source.buffer = createPcmBuffer(context, pcm, sampleRate)
  source.connect(destination)
  const now = context.currentTime
  const startAt = minimumLead
    ? Math.max(nextStartAt, now + leadSeconds)
    : nextStartAt > now
      ? nextStartAt
      : now + leadSeconds
  return { source, now, startAt, endAt: startAt + pcm.length / sampleRate }
}

const stopped = new WeakSet<AudioSourceLike>()
export function stopPcmSource(source: AudioSourceLike) {
  if (stopped.has(source)) return
  stopped.add(source)
  source.onended = null
  try {
    source.stop()
  } finally {
    source.disconnect?.()
  }
}
