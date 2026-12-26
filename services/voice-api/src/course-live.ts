import { setTimeout as delay } from 'node:timers/promises'
import * as v2 from '@voice/voice-protocol/course-v2'
import { z } from 'zod'
import type { LiveIngress } from './course-channel.ts'
import { PlaybackWindow } from './playback-window.ts'
import { courseLocal } from './providers/course-local.ts'

type Speak = Extract<v2.CourseControl, { type: 'course.v2.speak' }>
type Cursor = Extract<v2.CourseControl, { type: 'course.v2.played' }>
type Part = { start: number; end: number; samples: number; last: boolean }
const speech = v2.speech.extend({
  parts: z
    .array(
      z.object({
        text: z.string().min(1),
        lang: z.enum(['en', 'ru']),
        start: z.number().int(),
        end: z.number().int(),
      }),
    )
    .optional(),
})
type Context = {
  callId: string
  scopeRev: string
  generation: number
  post: LiveIngress
  send: (e: v2.CourseOutput) => void
  finish: (cancelled: boolean) => void
  echo: (text: string) => void
  duplex?: boolean
  synthesize: typeof courseLocal
}

// Read common quantities explicitly while keeping cursor offsets on the
// original public text. This transformation is used only for synthesis.
export function speechReading(text: string, voice: 'auto' | 'ru' | 'en') {
  const ru = voice === 'ru' || (voice === 'auto' && /\p{Script=Cyrillic}/u.test(text))
  const units: [RegExp, string][] = ru ? [
    [/(?<![\p{L}\p{N}/])м\/с(?:²|\^2)(?![\p{L}\p{N}/^])/gu, 'метров в секунду в квадрате'],
    [/(?<![\p{L}\p{N}/])км\/ч(?![\p{L}\p{N}/^])/gu, 'километров в час'],
    [/(?<![\p{L}\p{N}/])м\/с(?![\p{L}\p{N}/^])/gu, 'метров в секунду'],
  ] : [
    [/(?<![\p{L}\p{N}/])m\/s(?:²|\^2)(?![\p{L}\p{N}/^])/gu, 'meters per second squared'],
    [/(?<![\p{L}\p{N}/])km\/h(?![\p{L}\p{N}/^])/gu, 'kilometers per hour'],
    [/(?<![\p{L}\p{N}/])m\/s(?![\p{L}\p{N}/^])/gu, 'meters per second'],
  ]
  // Markdown formatting is not spoken. Keep operators inside ordinary text
  // intact and leave the original offsets untouched.
  let result = text
    .replace(/\*\*([^*\n]+)\*\*/gu, '$1')
    .replace(/__([^_\n]+)__/gu, '$1')
    .replace(/`([^`\n]+)`/gu, '$1')
    .replace(/^\s{0,3}#{1,6}\s+/gmu, '')
  for (const [pattern, value] of units) result = result.replace(pattern, value)
  return result.replace(/(?<![\p{L}\p{N}])(\d+)[.,](\d+)(?![\p{L}\p{N}])/gu,
    (_, whole: string, fraction: string) => whole + (ru ? ' запятая ' : ' point ') + [...fraction].join(' '))
}

// Preserve all punctuation and spaces in the delivery span. In a mixed answer
// only a change of script starts a new voice, including inside one sentence.
export function spokenPhrases(text: string, voice: 'auto' | 'ru' | 'en' = 'auto') {
  const chunks: { text: string; voice: 'auto' | 'ru' | 'en'; end: number }[] = []
  let end = 0
  for (const { segment } of new Intl.Segmenter('en', { granularity: 'sentence' }).segment(text)) {
    let lang: 'ru' | 'en' | undefined
    let current = ''
    const mixed = /\p{Script=Latin}/u.test(segment) && /\p{Script=Cyrillic}/u.test(segment)
    for (const point of segment) {
      const script = /\p{Script=Latin}/u.test(point)
        ? 'en'
        : /\p{Script=Cyrillic}/u.test(point)
          ? 'ru'
          : undefined
      if (script && lang && script !== lang) {
        chunks.push({ text: current, voice: lang, end })
        current = ''
      }
      lang = script ?? lang
      current += point
      end++
    }
    if (current) chunks.push({ text: current, voice: mixed && lang ? lang : voice, end })
  }
  // Intl also returns whitespace-only segments after paragraph breaks.
  // Synthesis of such segments produces no PCM. Attach them to a neighboring
  // spoken segment, preserving all original code-point offsets.
  const spoken: typeof chunks = []
  let leading = ''
  for (const chunk of chunks) {
    if (!/[\p{L}\p{N}]/u.test(chunk.text)) {
      if (spoken.length) {
        spoken[spoken.length - 1].text += chunk.text
        spoken[spoken.length - 1].end = chunk.end
      } else {
        leading += chunk.text
      }
    } else {
      spoken.push({ ...chunk, text: leading + chunk.text })
      leading = ''
    }
  }
  return spoken
}

export function stage(name: string, start: number) {
  if (process.env.COURSE_VOICE_TIMINGS === '1')
    console.info('course stage', name, Math.round(performance.now() - start), 'ms')
}

// One instance per request. Only cursor writes share a queue. A slow receipt
// never grants delivery or delays VAD, local cancellation or input admission.
export class LiveOutput {
  readonly playbackId = crypto.randomUUID()
  private controller = new AbortController()
  private seq = 0
  private parts: Part[] = []
  private cursor = 0
  private offset = 0
  private total = 0
  private writes = Promise.resolve()
  private pending = 0
  private failed = false
  private ending = false
  private at = 0
  private to = 0
  private remaining = 0
  private last = false
  private window = new PlaybackWindow(
    this.controller.signal,
    (chunk) => {
      const samples = Buffer.byteLength(chunk.pcm, 'base64') / 2
      this.remaining -= samples
      const end = this.remaining ? this.at : this.to
      const segment =
        this.parts.push({ start: this.at, end, samples, last: !this.remaining && this.last }) - 1
      this.ctx.send({
        type: 'course.v2.audio',
        ...this.address,
        deliveryId: this.request.deliveryId,
        segment,
        pcm: chunk.pcm,
        sampleRate: 24000,
        spanStart: this.at,
        spanEnd: end,
      })
    },
    () => this.stop(),
  )

  constructor(
    readonly request: Speak,
    private ctx: Context,
  ) {}
  private get address() {
    return { playbackId: this.playbackId, requestId: this.request.requestId }
  }
  private event(type: string, extra: Record<string, unknown> = {}) {
    const { callId, scopeRev, generation } = this.ctx
    const { deliveryId, contentRev } = this.request
    return v2.courseEvent.parse({
      type: 'course.v2.' + type,
      ...this.address,
      callId,
      scopeRev,
      generation,
      deliveryId,
      contentRev,
      seq: ++this.seq,
      ...extra,
    })
  }
  stop() {
    if (this.controller.signal.aborted) return
    this.controller.abort()
    this.window.close()
    this.ctx.send({ type: 'course.v2.interrupted', ...this.address })
    this.ctx.finish(true)
    const event = this.event('interrupted')
    void this.writes.then(() => this.ctx.post(event, AbortSignal.timeout(3000))).catch(() => {})
  }
  played(c: Cursor) {
    if (
      this.controller.signal.aborted ||
      c.requestId !== this.request.requestId ||
      c.playbackId !== this.playbackId ||
      c.segment !== this.cursor ||
      c.playedSamples <= this.offset
    )
      return
    const part = this.parts[this.cursor]
    if (!part || c.playedSamples > part.samples) return
    const done = c.playedSamples === part.samples
    this.total += c.playedSamples - this.offset
    this.offset = done ? 0 : c.playedSamples
    if (done) this.cursor++
    this.window.progress(this.total / 24)
    const complete = part.last && done
    const event = this.event('playback', {
      segment: c.segment,
      playedSamples: c.playedSamples,
      totalSamples: part.samples,
      sampleRate: 24000,
      spanStart: part.start,
      spanEnd: done ? part.end : part.start,
      complete,
    })
    if (++this.pending > 80) return this.stop()
    this.writes = this.writes
      .then(async () => {
        if (this.failed) return
        const reply = v2.decision.parse(await this.ctx.post(event, AbortSignal.timeout(5000)))
        if (reply.status !== 'accepted' && reply.status !== 'duplicate') throw Error('Stale cursor')
      })
      .catch(() => {
        this.failed = true
        if (this.ending) {
          // The local player finished, but the server did not confirm the
          // cursor. Never report a successful completion on that evidence.
          this.ctx.send({ type: 'course.v2.error', requestId: this.request.requestId, code: 'unavailable' })
          this.ctx.finish(true)
        } else {
          this.stop()
        }
      })
      .finally(() => {
        this.pending--
      })
    if (complete) {
      this.ending = true
      this.window.close()
      this.controller.abort()
      void this.writes.then(() => {
        if (!this.failed) this.ctx.finish(false)
      })
    }
  }
  async run() {
    const signal = this.controller.signal
    const started = performance.now()
    this.ctx.send({ type: 'course.v2.speaking', ...this.address })
    const authorize = async () => {
      signal.throwIfAborted()
      const reply = speech.parse(await this.ctx.post(this.event('speak'), signal))
      signal.throwIfAborted()
      if (reply.contentRev !== this.request.contentRev) throw Error('Stale')
      return reply
    }
    try {
      const msg = await authorize()
      const guard = async () => {
        const next = await authorize()
        if (next.text !== msg.text || next.protected !== msg.protected) throw Error('Revoked')
      }
      const phrases = msg.parts?.length
        ? msg.parts.map((p, i) => ({
            text: p.text,
            voice: p.lang,
            end: p.end + (i + 1 < msg.parts!.length ? 1 : 0),
          }))
        : spokenPhrases(msg.text, this.request.voice)
      if (!phrases.length) throw Error('Empty speech')
      if (
        msg.parts?.length &&
        (msg.parts.map((p) => p.text).join(' ') !== msg.text ||
          msg.parts.some((p) => [...msg.text].slice(p.start, p.end).join('') !== p.text))
      )
        throw Error('Invalid delivery parts')
      const prepare = async (i: number) => {
        signal.throwIfAborted()
        const t = performance.now()
        const pcm = await this.ctx.synthesize(speechReading(phrases[i].text, phrases[i].voice), phrases[i].voice, signal)
        stage('synthesis', t)
        signal.throwIfAborted()
        if (!pcm.length || pcm.length % 2) throw Error('Invalid PCM')
        return pcm
      }
      let next = prepare(0)
      for (let i = 0; i < phrases.length; i++) {
        const pcm = await next
        signal.throwIfAborted()
        // An open capture worklet requires 120 ms of sustained input plus
        // framing. Do not race a simultaneous learner with a hot synthesizer.
        // Wait before the first packet grant so no authorization is extended.
        if (i === 0 && this.ctx.duplex) {
          const remaining = 225 - (performance.now() - started)
          if (remaining > 0) await delay(remaining, undefined, { signal })
          signal.throwIfAborted()
        }
        this.ctx.echo(msg.text)
        this.remaining = pcm.length / 2
        this.to = phrases[i].end
        this.last = i + 1 === phrases.length
        if (!this.last) {
          next = prepare(i + 1)
          void next.catch(() => {})
        }
        await this.window.write(
          { pcm: pcm.toString('base64'), sampleRate: 24000, segmentId: i, text: '' },
          undefined,
          guard,
          100,
        )
        signal.throwIfAborted()
        this.at = this.to
      }
      this.window.finish()
      this.ctx.send({ type: 'course.v2.audioEnd', ...this.address })
    } catch {
      if (signal.aborted) return
      this.stop()
      this.ctx.send({ type: 'course.v2.error', requestId: this.request.requestId, code: 'tts' })
    }
  }
}
