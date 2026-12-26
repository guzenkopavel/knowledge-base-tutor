import { createHmac } from 'node:crypto'
import type { Page } from 'playwright'

export function latencyEndpoint() {
  const arm = process.env.LATENCY_ARM
  if (!arm) return undefined
  if (!['A', 'B', 'C', 'D'].includes(arm) || process.env.COURSES_TTS_ISOLATED !== '1' ||
      process.env.COURSES_MV_TEST !== '1') throw Error('Invalid latency arm')
  const prefix = arm === 'A' ? '197' : '199'
  const origin = 'http://127.0.0.1:' + prefix + '50'
  const db = new URL(process.env.COURSES_DSN || '')
  if (process.env.COURSES_ORIGIN !== origin || db.protocol !== 'postgresql:' ||
      db.hostname !== '127.0.0.1' || db.port !== prefix + '49' ||
      db.pathname !== '/companion_courses' || !db.username || db.hash || db.search ||
      process.env.LIVE_VERSION !== (arm === 'A' ? 'base' : 'candidate')) throw Error('Invalid latency endpoint')
  return { arm, origin, voice: 'ws://127.0.0.1:' + prefix + '62/course.v2' }
}

// Browser network events observe existing requests. No routing or fetch interception.
// Only keyed aliases leave the runner, never the original identifiers.
export function latencyTrace(page: Page) {
  if (!process.env.LATENCY_ARM) return Object.assign(() => undefined, { voice: (_raw: string | Buffer, _direction: 'in' | 'out') => {} })
  const salt = process.env.COURSE_PILOT_TRACE_SALT
  if (!salt || salt.length < 32) throw Error('Missing trace salt')
  const alias = (id: unknown) => typeof id === 'string' && id.length
    ? createHmac('sha256', salt).update(id, 'utf8').digest('hex').slice(0, 32) : undefined
  const messages: string[] = [], calls: string[] = [], requests: { turn?: string; delivery?: string }[] = []
  page.on('request', request => {
    if (request.method() !== 'POST' || !new URL(request.url()).pathname.endsWith('/messages')) return
    const id = alias(request.headers()['idempotency-key'])
    if (id) messages.push(id)
  })
  const voice = (raw: string | Buffer, direction: 'in' | 'out') => {
    try {
      const e = JSON.parse(raw.toString())
      if (direction === 'in' && e.type === 'course.v2.ready') {
        const id = alias(e.callId)
        if (id) calls.push(id)
      }
      if (direction === 'out' && e.type === 'course.v2.speak')
        requests.push({ turn: alias(e.requestId), delivery: alias(e.deliveryId) })
    } catch { /* The transport owns protocol validation. */ }
  }
  const result = () => ({
    message: messages.at(-1), call: calls.at(-1), ...requests.at(-1),
  })
  return Object.assign(result, { voice })
}
