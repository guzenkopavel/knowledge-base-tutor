import test from 'node:test'
import assert from 'node:assert/strict'
import { CoursesClient, CoursesError, type DTO } from '@persea/courses-contracts'
import { readLessonState, canAnswer, send, verifySession } from '../src/flow'
import view from '../../../packages/courses-contracts/examples/enrollment.json'
import confirmed from '../../../packages/courses-contracts/examples/confirmed.json'

const write = { version: view.version, csrf: 'csrf', key: 'one' }
test('lost receipt resolved before retry and original key retained', async () => {
  const client = new CoursesClient()
  let retry = 0
  client.lookup = async (key) => {
    assert.equal(key, write.key)
    if (++retry === 1) return confirmed as DTO['Operation']
    throw new CoursesError('unavailable', 404)
  }
  const sent: (typeof write)[] = []
  const run = async (w: typeof write) => {
    sent.push(w)
    if (sent.length < 3) throw new TypeError()
    return confirmed as DTO['Operation']
  }
  await send(client, write, run, async () => {})
  assert.equal(sent.length, 1)
  await send(client, write, run, async () => {})
  assert.deepEqual(sent, [write, write, write])
})
test('session changes invalidate cached views', () => {
  assert.throws(() => verifySession('first', 'second'), /session_expired/)
})
test('shown assisted card allows response, not independent credit; unknown action fails closed', () => {
  assert.equal(canAnswer(view as DTO['Enrollment']), true)
  assert.equal(confirmed.result.credit.length, 0)
  assert.equal(canAnswer({ ...view, allowedActions: ['future'] } as unknown as DTO['Enrollment']), false)
  assert.equal(canAnswer({ ...view, current: { ...view.current, shown: false } } as DTO['Enrollment']), false)
})

test('a verdict committed between reads cannot display another attempt', async () => {
  let reads = 0
  const client = {
    enrollment: async () => ({ version: 3 }),
    progress: async () => (++reads === 1 ? { version: 2, attempts: [{ state: 'submitted' }] } :
      { version: 3, attempts: [{ state: 'confirmed', operationId: 'hotel' }] }),
  } as unknown as CoursesClient
  const pair = await readLessonState(client, 'enrollment', new AbortController().signal)
  assert.equal(pair.progress.attempts[0].operationId, 'hotel')
  assert.equal(reads, 2)
})

test('old progress needs two equal enrollment versions around it', async () => {
  let reads = 0
  const client = {
    enrollment: async () => ({ version: ++reads === 1 ? 2 : 3 }),
    progress: async () => ({ attempts: [{ answer: reads > 1 ? 'new' : 'old' }] }),
  } as unknown as CoursesClient
  const result = await readLessonState(client, 'enrollment', new AbortController().signal)
  assert.equal(result.next.version, 3)
  assert.equal(result.progress.attempts[0].answer, 'new')
  assert.equal(reads, 4)
})

test('continuously conflicting projections cannot be published', async () => {
  const client = {
    enrollment: async () => ({ version: 1 }),
    progress: async () => ({ version: 2 }),
  } as unknown as CoursesClient
  await assert.rejects(readLessonState(client, 'enrollment', new AbortController().signal), /stale_version/)
})
