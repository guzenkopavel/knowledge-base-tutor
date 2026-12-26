import { test } from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdtempSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { PilotCalls } from '../src/providers/course-pilot.ts'
import { courseSpeech, type Phrase } from '../src/providers/course-speech.ts'
import { PilotLedger } from '../src/providers/pilot-ledger.ts'
import { sharedTtsBudget, quotaGroup } from '../src/providers/tts-budget.ts'

const policy = { requests: 10, microUsd: 100, perRequest: 10, maxBytes: 2048, tariff: 'test' }
const settings = {
  profiles: { G: policy, X: policy, F: policy },
  openrouter: 'fixture',
  xai: 'fixture',
  fishVoice: 'catalog',
  googleRoute: 'google-vertex/global' as const,
}
const key = () => ({ run: 'run', slot: randomUUID(), ordinal: 0 })
const phrase = (): Phrase => ({
  text: ' Hello! ',
  language: 'en',
  signal: new AbortController().signal,
  authorize: async () => {},
  onAudio: async () => {},
})
const pcm = () => new Response(new Uint8Array(8), { headers: { 'content-type': 'audio/pcm;rate=24000' } })

test('single writer retains possible charges after restart, rejects duplicate and overdraw', () => {
  const dir = mkdtempSync(join(tmpdir(), 'pilot-'))
  try {
    const file = join(dir, 'cost.sqlite')
    let ledger = new PilotLedger(file, 10, 2)
    const first = key()
    ledger.reserve(first, 'G', policy, 5).dispatch()
    ledger.close()
    ledger = new PilotLedger(file, 10, 2)
    assert.throws(() => ledger.reserve(key(), 'X', policy, 5))
    ledger.reconcile(first, 0)
    assert.throws(() => ledger.reserve(first, 'G', policy, 5))
    ledger.reserve(key(), 'X', policy, 5).release()
    assert.equal(ledger.usage().spent, 0)
    ledger.close()
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
test('operator revision is local to a live call and requires an explicit rollback', () => {
  const active = new AbortController()
  let stops = 0
  const calls = new PilotCalls(() => async () => {})
  const read = calls.open('a', () => stops++, active.signal)
  const other = calls.open('b', () => assert.fail(), active.signal)
  const change = { callId: 'a', revision: 0, profile: 'G', slot: randomUUID() }
  calls.select(change)
  assert.ok(read())
  assert.equal(other(), undefined)
  assert.throws(() => calls.select(change))
  assert.throws(() => calls.select({ ...change, revision: 1, url: 'elsewhere' }))
  calls.select({ ...change, revision: 1, profile: 'L' })
  assert.equal(read(), undefined)
  assert.equal(stops, 2)
  active.abort()
  assert.throws(() => calls.select({ ...change, revision: 2 }))
})
test('factory emits exactly one permitted phrase per route with no memory or fallback', async () => {
  const db = new PilotLedger(':memory:', 30, 3)
  let count = 0
  const make = courseSpeech(settings, db, async (_, init) => {
    const body = JSON.parse(String(init!.body))
    assert.equal(init!.redirect, 'error')
    assert.equal(body.input ?? body.text, 'Hello!')
    assert.ok(!('memory' in body))
    if (body.provider) assert.equal(body.provider.allow_fallbacks, false)
    else assert.equal(body.speed, 1)
    count++
    return pcm()
  })
  for (const code of ['G', 'X', 'F'] as const) await make(code, 'call', key)(phrase())
  await assert.rejects(make('F', 'call', key)(phrase()))
  await assert.rejects(make('G', 'call', key)({ ...phrase(), text: '[laugh]' }))
  assert.equal(count, 3)
  db.close()
})
test('G and F share admission and reauthorize after waiting', async () => {
  const db = new PilotLedger(':memory:', 100, 10)
  const holder = await sharedTtsBudget.acquire({
    group: quotaGroup('https://openrouter.ai'),
    owner: 'other',
    kind: 'useful',
    signal: phrase().signal,
  })
  let attempts = 0,
    reads = 0
  const make = courseSpeech(settings, db, async () => {
    attempts++
    return pcm()
  })
  const tasks = (['G', 'F'] as const).map((code) =>
    assert.rejects(
      make(
        code,
        code,
        key,
      )({
        ...phrase(),
        authorize: async () => {
          reads++
          throw Error('revoked')
        },
      }),
      /revoked/,
    ),
  )
  await new Promise((resolve) => setTimeout(resolve, 20))
  assert.equal(reads, 0)
  holder.release()
  await Promise.all(tasks)
  assert.equal(reads, 2)
  assert.equal(attempts, 0)
  assert.equal(db.usage().spent, 0)
  db.close()
})
for (const status of [401, 402, 429])
  test('no retry after HTTP ' + status, async () => {
    const db = new PilotLedger(':memory:', 100, 10)
    let attempts = 0
    const stream = courseSpeech(settings, db, async () => {
      attempts++
      return new Response(null, { status })
    })('X', 'test', key)
    await assert.rejects(stream(phrase()))
    await assert.rejects(stream(phrase()))
    assert.equal(attempts, 1)
    assert.equal(db.usage().spent, 10)
    db.close()
  })

test('private socket admits only open calls, rejects replay, cleanup frees owner', async () => {
  const { startPilot } = await import('../src/providers/course-pilot.ts')
  const { writeFileSync, statSync } = await import('node:fs')
  const { createConnection } = await import('node:net')
  const dir = mkdtempSync(join(tmpdir(), 'tts-'))
  try {
    writeFileSync(
      join(dir, 'pilot.json'),
      JSON.stringify({
        run: randomUUID(),
        profiles: {},
        total: 1,
        requests: 1,
        googleRoute: 'google-ai-studio',
      }),
    )
    const pilot = await startPilot(dir)
    try {
      const path = join(dir, 'control.sock')
      assert.equal(statSync(path).mode & 0o777, 0o600)
      pilot.calls.open('a', () => {}, phrase().signal)
      const send = () =>
        new Promise<string>((resolve, reject) => {
          const connection = createConnection(path, () =>
            connection.write(
              JSON.stringify({ callId: 'a', profile: 'L', revision: 0, slot: randomUUID() }) + '\n',
            ),
          )
          connection.once('data', (b) => resolve(b.toString())).once('error', reject)
        })
      assert.equal(JSON.parse(await send()).revision, 1)
      assert.equal(JSON.parse(await send()).error, 'conflict')
    } finally {
      await pilot.close()
    }
    await (await startPilot(dir)).close()
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('an aborted post-dispatch stream retains its reserve and releases the shared slot', async () => {
  const db = new PilotLedger(':memory:', 100, 10)
  const controller = new AbortController()
  const stream = courseSpeech(settings, db, async (_url, init) => {
    return new Response(
      new ReadableStream({
        start(source) {
          source.enqueue(new Uint8Array(4801))
          init?.signal?.addEventListener('abort', () => source.error(Error('aborted')), { once: true })
        },
      }),
      { headers: { 'content-type': 'audio/pcm;rate=24000' } },
    )
  })('G', 'test', key)
  await assert.rejects(
    stream({ ...phrase(), signal: controller.signal, onAudio: async () => controller.abort() }),
  )
  assert.equal(db.usage().spent, 10)
  await courseSpeech(settings, db, async () => pcm())('F', 'other', key)(phrase())
  db.close()
})

test('truncated audio cannot authorize a final sample, no second dispatch', async () => {
  const db = new PilotLedger(':memory:', 100, 10)
  let attempts = 0
  const make = courseSpeech(settings, db, async () => {
    attempts++
    return new Response(new Uint8Array(4801), { headers: { 'content-type': 'audio/pcm;rate=44100' } })
  })
  await assert.rejects(make('F', 'test', key)(phrase()), /incomplete/)
  assert.equal(attempts, 1)
  db.close()
})

test('only an enabled Grok profile can opt into the local Keychain fallback', async () => {
  const { pilotXaiKey } = await import('../src/providers/course-pilot.ts')
  const noLookup = (): never => assert.fail('Unexpected Keychain read')
  assert.equal(pilotXaiKey(false, undefined, true, noLookup), undefined)
  assert.equal(pilotXaiKey(true, 'fixture', true, noLookup), 'fixture')
  assert.throws(() => pilotXaiKey(true, undefined, false, noLookup), /Missing pilot access/)
  assert.throws(() => pilotXaiKey(true, undefined, true, () => undefined), /Missing pilot access/)
  assert.throws(() => pilotXaiKey(true, undefined, true, () => 'two lines'), /Missing pilot access/)
  assert.equal(
    pilotXaiKey(true, '', true, () => 'fixture\n'),
    'fixture',
  )
})

test('account window replaces only covered reserves and preserves route limits and future charges', () => {
  const dir = mkdtempSync(join(tmpdir(), 'tts-'))
  const path = join(dir, 'cost.sqlite')
  const limits = { ...policy, microUsd: 100000, perRequest: 10000, tariff: 'dec24-xai-15' }
  let ledger = new PilotLedger(path, 30000, 3)
  try {
    const g = key(),
      x = key()
    for (const [item, code] of [
      [g, 'G'],
      [x, 'X'],
    ] as const) {
      const ticket = ledger.reserve(item, code, limits, 100)
      ticket.dispatch()
      assert.throws(() => ledger.snapshot('run', 10, 1011, 'tag', 0))
      ticket.unknown(new Response())
    }
    ledger.record(x, 'cancelled', 20, null, 20, 24000, 500)
    assert.throws(() => ledger.snapshot('run', 10, 1011, 'tag', Date.now() + 5000))
    ledger.snapshot('run', 10, 1011, 'tag', 0)
    assert.deepEqual(ledger.usage(), { calls: 2, spent: 1502 })
    assert.equal(ledger.usage('G').spent, 10000)
    assert.throws(() => ledger.reconcile(g, 0))
    ledger.close()
    ledger = new PilotLedger(path, 30000, 3)
    assert.throws(() => ledger.snapshot('run', 10, 999, 'tag', 0))
    assert.throws(() => ledger.snapshot('run', 10, 1011, 'other', 0))
    const next = ledger.reserve(key(), 'X', limits, 70)
    next.dispatch()
    next.unknown()
    assert.deepEqual(ledger.usage(), { calls: 3, spent: 11502 })
    ledger.snapshot('run', 10, 1011, 'tag', 0)
    assert.deepEqual(ledger.usage(), { calls: 3, spent: 11502 })
    assert.throws(() => ledger.reserve(key(), 'G', limits, 50))
  } finally {
    ledger.close()
    rmSync(dir, { recursive: true, force: true })
  }
})

test('TTS receipts do not release individual reserves or mask a delayed key balance', () => {
  const ledger = new PilotLedger(':memory:', 1000, 20)
  try {
    const post = (route: 'G' | 'F' | 'X', generation: string) => {
      const t = ledger.reserve(key(), route, policy, 8)
      t.dispatch()
      t.unknown(new Response(null, { headers: { 'x-generation-id': generation } }))
    }
    post('G', 'gen-fixture')
    post('X', 'gen-ignore')
    assert.deepEqual(
      ledger.pendingReceipts().map((r) => r.route),
      ['G'],
    )
    ledger.receipt('gen-fixture', 1500)
    assert.throws(() => ledger.receipt('gen-fixture', 0))
    assert.throws(() => ledger.snapshot('run', 0, 1200, 'tag', 0))
    ledger.snapshot('run', 0, 1500, 'tag', 0)
    post('G', 'gen-next-id')
    assert.throws(() => ledger.snapshot('run', 0, 1500, 'tag', 0))
    assert.equal(ledger.usage().spent, 22)
  } finally {
    ledger.close()
  }
})

test('reconciled nominal route holds may exceed ten dollars but combined exposure never can', () => {
  const dir = mkdtempSync(join(tmpdir(), 'pilot-'))
  const path = join(dir, 'cost.sqlite')
  const limits = { ...policy, microUsd: 12_000_000, perRequest: 6_000_000 }
  assert.throws(() => new PilotLedger(path, 10_000_001, 10))
  const ledger = new PilotLedger(path, 10_000_000, 10)
  try {
    const first = ledger.reserve(key(), 'G', limits, 100)
    first.dispatch()
    first.unknown()
    assert.throws(() => ledger.reserve(key(), 'G', limits, 100))
    ledger.snapshot('run', 0, 1000000, 'tag', 0)
    const second = ledger.reserve(key(), 'G', limits, 100)
    second.dispatch()
    second.unknown()
    assert.equal(ledger.usage('G').spent, 12_000_000)
    assert.equal(ledger.usage().spent, 6_001_000)
    assert.throws(() => ledger.reserve(key(), 'memory', limits, 100))
    ledger.snapshot('run', 0, 2000000, 'tag', 0)
    assert.throws(() => ledger.reserve(key(), 'G', limits, 100))
  } finally {
    ledger.close()
    rmSync(dir, { recursive: true, force: true })
  }
})

test('matched memory costs round up, survive a restart and are not charged twice', () => {
  const dir = mkdtempSync(join(tmpdir(), 'pilot-'))
  const path = join(dir, 'cost.sqlite')
  let ledger = new PilotLedger(path, 1000, 10)
  try {
    const send = (route: 'G' | 'memory') => {
      const id = key()
      const ticket = ledger.reserve(id, route, policy, 1)
      ticket.dispatch()
      ticket.unknown()
      return id.slot
    }
    const old = send('memory')
    ledger.snapshot('run', 0, 1000, 'tag', 0)
    const slot = send('memory')
    const voice = send('G')
    assert.throws(() => ledger.memoryReceipt('run', old, 0))
    assert.throws(() => ledger.memoryReceipt('run', voice, 0))
    assert.throws(() => ledger.memoryReceipt('run', slot, 10001))
    assert.throws(() => ledger.memoryReceipt('run', slot, -1))
    assert.equal(ledger.usage().spent, 21)
    ledger.memoryReceipt('run', slot, 1001)
    assert.throws(() => ledger.memoryReceipt('run', slot, 0))
    ledger.close()
    ledger = new PilotLedger(path, 1000, 10)
    assert.equal(ledger.usage().spent, 13)
    assert.throws(() => ledger.snapshot('run', 0, 2000, 'tag', 0))
    ledger.snapshot('run', 0, 3000, 'tag', 0)
    assert.equal(ledger.usage().spent, 3)
  } finally {
    ledger.close()
    rmSync(dir, { recursive: true, force: true })
  }
})

for (const route of ['G', 'X', 'F'] as const) {
  const faults = [
    ['access', 401],
    ['payment', 402],
    ['quota', 429],
    ['provider', 503],
    ['format', 200],
    ['network', 0],
    ['timeout', 0],
    ['cancelled', 0],
  ] as const
  for (const [outcome, status] of faults)
    test(route + ' records ' + outcome + ' without fallback', async () => {
      const { DatabaseSync } = await import('node:sqlite')
      const dir = mkdtempSync(join(tmpdir(), 'tts-fault-'))
      const path = join(dir, 'test.sqlite')
      const db = new PilotLedger(path, 100, 10)
      const controller = new AbortController()
      let attempts = 0
      let chunks = 0
      try {
        const stream = courseSpeech(settings, db, async (_, init) => {
          if (++attempts > 1) return pcm()
          if (outcome === 'timeout') throw new DOMException('Deadline', 'TimeoutError')
          if (outcome === 'network') throw new TypeError('Connection reset')
          if (outcome === 'cancelled') {
            controller.abort()
            assert.ok(init?.signal?.aborted)
            return pcm() // late successful response after cancellation
          }
          if (outcome === 'format')
            return new Response(new Uint8Array(1), { headers: { 'content-type': 'audio/pcm;rate=24000' } })
          return new Response(null, { status })
        })(route, 'call', key)
        await assert.rejects(
          stream({
            ...phrase(),
            signal: controller.signal,
            onAudio: async () => {
              chunks++
            },
          }),
        )
        assert.equal(attempts, 1)
        assert.equal(chunks, 0)
        assert.equal(db.usage().spent, 10)
        const reader = new DatabaseSync(path, { readOnly: true })
        try {
          assert.deepEqual(
            reader
              .prepare('SELECT outcome FROM synthesis')
              .all()
              .map((r) => r.outcome),
            [outcome],
          )
        } finally {
          reader.close()
        }
        if ([401, 402, 429].includes(status)) {
          await assert.rejects(stream(phrase()))
          assert.equal(attempts, 1)
        } else {
          await stream(phrase())
          assert.equal(attempts, 2)
        }
      } finally {
        db.close()
        rmSync(dir, { recursive: true, force: true })
      }
    })
}

test('T09 shared ceiling admits a single concurrent caller and never leaks its PCM to peers', async () => {
  for (const first of ['G', 'F', 'X'] as const) {
    const ledger = new PilotLedger(':memory:', 10, 10)
    let requests = 0
    const received: string[] = []
    const make = courseSpeech(settings, ledger, async () => {
      requests++
      return pcm()
    })
    try {
      const run = (route: typeof first, owner: string) =>
        make(
          route,
          owner,
          key,
        )({
          ...phrase(),
          onAudio: async () => {
            received.push(owner)
          },
        })
      const outcomes = await Promise.allSettled([run(first, 'one'), run(first, 'two')])
      assert.equal(outcomes.filter((r) => r.status === 'fulfilled').length, 1)
      assert.deepEqual([...new Set(received)], [outcomes[0].status === 'fulfilled' ? 'one' : 'two'])
      for (const route of ['G', 'F', 'X'] as const) await assert.rejects(run(route, 'other'))
      assert.deepEqual({ ...ledger.usage() }, { calls: 1, spent: 10 })
      assert.equal(requests, 1)
    } finally {
      ledger.close()
    }
  }
})

test('all cloud routes cancel ambiguous PCM responses before playback', async () => {
  for (const profile of ['G', 'X', 'F'] as const) {
    const db = new PilotLedger(':memory:', 100, 10)
    try {
      for (const format of [
        'audio/pcm-bad;rate=24000',
        'audio/pcm;rate=24000Hz',
        'audio/pcm;rate="24000',
        'audio/pcm;rate=24000;RATE=48000',
        'audio/pcm;rate=24000;channels=1.5',
        'audio/pcm;rate=24000;channels=1;channels=2',
      ]) {
        let cancelled = 0, packets = 0
        const stream = courseSpeech(settings, db, async () => new Response(new ReadableStream({
          start(c) { c.enqueue(new Uint8Array(4800)) },
          cancel() { cancelled++ },
        }), { headers: { 'content-type': format } }))(profile, 'test', key)
        await assert.rejects(stream({ ...phrase(), onAudio: async () => { packets++ } }))
        assert.equal(cancelled, 1)
        assert.equal(packets, 0)
      }
    } finally {
      db.close()
    }
  }
})
