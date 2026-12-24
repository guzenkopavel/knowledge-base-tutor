import { test } from 'node:test'
import { strict as assert } from 'node:assert'
import { dialogueProbe } from './live-content.ts'

test('C4 counts the scene fact or corrected instrument only when it starts the sound', () => {
  for (const [personal, hotel, word] of [
    [true, true, 'Guitar'], [true, false, 'Viola'], [false, true, 'Receptionist'], [false, false, 'Barista'],
  ] as const) {
    const { pattern, setup } = dialogueProbe(personal, hotel)
    assert.equal(setup.length, personal ? 2 : 0)
    const accept = new RegExp(pattern, 'iu')
    assert(accept.test(word + '.'))
    for (const bad of ['Hello!', 'Violin', 'Hello ' + word, 'Um, ' + word, word + ' or violin', ''])
      assert(!accept.test(bad))
  }
})
