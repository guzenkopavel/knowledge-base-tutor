import test from 'node:test'
import assert from 'node:assert/strict'
import { distancePoints, motionAt, stepTime, validMotion } from '../src/lesson-motion'

const f1 = [{ time: 0, position: 0 }, { time: 2, position: 6 },
  { time: 4, position: 6 }, { time: 6, position: 2 }]

test('F1 preserves model time, rest and return distance', () => {
  assert(validMotion(f1))
  assert.deepEqual(motionAt(f1, 3), { position: 6, distance: 6 })
  assert.deepEqual(motionAt(f1, 5), { position: 4, distance: 8 })
  assert.deepEqual(motionAt(f1, 6), { position: 2, distance: 10 })
  assert.deepEqual(distancePoints(f1).map(p => p.position), [0, 6, 6, 10])
  assert.equal(stepTime(f1, 3, -1), 2)
  assert.equal(stepTime(f1, 3, 1), 4)
  assert.equal(stepTime(f1, 0, -1), 0)
  assert.equal(stepTime(f1, 6, 1), 6)
})

test('invalid time axes cannot be rendered as motion', () => {
  assert(!validMotion([]))
  assert(!validMotion([{ time: 0, position: 1 }, { time: 0, position: 2 }]))
  assert(!validMotion([{ time: 0, position: 1 }, { time: 1, position: NaN }]))
})
