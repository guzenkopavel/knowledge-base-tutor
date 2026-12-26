import assert from 'node:assert/strict'
import test from 'node:test'
import { matrixCampaign, validateMatrixEnv } from './matrix-fixture.ts'

test('matrix revisions require distinct explicit approval', () => {
  assert.equal(matrixCampaign({}), undefined)
  assert.equal(matrixCampaign({ COURSES_DIALOGUE_CAMPAIGN: 'matrix2', COURSES_MATRIX_APPROVED: '1' }), 2)
  const tail = { COURSES_DIALOGUE_CAMPAIGN: 'matrix3', COURSES_MATRIX3_APPROVED: '1', COURSES_MATRIX3_GENERATION: 'r1' }
  assert.equal(matrixCampaign(tail), 3)
  for (const env of [
    { COURSES_DIALOGUE_CAMPAIGN: 'matrix3' },
    { COURSES_MATRIX3_APPROVED: '1' },
    { COURSES_DIALOGUE_CAMPAIGN: 'matrix3', COURSES_MATRIX3_APPROVED: '1' },
    { ...tail, COURSES_MATRIX3_GENERATION: 'r2' },
    { COURSES_DIALOGUE_CAMPAIGN: 'matrix2', COURSES_MATRIX_APPROVED: '1', COURSES_MATRIX3_GENERATION: 'r1' },
    { ...tail, COURSES_MATRIX_APPROVED: '1' },
    { ...tail, COURSES_MATRIX_APPROVED: '0' },
    { ...tail, COURSES_QUALITY_APPROVED: '1' },
    { ...tail, COURSES_DIALOGUE_MODE: '1' },
    { ...tail, COURSES_MATRIX3_APPROVED: '0' },
    { COURSES_DIALOGUE_CAMPAIGN: 'matrix2', COURSES_MATRIX_APPROVED: '1', COURSES_MATRIX3_APPROVED: '1' },
  ]) assert.throws(() => matrixCampaign(env))
})

test('matrix stimulus remains bound to subject, arm and all registered environment fields', () => {
  const row = { slot: 'slot', subject: 'subject', metadata: { version: 'D' },
    env: { LIVE_FIRST: '1', PILOT_SLOT_1: 'slot', PILOT_NEW_SUBJECT: 'subject' } }
  const env = { ...row.env, LATENCY_ARM: 'D', COURSES_DIALOGUE_CAMPAIGN: 'matrix3', COURSES_MATRIX3_APPROVED: '1', COURSES_MATRIX3_GENERATION: 'r1' }
  validateMatrixEnv(row, env, 3)
  assert.throws(() => validateMatrixEnv(row, env, 2))
  assert.throws(() => validateMatrixEnv(row, { ...env, LATENCY_ARM: 'A' }, 3))
  assert.throws(() => validateMatrixEnv(row, { ...env, PILOT_SLOT_1: 'other' }, 3))
})
