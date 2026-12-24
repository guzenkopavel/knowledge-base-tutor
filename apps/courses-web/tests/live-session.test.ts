import { test } from 'node:test'
import assert from 'node:assert/strict'
import { LiveSession, delayed } from '../src/live-session'
import { waitOperation } from '../src/lesson-api'

const scope = { generation: 1, scopeRev: 'a', modeRev: 3 }
test('only the initiating tab may claim once in its original scope', () => {
  const first = new LiveSession()
  const second = new LiveSession()
  const signal = first.begin('voice', scope)
  first.toggle(true)
  first.bind('old', signal)
  assert.equal(first.claim('old', 1, scope), false)
  first.bind('op', first.begin('answer', scope))
  second.toggle(true)
  assert.equal(second.claim('op', 1, scope), false)
  assert.equal(first.claim('op', 1, { ...scope, generation: 2 }), false)
  assert.equal(first.claim('op', 1, { ...scope, scopeRev: 'b' }), false)
  assert.equal(first.claim('op', 1, scope), true)
  assert.equal(first.claim('op', 1, scope), false)
  first.bind('op', first.begin('voice', scope))
  assert.equal(first.claim('op', 1, scope), false)
})

test('late message, pause and disable/re-enable cannot resurrect speech', () => {
  const live = new LiveSession()
  live.toggle(true)
  const stale = live.begin('message', scope)
  const latest = live.begin('message', scope)
  assert.equal(stale.aborted, true)
  live.bind('stale', stale)
  assert.equal(live.claim('stale', 1, scope), false)
  live.bind('latest', latest)
  live.toggle(false)
  assert.equal(latest.aborted, true)
  live.toggle(true)
  assert.equal(live.claim('latest', 1, scope), false)
})

test('delay starts exactly 4000 ms after receipt', () => {
  assert.equal(delayed(91, 4090), false)
  assert.equal(delayed(91, 4091), true)
})

test('wait reports ready on first read, encodes cursor and rejects cross-operation snapshots', async (t) => {
  const signal = new AbortController().signal
  const data = {cursor:'a+b',operation:{operationId:'op',state:'confirmed'},enrollmentVersion:6}
  const calls: string[] = []
  t.mock.method(globalThis, 'fetch', async (url: string) => {
    calls.push(url)
    return calls.length === 2 ? new Response(null, {status:204}) : Response.json(data)
  })
  assert.deepEqual(await waitOperation('op', undefined, signal), data)
  assert.equal(await waitOperation('op', 'a+b', signal), undefined)
  await assert.rejects(waitOperation('other', undefined, signal))
  assert.equal(calls[0], '/v1/courses/operations/op/wait')
  assert.equal(calls[1], '/v1/courses/operations/op/wait?after=a%2Bb')
})
