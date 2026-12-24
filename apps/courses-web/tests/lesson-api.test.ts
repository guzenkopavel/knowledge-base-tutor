import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lessonApi, type Lesson } from '../src/lesson-api'
import { CoursesError } from '@persea/courses-contracts'

export const lesson: Lesson = {
  lessonId: 'lesson1',
  mode: 'review',
  modeRev: 2,
  generation: 1,
  role: 'Бариста',
  scope: 'role',
  conversation: false,
  scopeRev: 'r1',
  sceneId: 'scene1',
  agentId: 'tutor',
  agents: ['tutor', 'mentor'],
  capabilities: { voice: true, memory: true },
  memoryEnabled: true,
  memoryState: 'ready',
  pendingOp: null,
  acceptedText: null,
}

test('course.v1 consumer uses a separate mode revision, scope-safe calls and immutable delivery evidence', async (t) => {
  const client = lessonApi('user/1')
  const write = { key: 'k1', csrf: 'test', version: 8 }
  const examples = [
    ['/lesson', 'GET', undefined, lesson],
    ['/lesson/mode', 'PUT', { mode: 'auto' }, { mode: 'auto', modeRev: 3 }],
    [
      '/lesson/calls',
      'POST',
      { lessonId: 'lesson1', generation: 1, modeRev: 3, scopeRev: 'r1' },
      { callId: 'c1', ticket: 'single-use' },
    ],
    [
      '/lesson/turns/t%2F1/resolve',
      'POST',
      { inputRev: 2, decision: 'confirmAnswer', text: 'Tea', edited: true },
      { operationId: 'op1', state: 'accepted' },
    ],
    [
      '/lesson/settings',
      'POST',
      { scope: 'personal', scopeRev: 'r1' },
      { ...lesson, scope: 'personal', conversation: true, scopeRev: 'r2' },
    ],
    [
      '/lesson/messages',
      'POST',
      { text: 'Я играю на альте', modality: 'speech', scopeRev: 'r2' },
      { messageId: 'm1', contentRev: 1, digest: 'digest1', text: 'Договорились', memoryState: 'pending' },
    ],
    ['/lesson/messages/m1/shown', 'POST', { contentRev: 1, digest: 'digest1' }, { status: 'shown' }],
    ['/lesson/mode', 'PUT', { mode: 'auto' }, { code: 'stale_version' }, 412],
  ] as const
  let count = 0
  t.mock.method(globalThis, 'fetch', async (url: string, init: RequestInit) => {
    const [path, method, body, result, status] = examples[count++]
    assert.equal(url, '/v1/courses/enrollments/user%2F1' + path)
    assert.equal(init.method, method)
    assert.deepEqual(init.body ? JSON.parse(String(init.body)) : undefined, body)
    if (method !== 'GET') {
      const headers = new Headers(init.headers)
      assert.equal(headers.get('If-Match'), method === 'PUT' ? '"2"' : '"8"')
      assert.equal(headers.get('Idempotency-Key'), 'k' + count)
      assert.equal(headers.get('X-CSRF-Token'), 'test')
    }
    return Response.json(result, { status: status || 200 })
  })
  const key = (version = write.version) => ({ ...write, version, key: 'k' + (count + 1) })
  const state = await client.read()
  const update = await client.setMode('auto', key(state.modeRev))
  await client.open({ ...state, ...update }, key())
  await client.resolve('t/1', { decision: 'confirmAnswer', inputRev: 2, text: 'Tea', edited: true }, key())
  const personal = await client.settings({ scope: 'personal' }, state.scopeRev, key())
  const reply = await client.message('Я играю на альте', 'speech', personal.scopeRev, key())
  await client.shown(reply, key())
  await assert.rejects(
    client.setMode('auto', key(2)),
    (e: unknown) => e instanceof CoursesError && e.status === 412,
  )
  assert.equal(count, examples.length)
})

import { courseControl, courseOutput } from '@voice/voice-protocol/course-v1'

test('course.v1 wire contract for S1/S3/S6 and playback', () => {
  const control = (type: string, extra: object) => {
    const body = { type: 'course.v1.' + type, ...extra }
    assert.deepEqual(courseControl.parse(body), body)
  }
  control('open', { ticket: 'synthetic', callId: 'c1' })
  control('speak', { deliveryId: 'd1', voice: 'auto' })
  control('played', { playbackId: 'p1', segment: 0, playedSamples: 480 })
  control('stop', {})
  control('mute', { muted: true })
  for (const decision of [
    { status: 'review', intent: 'answer' },
    { status: 'accepted', intent: 'answer', operationId: 'op1' },
    { status: 'stale' },
  ]) {
    const body = { type: 'course.v1.final', turnId: 't1', inputRev: 1, text: 'Tea', decision }
    assert.deepEqual(courseOutput.parse(body), body)
  }
  assert(!courseControl.safeParse({ type: 'course.v1.final', text: 'Tea', author: 'verified' }).success)
})
