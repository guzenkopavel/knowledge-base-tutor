import { strict as assert } from 'node:assert'
import { test } from 'node:test'
import { reference, summarize, type Trace } from './live-timing.ts'

const fixture = () => {
  const pcm = new Int16Array(48000)
  pcm.fill(300, 0, 480)
  pcm.fill(1000, 960, 1201)
  const wav = reference(pcm)
  const trace: Trace = {
    capture: [0, 0, 0, ...wav.bins.map((n) => n * 0.65), 0],
    anchors: [15, 10, 20],
    marks: {
      final: 80,
      review: 100,
      submit: 180,
      receipt: 200,
      verdict: 450,
      screen: 470,
      sound: 510,
      content: 520,
    },
    gaps: [266],
  }
  return { wav, trace }
}

test('WAV end follows speech despite leading and trailing silence and capture gain', () => {
  const { wav, trace } = fixture()
  assert.equal(wav.end, 25)
  const result = summarize(trace, 'review', wav)
  assert.equal(result.marks.speechEnd, 65)
  assert.equal(result.editing, 80)
  assert.equal(result.c1, 35)
  assert.equal(result.c2, 70)
  assert.equal(result.c3, 250)
  assert.equal(result.toContent, 340)
  assert.equal(result.toScreen, 290)
  assert.deepEqual(result.gaps, [266])
  assert.equal(summarize(trace, 'auto', wav).c1, 135)
})

test('missing signal or cancellation does not turn absent measurements into zeroes', () => {
  const { wav, trace } = fixture()
  trace.capture.fill(0)
  trace.marks = { receipt: 100, verdict: 110 }
  trace.interrupted = true
  const result = summarize(trace, 'auto', wav)
  assert.equal(result.c1, undefined)
  assert.equal(result.c2, undefined)
  assert.equal(result.c3, 10)
  assert.equal(result.toContent, undefined)
  assert.throws(() => reference(new Int16Array(960)))
})
