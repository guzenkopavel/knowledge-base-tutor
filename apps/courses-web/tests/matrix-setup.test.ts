import assert from 'node:assert/strict'
import test from 'node:test'
import { setupStep, type SetupEvidence } from './matrix-setup.ts'

test('setup evidence records elapsed time and bounded failure categories', async () => {
  const proof: SetupEvidence = { durations: {} }
  const times = [100, 143, 200, 287]
  const clock = () => times.shift()!
  await setupStep(proof, 'initial', async () => {}, clock)
  const error = Object.assign(new Error('private detail'), { name: 'TimeoutError' })
  await assert.rejects(setupStep(proof, 'hotel_prepare', async () => { throw error }, clock), error)
  assert.deepEqual(proof, {
    durations: { initial: 43, hotel_prepare: 87 },
    failure: { phase: 'hotel_prepare', kind: 'timeout' },
  })
})
