import { currentVoiceTrace, voiceMark } from './course-timing.ts'
import { setTimeout as delay } from 'node:timers/promises'
import * as v2 from '@voice/voice-protocol/course-v2'
import { z } from 'zod'
import type { LiveIngress } from './course-channel.ts'
import type { TurnGate, Turn } from './turn.ts'
import { PlaybackWindow } from './playback-window.ts'
import type { CourseStream } from './providers/course-speech.ts'
import { CoursePcm } from './providers/course-pcm.ts'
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
  cloud?: CourseStream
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
  private readonly turn: Turn
  private mark?: ReturnType<typeof currentVoiceTrace>
  private seq = 0
  private parts: Part[] = []
  private cursor = 0
  private offset = 0
  private total = 0
  // Cursor writes wait for previously issued speak requests to settle.
  private speaking = Promise.resolve()
  private writes = Promise.resolve()
  private pending = 0
  private failed = false
  private ending = false
  private at = 0
  private to = 0
  private remaining = 0
  private phraseEnd = true
  private last = false
  private readonly window: PlaybackWindow
  private createWindow() {
    return new PlaybackWindow(
      this.turn.signal,
      (chunk) => {
        const samples = Buffer.byteLength(chunk.pcm, 'base64') / 2
        this.remaining -= samples
        const end = this.remaining || !this.phraseEnd ? this.at : this.to
        const segment =
          this.parts.push({
            start: this.at,
            end,
            samples,
            last: !this.remaining && this.phraseEnd && this.last,
          }) - 1
        if (!segment) voiceMark('first_send', undefined, samples)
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
  }

  constructor(
    readonly request: Speak,
    private gate: TurnGate,
    private ctx: Context,
  ) {
    this.turn = gate.begin()
    this.window = this.createWindow()
  }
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
  stop(error = false) {
    if (!this.gate.cancel(this.turn.id)) return
    // A WebSocket stop may arrive outside the output's async context.
    this.mark?.('cancel')
    this.window.close()
    this.ctx.send(
      error
        ? { type: 'course.v2.error', requestId: this.request.requestId, code: 'tts' }
        : { type: 'course.v2.interrupted', ...this.address },
    )
    this.ctx.finish(true)
    const event = this.event('interrupted')
    void this.writes.then(() => this.ctx.post(event, AbortSignal.timeout(3000))).catch(() => {})
  }
  played(c: Cursor) {
    if (
      this.turn.signal.aborted ||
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
    // Snapshot before enqueueing: a later speak must not block this cursor.
    const priorSpeak = this.speaking
    if (++this.pending > 80) return this.stop()
    this.writes = this.writes
      .then(async () => {
        await priorSpeak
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
      this.gate.cancel(this.turn.id)
      void this.writes.then(() => {
        if (!this.failed) this.ctx.finish(false)
      })
    }
  }
  async run() {
    this.mark = currentVoiceTrace()
    const signal = this.turn.signal
    const started = performance.now()
    this.ctx.send({ type: 'course.v2.speaking', ...this.address })
    const cloud = this.ctx.cloud
    const authorize = async () => {
      signal.throwIfAborted()
      const checking = performance.now()
      const request = this.ctx.post(this.event('speak'), signal, Boolean(cloud))
      // Rejection also releases the ordering barrier. The authorization
      // itself still awaits request and fails closed on any error.
      this.speaking = request.then(() => {}, () => {})
      const raw = await request
      voiceMark('permission', checking)
      const result = speech.safeParse(raw)
      if (!result.success) {
        this.stop()
        throw Error('Revoked')
      }
      const reply = result.data
      if (cloud && !reply.externalTts?.allowed) throw Error('External synthesis denied')
      signal.throwIfAborted()
      if (reply.contentRev !== this.request.contentRev) throw Error('Stale')
      return reply
    }
    try {
      const msg = await authorize()
      const verify = async () => {
        const next = await authorize()
        if (
          next.text !== msg.text ||
          next.protected !== msg.protected ||
          next.externalTts?.purpose !== msg.externalTts?.purpose ||
          JSON.stringify(next.parts) !== JSON.stringify(msg.parts)
        )
          throw Error('Revoked')
      }
      // Serialize rechecks, never share a positive result across actions.
      let checking = Promise.resolve()
      const guard = () => (checking = checking.then(verify))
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
          msg.parts.some(
            (p, i) =>
              p.start !== (i ? msg.parts![i - 1].end + 1 : 0) ||
              p.end !== p.start + [...p.text].length ||
              [...msg.text].slice(p.start, p.end).join('') !== p.text,
          ))
      )
        throw Error('Invalid delivery parts')
      if (cloud) {
        const spoken: typeof phrases = []
        for (const p of phrases) {
          if (p.text.trim()) spoken.push(p)
          else if (spoken.length) spoken[spoken.length - 1].end = p.end
        }
        if (!spoken.length) throw Error('Empty phrase')
        for (let i = 0; i < spoken.length; i++) {
          const phrase = spoken[i]
          this.last = i === spoken.length - 1
          this.to = phrase.end
          const sink = new CoursePcm(async (pcm, final) => {
            signal.throwIfAborted()
            if (!this.parts.length && this.ctx.duplex) {
              const wait = 225 - (performance.now() - started)
              if (wait > 0) await delay(wait, undefined, { signal })
            }
            this.remaining = pcm.length / 2
            this.phraseEnd = final
            await this.window.write(
              { pcm: pcm.toString('base64'), sampleRate: 24000, segmentId: i, text: '' },
              () => {
                this.ctx.echo(msg.text)
                return true
              },
              guard,
              100,
            )
          })
          const language =
            phrase.voice === 'auto' ? (/\p{Script=Cyrillic}/u.test(phrase.text) ? 'ru' : 'en') : phrase.voice
          let timer: ReturnType<typeof setTimeout> | undefined
          let closed = false
          const watch = () => {
            if (closed || signal.aborted) return
            clearTimeout(timer)
            timer = setTimeout(() => {
              void guard().then(watch, () => this.stop())
            }, 500)
          }
          const clear = () => clearTimeout(timer)
          signal.addEventListener('abort', clear, { once: true })
          watch()
          try {
            await cloud({
              text: phrase.text,
              language,
              signal,
              authorize: guard,
              onAudio: async (chunk) => {
                signal.throwIfAborted()
                if (chunk.pcm.length > 1400000) throw Error('Oversized audio')
                clear()
                await sink.write(Buffer.from(chunk.pcm, 'base64'), chunk.sampleRate)
                clear()
                watch()
              },
            })
          } finally {
            closed = true
            clear()
            signal.removeEventListener('abort', clear)
          }
          signal.throwIfAborted()
          await sink.finish()
          this.at = this.to
          if (!this.last && msg.externalTts?.purpose === 'personal') {
            while (this.cursor < this.parts.length) await delay(10, undefined, { signal })
            await this.writes
            signal.throwIfAborted()
          }
        }
      } else {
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
      }
      signal.throwIfAborted()
      voiceMark('audio_end', started)
      this.window.finish()
      this.ctx.send({ type: 'course.v2.audioEnd', ...this.address })
    } catch {
      if (signal.aborted) return
      this.stop(true)
    }
  }
}
