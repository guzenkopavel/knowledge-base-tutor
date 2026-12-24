import { test } from 'node:test'
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { warmVoice } from '../src/providers/course-warm.ts'

const binary = fileURLToPath(new URL('../../../.venv/bin/course-synth',import.meta.url))
const skip = !existsSync(binary)

test('missing local synthesis process fails closed without hanging subsequent turns', async () => {
  const voice = warmVoice(binary + '-missing')
  try {
    for (let i=0;i<2;i++) await assert.rejects(voice.synthesize('Hello','en',new AbortController().signal))
  } finally { voice.close() }
})

test('separate English and Russian PCM, cancellation during synthesis and later replay', {skip}, async () => {
  const voice = warmVoice(binary)
  const signal = new AbortController().signal
  try {
    const [a,b] = await Promise.all([voice.synthesize('Hello','en',signal),
      voice.synthesize('Добрый день, что желаете?','auto',signal)])
    assert.ok(a.length>8000 && b.length>a.length && a.length%2===0 && b.length%2===0)
    assert.ok(a.some(x=>x!==0) && b.some(x=>x!==0))
    const controller = new AbortController()
    const aborted = voice.synthesize('What would you like? '.repeat(25),'en',controller.signal)
    setTimeout(()=>controller.abort(),5)
    await assert.rejects(aborted)
    const c = await voice.synthesize('Hello','en',signal)
    assert.ok(Math.abs(c.length-a.length)<2400)
    await assert.rejects(voice.synthesize('Hello','en',controller.signal))
  } finally { voice.close() }
  await assert.rejects(voice.synthesize('Hello','en',signal))
})
