// Pair the entire extra personal block with the primary series, including denials.
// No promotion of a short control to a passing result in either individual audit.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { audit, continuity, stats } from './verify-live.mjs'

const hash = data => createHash('sha256').update(data).digest('hex')
function read(dir, expected, warmups) {
  const lines = name => readFileSync(dir + '/' + name + '.jsonl', 'utf8').trimEnd().split('\n')
  const manifest = JSON.parse(readFileSync(dir + '/identity.json'))
  const warm = lines('warm'), cold = lines('warmup')
  assert.equal(warm.length, expected)
  assert.equal(cold.length, warmups)
  const receipts = lines('receipts')
  assert.equal(receipts.length, warm.length + cold.length)
  let w = 0, c = 0
  for (const item of receipts) {
    const {job: [cell, version, start], slot, sha256, exit, engine} = JSON.parse(item)
    const line = start ? warm[w++] : cold[c++]
    assert.equal(exit, 0)
    assert.equal(hash(line), sha256)
    const row = JSON.parse(line)
    assert.equal(row.version, version)
    assert.equal(row.engine, engine)
    assert.equal(row.run, (start || 1) + slot)
    assert.equal(row.kind === 'feedback' ? row.mode : row.phase ?? row.kind, cell)
    assert.equal(row.series, start ? 'warm' : 'warmup')
  }
  assert.equal(w, expected)
  assert.equal(c, warmups)
  return {manifest, rows: warm.map(line => JSON.parse(line))}
}
const original = read(process.argv[2], 792, 18)
const extra = read(process.argv[3], 144, 2)
assert.equal(extra.manifest.inputs.extension, hash(readFileSync(new URL('live-personal.py', import.meta.url))))
delete extra.manifest.inputs.extension
assert.deepEqual(original.manifest, extra.manifest)
assert(extra.rows.every(r => r.kind === 'personal' && r.engine === 'reference'))
const first = audit(original.rows, true)
const second = audit(original.rows.filter(r => r.kind !== 'personal').concat(extra.rows), true)
const failures = []
for (const result of [first, second]) {
  for (const reason of result.failures) {
    if (!['base/personal insufficient C4', 'base/personal incomplete C6 control'].includes(reason))
      failures.push(reason)
  }
}
const personal = {}
for (const version of ['base','candidate']) {
  const rows = original.rows.concat(extra.rows).filter(r => r.kind === 'personal' && r.version === version)
  const c4 = stats(rows.filter(r => r.outcome === 'ok').map(r => r.marks.content - r.marks.submit))
  const c6 = continuity(rows)
  personal[version] = {c4,c6}
  if (c4.n < 30 || c6.started - c6.unknown < 30) failures.push(version + ' insufficient personal')
  if (version === 'base' && c6.unknown && 20 * c6.affected < c6.started) failures.push('uncertain control')
  if (version === 'candidate' && (!c6.passes || c4.p50 > 3000 || c4.p95 > 6000))
    failures.push('combined personal')
}
console.log(JSON.stringify({first, second, personal, failures, passes: failures.length === 0}, null, 2))
if (failures.length) process.exitCode = 1
