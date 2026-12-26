import test from 'node:test'
import assert from 'node:assert/strict'
import { courseChannel } from '../src/course-channel.ts'

test('speak keeps a bounded authorization deadline and caller cancellation', async t => {
  const deadlines: number[] = []
  const timeout = AbortSignal.timeout.bind(AbortSignal)
  t.mock.method(AbortSignal, 'timeout', (ms: number) => {
    deadlines.push(ms)
    return timeout(ms)
  })
  const caller = new AbortController()
  t.mock.method(globalThis, 'fetch', async (_url: unknown, options: RequestInit) => {
    assert(options.signal)
    assert.equal(options.signal.aborted, false)
    if (!caller.signal.aborted) {
      caller.abort()
      assert.equal(options.signal.aborted, true)
    }
    return Response.json({ status: 'accepted' })
  })
  const channel = courseChannel('http://127.0.0.1:19550', 'x'.repeat(32))
  await channel({
    type: 'course.v2.speak', callId: 'call', requestId: 'request',
    playbackId: 'playback', generation: 1, scopeRev: 'scope',
    deliveryId: 'delivery', contentRev: 'revision', seq: 1,
  }, caller.signal)
  await channel({
    type: 'course.v1.speak', callId: 'call', turnId: 'turn', seq: 1,
    inputRev: 0, generation: 1, deliveryId: 'delivery', scopeRev: 'scope',
  }, new AbortController().signal)
  await channel({ type: 'course.v2.open', callId: 'call', ticket: 'fixture' }, new AbortController().signal)
  await channel({ type: 'course.v1.open', callId: 'call', ticket: 'fixture' }, new AbortController().signal)
  assert.deepEqual(deadlines, [15000, 5000, 15000, 5000])
})
