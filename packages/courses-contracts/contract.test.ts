import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { checkCapabilities, CoursesClient, type DTO } from './index.ts'
import { readV1 } from './examples/client-v1.ts'

const example = (name: string) =>
  JSON.parse(readFileSync(new URL('./examples/' + name + '.json', import.meta.url), 'utf8'))
const view: DTO['Enrollment'] = example('enrollment')

test('old reader tolerates optional additions; new and old refuse unsupported requirements', () => {
  const extended = { ...view, supplemental: true }
  assert.deepEqual(readV1(view), readV1(extended))
  assert.ok(readV1(view).canAnswer)
  const unsupported = { ...view, requiredCapabilities: ['audio.v2'] }
  for (const read of [readV1, checkCapabilities]) assert.throws(() => read(unsupported), /capability_missing/)
})

test('one uncertain write and read by original key', async (t) => {
  const calls: string[] = []
  t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
    calls.push(url)
    if (init.method === 'POST') {
      const headers = new Headers(init.headers)
      assert.equal(headers.get('If-Match'), '"4"')
      assert.equal(headers.get('Idempotency-Key'), 'k')
      assert.equal(headers.get('X-CSRF-Token'), 'c')
      throw new TypeError()
    }
    return Response.json(example('unknown'))
  })
  const client = new CoursesClient()
  await assert.rejects(
    client.submit('e-1', 'a-1', example('submission'), { key: 'k', csrf: 'c', version: 4 }),
  )
  assert.equal((await client.lookup('k')).state, 'reconciling')
  assert.deepEqual(calls, [
    '/v1/courses/enrollments/e-1/attempts/a-1/submissions',
    '/v1/courses/operations/by-key/k',
  ])
  assert.deepEqual(example('confirmed').result.credit, [])
  assert.equal(example('error').code, 'stale_version')
})

test('preparation is a distinct operation using the existing v2 envelope and write guards', () => {
  const {paths} = JSON.parse(readFileSync(new URL('./openapi.json', import.meta.url),'utf8'))
  const operation = (suffix:string) => paths['/enrollments/{e}/lesson/' + suffix].post
  const prepare = operation('live-call-preparations')
  const open = operation('live-calls')
  assert.equal(prepare.operationId, 'prepareLiveCall')
  assert.equal(open.operationId, 'openLiveCall')
  for (const key of ['requestBody','parameters','responses']) assert.deepEqual(prepare[key],open[key])
})
