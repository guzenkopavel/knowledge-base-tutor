import assert from 'node:assert/strict'
import test from 'node:test'
import { gradeHeading } from '../../apps/courses-web/tests/course-fixture-proof.ts'

const result = { credit: ['quantity'], criteria: { quantity: 'met' } }
const attempt = { state: 'confirmed', result, answer: 'Two towels, please.' }
const view = { state: 'in_lesson', feedback: result, current: null, allowedActions: ['next'] }

test('grade heading requires a matching confirmed verdict and actual transition', () => {
  assert.equal(gradeHeading(view, attempt), 'Результат попытки')
  const final = { ...view, state: 'completed', allowedActions: [] }
  assert.equal(gradeHeading(final, attempt), 'Курс завершён')
  for (const bad of [
    { ...view, allowedActions: [] }, { ...view, current: { activity: 'other' } },
    { ...view, pendingOperation: 'pending' }, { ...view, feedback: { credit: [] } },
    { ...final, allowedActions: ['next'] }, { ...view, state: 'unknown' }, { ...view, state: 'active' },
  ]) assert.throws(() => gradeHeading(bad, attempt))
  for (const bad of [{ ...attempt, state: 'submitted' }, { ...attempt, result: null }])
    assert.throws(() => gradeHeading(view, bad))
  assert.throws(() => gradeHeading(final, { ...attempt, answer: undefined }))
  const skipped = { state: 'skipped', result: { credit: [], criteria: {}, reason: 'Skipped' } }
  const skippedView = { ...view, feedback: skipped.result }
  assert.equal(gradeHeading(skippedView, skipped, 'skipped'), 'Результат попытки')
  assert.throws(() => gradeHeading(skippedView, skipped))
  assert.throws(() => gradeHeading(skippedView, { ...skipped, answer: 'text' }, 'skipped'))
  assert.throws(() => gradeHeading(skippedView, { ...skipped, result: { ...skipped.result, credit: ['quantity'] } }, 'skipped'))
  assert.throws(() => gradeHeading({ ...skippedView, state: 'completed', allowedActions: [] }, skipped, 'skipped'))
})
