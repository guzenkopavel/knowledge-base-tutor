import test from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate as tick } from 'node:timers/promises'
import type { CourseControl, CourseOutput } from '@voice/voice-protocol/course-v2'
import { LiveOutput } from '../src/course-live.ts'
import { TurnGate } from '../src/turn.ts'

type Context = ConstructorParameters<typeof LiveOutput>[2]
type Played = Extract<CourseControl, { type: 'course.v2.played' }>
type Audio = Extract<CourseOutput, { type: 'course.v2.audio' }>
type Result = 'ok' | 'reject' | 'stale' | 'revoke'
type Event = { kind: string; seq: number }

function deferred<T = void>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => { resolve = done })
  return { promise, resolve }
}

const grant = {
  status: 'accepted', contentRev: 'revision', text: 'Test.',
  externalTts: { allowed: true, version: 1, purpose: 'feedback' },
}

function fixture(options: {
  holdAt?: number
  bytes?: number
  denyPlayback?: boolean
  onAudio?: (event: Audio, output: LiveOutput, authorize: () => Promise<void>, n: number) => void
} = {}) {
  const held = deferred<Result>(), entered = deferred(), first = deferred(), finalAudio = deferred()
  const processed: Event[] = [], sent: string[] = [], finishes: boolean[] = []
  let last = 0, speaks = 0, audio = 0, duplicates = 0
  let heldSignal: AbortSignal | undefined
  let authorize!: () => Promise<void>
  let output: LiveOutput
  const cloud: NonNullable<Context['cloud']> = async (phrase) => {
    authorize = phrase.authorize
    // The provider checks permission before dispatching any audio.
    await authorize()
    await phrase.onAudio({
      pcm: Buffer.alloc(options.bytes ?? 12000).toString('base64'),
      sampleRate: 24000, segmentId: 0, text: '',
    })
  }
  const post: Context['post'] = async (event, signal) => {
    if (event.type === 'course.v2.speak') {
      if (++speaks === options.holdAt) {
        heldSignal = signal
        entered.resolve()
        const result = await new Promise<Result>((resolve, reject) => {
          if (signal.aborted) return reject(signal.reason)
          const abort = () => reject(signal.reason)
          signal.addEventListener('abort', abort, { once: true })
          void held.promise.then((value) => {
            signal.removeEventListener('abort', abort)
            resolve(value)
          })
        })
        if (result === 'reject') throw Error('Transport')
        if (result === 'revoke') throw Error('Revoked')
        if (result === 'stale') return { status: 'stale' }
      }
      processed.push({ kind: 'speak', seq: event.seq })
      if (event.seq <= last) {
        duplicates++
        return { status: 'duplicate' }
      }
      last = event.seq
      return grant
    }
    if (event.type === 'course.v2.playback') {
      if (options.denyPlayback) {
        processed.push({ kind: 'playback-denied', seq: event.seq })
        return { status: 'stale' }
      }
      processed.push({ kind: 'playback', seq: event.seq })
      last = Math.max(last, event.seq)
      return { status: 'accepted' }
    }
    if (event.type === 'course.v2.interrupted') processed.push({ kind: 'interrupted', seq: event.seq })
    return { status: 'accepted' }
  }
  output = new LiveOutput({
    type: 'course.v2.speak', requestId: 'request', deliveryId: 'delivery',
    contentRev: 'revision', voice: 'auto',
  }, new TurnGate(), {
    callId: 'call', scopeRev: 'scope', generation: 1, cloud, post,
    synthesize: async () => Buffer.alloc(2),
    send: (event) => {
      sent.push(event.type)
      if (event.type === 'course.v2.audio') {
        first.resolve()
        if (event.spanEnd > event.spanStart) finalAudio.resolve()
        options.onAudio?.(event, output, authorize, ++audio)
      }
    },
    finish: (cancelled) => { finishes.push(cancelled) },
    echo: () => {},
  })
  return {
    output, held, entered, first, finalAudio, processed, sent, finishes,
    get heldSignal() { return heldSignal },
    get duplicates() { return duplicates },
  }
}

function played(output: LiveOutput, segment: number, playedSamples: number) {
  const event: Played = {
    type: 'course.v2.played', requestId: 'request', playbackId: output.playbackId,
    segment, playedSamples,
  }
  output.played(event)
}

const kinds = (events: Event[]) => events
  .filter((e) => e.kind === 'playback' || e.kind === 'interrupted')
  .map((e) => e.kind)

test('prior speak settles before cursor, with fresh cloud and packet checks', { timeout: 5000 }, async () => {
  const f = fixture({ holdAt: 4 }), running = f.output.run()
  await f.first.promise
  await f.entered.promise
  played(f.output, 0, 1200)
  await tick()
  assert.deepEqual(kinds(f.processed), [])
  f.held.resolve('ok')
  await running
  await tick()
  assert.equal(f.duplicates, 0)
  assert.ok(f.sent.includes('course.v2.audioEnd'))
  assert.ok(f.processed.filter((e) => e.kind === 'speak').length >= 5)
  const i = f.processed.findIndex((e) => e.kind === 'playback')
  assert.ok(i > 0 && f.processed[i - 1].kind === 'speak')
  f.output.stop()
  await tick()
})

test('cancel preserves accepted partial before interrupted and rejects late cursor', { timeout: 5000 }, async () => {
  const f = fixture({ holdAt: 4 }), running = f.output.run()
  await f.first.promise
  await f.entered.promise
  played(f.output, 0, 1200)
  f.output.stop()
  assert.equal(f.heldSignal?.aborted, true)
  played(f.output, 0, 2400)
  await running
  await tick()
  assert.deepEqual(kinds(f.processed), ['playback', 'interrupted'])
  const tail = f.processed.filter((e) => e.kind === 'playback' || e.kind === 'interrupted')
  assert.ok(tail[0].seq < tail[1].seq)
  assert.equal(f.sent.filter((e) => e === 'course.v2.audio').length, 1)
  assert.ok(!f.sent.includes('course.v2.audioEnd'))
  assert.deepEqual(f.finishes, [true])
})

for (const failure of ['reject', 'stale', 'revoke'] as const) {
  test('failed speak ' + failure + ' releases barrier without granting audio', { timeout: 5000 }, async () => {
    const f = fixture({ holdAt: 4 }), running = f.output.run()
    await f.first.promise
    await f.entered.promise
    played(f.output, 0, 1200)
    f.held.resolve(failure)
    await running
    await tick()
    assert.deepEqual(kinds(f.processed), ['playback', 'interrupted'])
    assert.equal(f.sent.filter((e) => e === 'course.v2.audio').length, 1)
    assert.ok(!f.sent.includes('course.v2.audioEnd'))
    assert.deepEqual(f.finishes, [true])
  })
}

test('natural completion aborts earlier check and flushes final cursors', { timeout: 5000 }, async () => {
  let extra: Promise<void> | undefined
  const f = fixture({
    holdAt: 5, bytes: 4802,
    onAudio: (event, _output, authorize) => {
      if (event.spanEnd > event.spanStart) {
        extra = authorize()
        void extra.catch(() => {})
      }
    },
  })
  const running = f.output.run()
  await f.finalAudio.promise
  await f.entered.promise
  played(f.output, 0, 2400)
  played(f.output, 1, 1)
  assert.equal(f.heldSignal?.aborted, true)
  await running
  await tick()
  assert.deepEqual(kinds(f.processed), ['playback', 'playback'])
  assert.deepEqual(f.finishes, [false])
  assert.ok(extra)
})

test('future speak cannot block an earlier cursor', { timeout: 5000 }, async () => {
  const f = fixture({
    holdAt: 4, bytes: 9600,
    onAudio: (_event, output, authorize, n) => {
      if (n === 1) {
        played(output, 0, 1200)
        void authorize().catch(() => {})
      }
    },
  })
  const running = f.output.run()
  await f.entered.promise
  await tick()
  assert.ok(f.processed.some((e) => e.kind === 'playback'))
  f.held.resolve('ok')
  await running
  f.output.stop()
  await tick()
})

test('server denial of cursor remains a denial', { timeout: 5000 }, async () => {
  const f = fixture({ holdAt: 4, denyPlayback: true }), running = f.output.run()
  await f.first.promise
  await f.entered.promise
  played(f.output, 0, 1200)
  f.held.resolve('stale')
  await running
  await tick()
  assert.ok(f.processed.some((e) => e.kind === 'playback-denied'))
  assert.ok(!f.processed.some((e) => e.kind === 'playback'))
  assert.ok(f.processed.some((e) => e.kind === 'interrupted'))
  assert.ok(!f.sent.includes('course.v2.audioEnd'))
})

for (const externalTts of [undefined, { version: 1, allowed: false, purpose: "card" },
  { version: 2, allowed: true, purpose: "card" },
  { version: 1, allowed: true, purpose: "mastery" }]) {
  test("cloud requires a current, recognized explicit grant " + JSON.stringify(externalTts), async () => {
    let dispatched = 0
    const sent: string[] = []
    const output = new LiveOutput({
      type: "course.v2.speak", requestId: "request", deliveryId: "delivery",
      contentRev: "revision", voice: "auto",
    }, new TurnGate(), {
      callId: "call", scopeRev: "scope", generation: 1,
      post: async (_event, _signal, external) => {
        assert.equal(external, true)
        return { ...grant, externalTts }
      },
      cloud: async () => { dispatched++ },
      synthesize: async () => Buffer.alloc(2),
      send: (event) => sent.push(event.type),
      finish: () => {},
      echo: () => {},
    })
    await output.run()
    assert.equal(dispatched, 0)
    assert.ok(sent.includes("course.v2.error") || sent.includes("course.v2.interrupted"))
    assert.ok(!sent.includes("course.v2.audio"))
  })
}

test("cloud stops when permission is revoked before provider dispatch", async () => {
  let checks = 0, dispatches = 0
  const sent: string[] = []
  const output = new LiveOutput({
    type: "course.v2.speak", requestId: "request", deliveryId: "delivery",
    contentRev: "revision", voice: "auto",
  }, new TurnGate(), {
    callId: "call", scopeRev: "scope", generation: 1,
    post: async () => ++checks === 1 ? grant : {
      ...grant, externalTts: { version: 1, allowed: false, purpose: "feedback" },
    },
    cloud: async ({ authorize }) => { await authorize(); dispatches++ },
    synthesize: async () => Buffer.alloc(2),
    send: (event) => sent.push(event.type),
    finish: () => {},
    echo: () => {},
  })
  await output.run()
  assert.equal(dispatches, 0)
  assert.ok(sent.includes("course.v2.error"))
  assert.ok(!sent.includes("course.v2.audio"))
})
