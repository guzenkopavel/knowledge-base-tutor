import assert from 'node:assert/strict'
import test from 'node:test'
import { card, command } from './persona-validation.js'

const validCard = { name: 'Mira', age_band: 'adult', profession: 'mentor', domains: [], tone: {}, editable: [] }

test('persona enumerations accept strings and reject JSON arrays', () => {
  assert.equal(card(validCard), true)
  assert.equal(card({ ...validCard, age_band: ['adult'] }), false)
  assert.equal(command({ persona_id: 'mira', visibility: 'tenant', card: validCard }, 'create'), true)
  assert.equal(command({ persona_id: 'mira', visibility: ['tenant'], card: validCard }, 'create'), false)
})
