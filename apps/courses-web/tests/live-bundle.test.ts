import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { verifyLatencyFixture } from './live-fixtures.ts'

test('bundle fixture accepts only its isolated directory and pinned auditor', () => {
  const home = realpathSync(mkdtempSync('/tmp/persea-bundle-'))
  const base = home + '/.local/share/persea-tts-pilot/ll5/block5'
  mkdirSync(base + '/memory', { recursive: true, mode: 0o700 })
  const keys = ['HOME','LATENCY_ARM','COURSES_TTS_ISOLATED','COURSES_TTS_COMPARE','COURSES_TTS_BUNDLE',
    'COURSES_TTS_COMPARE_RESUME','COURSES_LATENCY_DIAG','COURSES_DIAGNOSTIC_APPROVED',
    'COURSE_PILOT_ASR','COURSES_TTS_DIRECTORY','COURSES_COMPANION_CONFIG','PILOT_NEW_SUBJECT']
  const previous = Object.fromEntries(keys.map(k => [k, process.env[k]]))
  try {
    for (const [arm, port, file] of [['A','19742','client-A.json'], ['D','19942','client.json']]) {
      const config = base + '/memory/' + file
      writeFileSync(config, JSON.stringify({a:{tenant:'demo',memory:'http://127.0.0.1:'+port,
        agent:'http://127.0.0.1:19944',operator:'http://127.0.0.1:19945'}}), {mode:0o600})
      Object.assign(process.env, { HOME:home, LATENCY_ARM:arm, COURSES_TTS_ISOLATED:'1',
        COURSES_TTS_COMPARE:'1', COURSES_TTS_BUNDLE:'1', COURSES_LATENCY_DIAG:'1',
        COURSES_DIAGNOSTIC_APPROVED:'1', COURSE_PILOT_ASR:'turbo', COURSES_TTS_DIRECTORY:base,
        COURSES_COMPANION_CONFIG:config, PILOT_NEW_SUBJECT:'11111111-1111-4111-8111-111111111111' })
      delete process.env.COURSES_TTS_COMPARE_RESUME
      assert.doesNotThrow(() => verifyLatencyFixture())
      process.env.COURSE_PILOT_ASR = 'base'
      assert.throws(() => verifyLatencyFixture())
      process.env.COURSE_PILOT_ASR = 'turbo'
      process.env.COURSES_TTS_COMPARE_RESUME = '1'
      assert.throws(() => verifyLatencyFixture())
      delete process.env.COURSES_TTS_COMPARE_RESUME
      process.env.COURSES_TTS_DIRECTORY = base.replace('block5','block4')
      assert.throws(() => verifyLatencyFixture())
    }
  } finally {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[key]
      else process.env[key] = value
    }
    rmSync(home, { recursive:true, force:true })
  }
})
