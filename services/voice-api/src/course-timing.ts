import { AsyncLocalStorage } from 'node:async_hooks'
import { createHmac, randomBytes } from 'node:crypto'

// A random per-process salt is used unless the isolated pilot supplies a shared secret.
// Raw protocol identifiers and customer data are never logged.
// Use the same ephemeral salt at the isolated collector only when joining pilot spans.
const salt = process.env.COURSE_VOICE_TIMINGS === '1'
  ? process.env.COURSE_PILOT_TRACE_SALT || randomBytes(32) : undefined
if (typeof salt === 'string' && Buffer.byteLength(salt) < 32)
  throw new Error('COURSE_PILOT_TRACE_SALT must contain at least 32 bytes')
const active = new AsyncLocalStorage<VoiceTrace>()

export function voiceTrace(call: string, request?: string) {
  if (!salt) return
  const alias = (id: string) => createHmac('sha256', salt).update(id).digest('hex').slice(0, 32)
  const ids = { call: alias(call), turn: request ? alias(request) : undefined }
  const origin = performance.now()
  return (stage: string, start?: number, samples?: number) => {
    const end = performance.now()
    console.info('voice_span', JSON.stringify({
      ...ids, stage, samples, offset: (start ?? end) - origin, duration: end - (start ?? end)
    }))
  }
}
type VoiceTrace = NonNullable<ReturnType<typeof voiceTrace>>
export function measureOutput<T>(call: string, request: string, action: () => T) {
  const trace = voiceTrace(call, request)
  return trace ? active.run(trace, action) : action()
}
export function currentVoiceTrace() { return active.getStore() }
export function voiceMark(stage: string, start?: number, samples?: number) {
  active.getStore()?.(stage, start, samples)
}
