import { test } from 'node:test'
import assert from 'node:assert/strict'
import { stats, audit, continuity } from './verify-live.mjs'

// All synthetic fixtures stay in process. No files that could be mistaken for pilot records.
function matrix() {
  const rows = []
  for (const version of ['base', 'candidate'])
    for (let run = 1; run <= 36; run++) {
      const base = {
        version,
        run,
        engine: 'reference',
        mode: 'review',
        outcome: 'ok',
        scenario: run % 2 ? 'cafe' : 'hotel',
        gaps: [],
      }
      for (const engine of ['reference', 'deeptutor'])
        for (const mode of ['review', 'auto']) {
          const receipt = mode === 'review' ? 2000 : 1500
          const verdict = receipt + (version === 'base' ? 10000 : 7000)
          rows.push({
            ...base,
            engine,
            mode,
            kind: 'feedback',
            score: 0.99,
            scenario: run % 2 ? 'A02' : 'A07',
            marks: {
              speechEnd: 0,
              final: 1450,
              receipt,
              verdict,
              screen: verdict + 25,
              ...(mode === 'review' ? { review: 1500, submit: 1800 } : {}),
              ...(version === 'candidate'
                ? {
                    speak: verdict + 100,
                    sound: verdict + 1300,
                    content: verdict + 1500,
                    end: verdict + 2500,
                  }
                : {}),
            },
          })
        }
      for (const kind of ['role', 'personal'])
        rows.push({
          ...base,
          kind,
          memory: 'ready',
          marks: {
            submit: 10,
            reply: 2000,
            speak: 2100,
            sound: 3000,
            content: 3010,
            end: 3200,
          },
        })
      for (const phase of ['early', 'middle', 'late'])
        rows.push({
          ...base,
          kind: 'interrupt',
          phase,
          correlation: 0.99,
          signedStopDeltaMs: -175,
          marks: {
            sound: 10,
            interruptStart: 200,
            detected: 500,
            stopCall: 300,
            stopped: 325,
            interrupted: 510,
          },
        })
    }
  return rows
}

test('even, odd and nearest-rank p95 use unrounded ordered durations', () => {
  assert.deepEqual(stats([10, 7, 4, 2]), { n: 4, p50: 5.5, p95: 10 })
  assert.deepEqual(stats(Array.from({ length: 21 }, (_, i) => 21 - i)), { n: 21, p50: 11, p95: 20 })
  assert.deepEqual(stats([]), { n: 0 })
})

test('full warm grid including negative signed stop deltas and C3 exactly 70%', () => {
  const report = audit(matrix())
  assert.equal(report.passes, true)
  assert.equal(report.received, 648)
  assert.equal(report.groups['candidate/middle'].ms.C5.p95, 0)
  assert.equal(report.groups['candidate/middle'].ms.signedStopDelta.p50, -175)
  assert.equal(report.groups['candidate/deeptutor/review'].ms.C3.deltaPct.p50, -30)
  assert.equal(report.pairs['deeptutor/auto'].candidate.n, 36)
  assert.equal(report.C6['candidate/feedback'].started, 144)
})

test('missing, malformed, wrong cell, duplicate, cold, loss and broken evidence never pass', () => {
  for (const mutate of [
    (a) => a.pop(),
    (a) => a.push(a[0]),
    (a) => (a[0].series = 'cold'),
    (a) => (a[0].scenario = 'A07'),
    (a) => (a[0].run = 0),
    (a) => (a[0].mode = 'invalid'),
    (a) => (a[0].score = 0.1),
    (a) => (a.at(-1).outcome = 'clarify'),
    (a) => delete a.at(-1).marks.stopped,
    (a) => (a.at(-1).signedStopDeltaMs = 0),
    (a) => (a.at(-1).marks.stopped = 199),
    (a) => (a[324].c3 = 0),
    (a) => (a[324].marks.content = 0),
    (a) => (a[324].marks.end = 0),
    (a) => (a[324].outcome = 'cancelled'),
    (a) => (a[324].gaps = [-1]),
  ]) {
    const a = matrix()
    mutate(a)
    assert.equal(audit(a).passes, false, mutate.toString())
  }
})

test('thresholds checked per group, baseline loss cannot substitute for paired sample size', () => {
  const rows = matrix()
  const group = rows.filter((r) => r.engine === 'deeptutor' && r.mode === 'auto')
  for (const r of group) if (r.version === 'candidate' && r.run <= 2) r.marks.verdict += 0.001
  assert.equal(audit(rows).groups['candidate/deeptutor/auto'].ms.C3.passes, false)
  const losses = matrix()
  for (const r of losses)
    if (r.engine === 'deeptutor' && r.mode === 'auto' && (r.version === 'base' ? r.run <= 4 : r.run > 32)) {
      r.outcome = 'lost'
      r.marks = {}
    }
  const result = audit(losses)
  assert.equal(result.pairs['deeptutor/auto'].candidate.n, 28)
  assert.ok(result.failures.includes('candidate/deeptutor/auto paired C3'))
})

test('strict C6 denominator, unknown after first sound and multiple gaps', () => {
  const rows = matrix().filter((r) => r.version === 'candidate' && r.kind === 'personal')
  rows.push(...structuredClone(rows.slice(0, 4)))
  rows[0].gaps = [250, 251, 252]
  rows[1].gaps = [500]
  const measured = continuity(rows)
  assert.equal(measured.passes, false)
  assert.equal(measured.rate, 0.05)
  assert.equal(measured.gapMs, 1003)
  assert.equal(measured.gapCount, 3)
  rows[1].gaps = []
  assert.equal(continuity(rows).passes, true)
  rows[2].outcome = 'lost'
  assert.equal(continuity(rows).rate, null)
})

test('replicated conversations retain failures and require thirty complete controls', () => {
  const rows = matrix()
  for (const row of rows.slice()) {
    if (['personal','role'].includes(row.kind))
      rows.push({...structuredClone(row),run:row.run+36})
  }
  const report = audit(rows,true)
  assert.equal(report.expected,792)
  assert.ok(report.passes)
  assert.equal(audit(matrix(),true).passes,false)
  const c = rows.filter(r=>r.version==='base' && r.kind==='role')
  c[0].outcome='denied'
  assert.equal(audit(rows,true).passes,false)
  for(const row of c.slice(1)) row.gaps=[500]
  const failedControl = audit(rows,true)
  assert.ok(failedControl.passes)
  assert.equal(failedControl.C6['base/role'].rate,null)
  assert.deepEqual(failedControl.C6['base/role'].interval,[71/72,1])
  assert.equal(failedControl.C6['base/role'].passes,false)
  for(const row of c.slice(1,43)) row.outcome='denied'
  assert.equal(audit(rows,true).passes,false)
  for(const row of c) row.outcome='ok'
  const current = rows.filter(r=>r.version==='candidate' && r.kind==='role')
  current[0].outcome='denied'
  c[0].outcome='denied'
  assert.equal(audit(rows,true).passes,false)
})
