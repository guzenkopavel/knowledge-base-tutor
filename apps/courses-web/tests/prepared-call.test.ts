import test from 'node:test'
import assert from 'node:assert/strict'
import { PreparedCall } from '../src/prepared-call'
import type { Call, Lesson } from '../src/lesson-api'

const scope = { lessonId: 'l', scopeRev: 's', generation: 1, modeRev: 1 } as Lesson
const grant = (expiresAt = '2099-01-01T00:00:00Z'): Call => ({
  url: 'ws://127.0.0.1:1234/course.v2', callId: 'c', ticket: 'fixture', expiresAt,
})
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(r => { resolve = r })
  return { promise, resolve }
}
function fixture(signal: AbortSignal, ticket = Promise.resolve(grant())) {
  const connecting = deferred<void>()
  const entered = deferred<void>()
  let closes = 0, connects = 0, lost!: () => void, ticketSignal!: AbortSignal
  const channel = {
    async connect() { connects++; entered.resolve(); await connecting.promise },
    close() { closes++ },
  }
  const prepared = new PreparedCall(signal, scope, async s => { ticketSignal = s; return ticket }, onLost => {
    lost = onLost
    return channel
  })
  return { prepared, channel, connecting, entered, closes: () => closes, connects: () => connects,
    lose: () => lost(), ticketSignal: () => ticketSignal }
}

test('abort before ticket or during connect cannot transfer ownership', async () => {
  const controller = new AbortController()
  const ticket = deferred<Call>()
  const f = fixture(controller.signal, ticket.promise)
  await Promise.resolve()
  controller.abort()
  ticket.resolve(grant())
  assert.equal(await f.prepared.take(() => scope), undefined)
  assert.equal(f.connects(), 0)
  assert.ok(f.ticketSignal().aborted)
  const second = new AbortController()
  const g = fixture(second.signal)
  await g.entered.promise
  const take = g.prepared.take(() => scope)
  second.abort()
  g.connecting.resolve()
  assert.equal(await take, undefined)
  assert.equal(g.closes(), 1)
})

test('scope, mode, generation, expiration and lost readiness prevent transfer', async () => {
  for (const selected of [
    { ...scope, lessonId: 'other' }, { ...scope, scopeRev: 'other' },
    { ...scope, generation: 2 }, { ...scope, modeRev: 2 }, undefined,
  ]) {
    const f = fixture(new AbortController().signal)
    await f.entered.promise
    f.connecting.resolve()
    assert.equal(await f.prepared.take(() => selected), undefined)
    assert.equal(f.closes(), 1)
  }
  const lost = fixture(new AbortController().signal)
  await lost.entered.promise
  lost.lose()
  lost.connecting.resolve()
  assert.equal(await lost.prepared.take(() => scope), undefined)
  assert.equal(lost.closes(), 1)
  const expired = fixture(new AbortController().signal, Promise.resolve(grant('2000-01-01T00:00:00Z')))
  assert.equal(await expired.prepared.take(() => scope), undefined)
  assert.equal(expired.connects(), 0)
})

test('independent intentions and windows transfer only their own channel once', async () => {
  const first = new AbortController(), second = new AbortController()
  const a = fixture(first.signal), b = fixture(second.signal)
  await Promise.all([a.entered.promise, b.entered.promise])
  a.connecting.resolve(); b.connecting.resolve()
  assert.equal(await a.prepared.take(() => scope), a.channel)
  assert.equal(await a.prepared.take(() => scope), undefined)
  first.abort()
  assert.equal(a.closes(), 0)
  second.abort()
  assert.equal(await b.prepared.take(() => scope), undefined)
  assert.equal(b.closes(), 1)
})
