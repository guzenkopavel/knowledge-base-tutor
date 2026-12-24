// Independent warm-series audit. Run with Node 22+ and all anonymized JSONL files.
// Deliberately ignores driver-supplied metric durations, except to flag disagreement.
// This verifies measurement evidence only. It cannot attest builds, cost, C7 or AT.
import { pathToFileURL } from 'node:url'
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'

const versions = ['base', 'candidate']
const feedback = ['deeptutor/review', 'deeptutor/auto', 'reference/review', 'reference/auto']
const chats = ['role', 'personal']
const phases = ['early', 'middle', 'late']
const cells = [...feedback, ...chats, ...phases]
const outcomes = ['ok', 'not_started', 'cancelled', 'lost', 'text', 'timeout', 'denied', 'clarify', 'error']
const each = 36
const min = 30
const finite = (n) => Number.isFinite(n) && n >= 0
const ordered = (...marks) => marks.every((v, i) => finite(v) && (!i || v >= marks[i - 1]))

export function stats(values) {
  const n = values.length
  if (!n) return { n }
  const sorted = values.toSorted((a, b) => a - b)
  return { n, p50: (sorted[(n - 1) >> 1] + sorted[n >> 1]) / 2, p95: sorted[Math.ceil((n * 95) / 100) - 1] }
}

function cell(row) {
  if (row.kind === 'feedback' && !row.phase) return row.engine + '/' + row.mode
  if (row.engine !== 'reference' || row.mode !== 'review') return
  if (chats.includes(row.kind) && !row.phase) return row.kind
  if (row.kind === 'interrupt' && phases.includes(row.phase)) return row.phase
}

function derive(row) {
  const m = row.marks
  const check = (ok, key) => {
    if (!ok) throw Error(key)
  }
  if (row.kind === 'interrupt') {
    check(
      ordered(m.sound, m.interruptStart, m.detected) &&
        ordered(m.interruptStart, m.stopped) &&
        ordered(m.stopCall, m.stopped) &&
        finite(m.interrupted),
      'unconfirmed-stop',
    )
    check(row.correlation >= 0.75 && Number.isFinite(row.correlation), 'missing-interruption-input')
    const signed = m.stopped - m.detected
    check(row.signedStopDeltaMs === signed, 'stop-delta')
    return {
      C5: Math.max(0, signed),
      signedStopDelta: signed,
      detection: m.detected - m.interruptStart,
      endToStop: m.stopped - m.interruptStart,
      phaseOffset: m.interruptStart - m.sound,
    }
  }
  const audio = row.kind !== 'feedback' || row.version === 'candidate'
  if (audio) check(ordered(m.speak, m.sound, m.content, m.end) && m.end > m.content, 'incomplete-audio')
  if (row.kind !== 'feedback') {
    check(row.memory === 'ready' && ordered(m.submit, m.reply, m.speak), 'message-path')
    return {
      C4: m.content - m.submit,
      toSound: m.sound - m.submit,
      reply: m.reply - m.submit,
      preparation: m.sound - m.speak,
      launch: m.speak - m.reply,
    }
  }
  const review = row.mode === 'review'
  check(
    ordered(m.speechEnd, m.final, m.receipt, m.verdict, m.screen) &&
      row.score >= 0.75 &&
      Number.isFinite(row.score),
    'incomplete-answer',
  )
  if (review) check(ordered(m.final, m.review, m.submit, m.receipt), 'review-order')
  if (audio) check(ordered(m.verdict, m.speak), 'premature-feedback')
  else check(m.sound === undefined && m.content === undefined, 'unexpected-base-audio')
  const from = review ? m.submit : m.speechEnd
  const result = {
    C1: (review ? m.review : m.receipt) - m.speechEnd,
    C3: m.verdict - m.receipt,
    toScreen: m.screen - from,
    toVerdict: m.verdict - from,
    ...(review ? { editing: m.submit - m.review, submission: m.receipt - m.submit } : {}),
    ...(audio ? { C2: m.content - m.verdict, toSound: m.sound - from, toContent: m.content - from } : {}),
  }
  for (const [name, value] of Object.entries(result)) {
    const key = name.startsWith('C') ? name.toLowerCase() : name
    if (key in row) check(row[key] === value, 'driver-disagreement-' + name)
  }
  return result
}

export function continuity(rows) {
  let sounded = 0,
    unknown = 0,
    affected = 0,
    count = 0,
    total = 0
  for (const row of rows) {
    if (!finite(row.marks.sound)) continue
    sounded++
    if (
      row.outcome !== 'ok' ||
      !finite(row.marks.end) ||
      row.marks.end <= row.marks.sound ||
      !Array.isArray(row.gaps) ||
      !row.gaps.every(finite)
    ) {
      unknown++
      continue
    }
    let hit = false
    for (const ms of row.gaps)
      if (ms > 250) {
        count++
        total += ms
        hit = true
      }
    if (hit) affected++
  }
  return {
    started: sounded,
    unknown,
    affected,
    gapCount: count,
    gapMs: total,
    rate: sounded && !unknown ? affected / sounded : null,
    passes: sounded >= min && !unknown && 20 * affected < sounded,
  }
}

export function audit(rows, replicateChat = false) {
  const planned = id => replicateChat && chats.includes(id) ? 72 : each
  const failures = []
  const groups = {},
    C6 = {},
    pairs = {}
  const buckets = new Map()
  for (const v of versions) for (const id of cells) buckets.set(v + '/' + id, new Map())
  rows.forEach((r, i) => {
    const bad = () => failures.push('invalid-row-' + (i + 1))
    if (
      !r ||
      !versions.includes(r.version) ||
      !outcomes.includes(r.outcome) ||
      (r.series ?? 'warm') !== 'warm' ||
      !Number.isInteger(r.run) ||
      r.run < 1 ||
      r.run > planned(cell(r)) ||
      !r.marks ||
      typeof r.marks !== 'object' ||
      Array.isArray(r.marks) ||
      !Object.values(r.marks).every(finite) ||
      !Array.isArray(r.gaps) ||
      !r.gaps.every(finite)
    )
      return bad()
    const id = cell(r),
      name = r.version + '/' + id,
      group = buckets.get(name)
    const expected = r.kind === 'feedback' ? ['A07', 'A02'] : ['hotel', 'cafe']
    if (!group || r.scenario !== expected[r.run % 2]) return bad()
    if (group.has(r.run)) {
      failures.push(name + ' duplicate ' + r.run)
      return
    }
    const item = { row: r }
    group.set(r.run, item)
    if (r.outcome === 'ok') {
      try {
        item.metrics = derive(r)
      } catch (e) {
        failures.push(name + ' ' + r.run + ' ' + e.message)
      }
    }
  })
  for (const [name, group] of buckets) {
    const counts = Object.fromEntries(outcomes.map((o) => [o, 0]))
    const missing = [],
      samples = {}
    const size = planned(name.slice(name.indexOf('/') + 1))
    for (let i = 1; i <= size; i++) {
      const item = group.get(i)
      if (!item) {
        missing.push(i)
        continue
      }
      counts[item.row.outcome]++
      for (const [k, n] of Object.entries(item.metrics ?? {})) (samples[k] ??= []).push(n)
    }
    if (missing.length) failures.push(name + ' missing ' + missing.join(','))
    const ms = Object.fromEntries(Object.entries(samples).map(([k, a]) => [k, stats(a)]))
    const id = name.slice(name.indexOf('/') + 1)
    const candidate = name.startsWith('candidate/')
    const needed = feedback.includes(id)
      ? candidate
        ? ['C1', 'C2', 'C3']
        : ['C1', 'C3']
      : chats.includes(id)
        ? ['C4']
        : ['C5']
    for (const k of needed) if (!(ms[k]?.n >= min)) failures.push(name + ' insufficient ' + k)
    groups[name] = {
      planned: size,
      observed: group.size,
      started: group.size - counts.not_started,
      outcomes: counts,
      ms,
    }
    if (!candidate) continue
    const control = groups['base/' + id]
    if (
      counts.ok < control.outcomes.ok ||
      counts.clarify > control.outcomes.clarify ||
      counts.lost > control.outcomes.lost
    )
      failures.push(name + ' increased non-success, loss or clarification')
    for (const [key, dist] of Object.entries(ms)) {
      const base = control.ms[key]
      if (base) {
        const delta = (q) => dist[q] - base[q]
        const percent = (q) => (base[q] > 0 ? (100 * delta(q)) / base[q] : null)
        dist.deltaMs = { p50: delta('p50'), p95: delta('p95') }
        dist.deltaPct = { p50: percent('p50'), p95: percent('p95') }
      }
      if (key === 'C1' || key === 'C2') dist.passes = dist.n >= min && dist.p50 <= 1500 && dist.p95 <= 3000
      if (key === 'C4') dist.passes = dist.n >= min && dist.p50 <= 3000 && dist.p95 <= 6000
      if (key === 'C5') dist.passes = dist.n >= min && dist.p95 <= 300
      if (key === 'C3' && id.startsWith('deeptutor/')) {
        dist.passes = improvedByThirtyPercent(base, dist)
        const before = [],
          after = []
        for (const [run, item] of group) {
          const c = buckets.get('base/' + id).get(run)
          if (c?.metrics && item.metrics) {
            before.push(c.metrics.C3)
            after.push(item.metrics.C3)
          }
        }
        const a = stats(before),
          b = stats(after)
        pairs[id] = { base: a, candidate: b, passes: improvedByThirtyPercent(a, b) }
        if (!pairs[id].passes) failures.push(name + ' paired C3')
      }
      if (dist.passes === false) failures.push(name + ' ' + key)
    }
  }
  for (const v of versions)
    for (const kind of ['feedback', ...chats]) {
      const group = rows.filter((r) => r?.version === v && r.kind === kind && r.marks)
      if (v === 'base' && kind === 'feedback') continue
      const key = v + '/' + kind
      C6[key] = continuity(group)
      if (v === 'candidate' && !C6[key].passes) failures.push(key + ' C6')
      const {started, affected, unknown} = C6[key]
      if (started) C6[key].interval = [affected / started, (affected + unknown) / started]
      // The control is already conclusively over the threshold even if every
      // truncated delivery were gap-free. Keep its exact rate unknown and its
      // passes=false. Never apply this bound to the release candidate.
      const controlFailureProved = replicateChat && started - unknown >= min && 20 * affected >= started
      if (v === 'base' && (unknown || started < min) && !controlFailureProved)
        failures.push(key + ' incomplete C6 control')
    }
  const primary = {}
  if (replicateChat) for (const kind of chats) {
    const part = rows.filter(r => r?.version === 'candidate' && r.kind === kind && r.run <= each)
    const c4 = stats(part.filter(r => r.outcome === 'ok').map(r => r.marks.content - r.marks.submit))
    const c6 = continuity(part)
    primary[kind] = { c4, c6 }
    if (!(c4.n >= min && c4.p50 <= 3000 && c4.p95 <= 6000 && c6.passes)) failures.push(kind + ' first 36')
  }
  return {
    primary,
    passes: failures.length === 0,
    expected: cells.reduce((total,id) => total + 2*planned(id),0),
    received: rows.length,
    failures,
    groups,
    pairs,
    C6,
  }
}
function improvedByThirtyPercent(a, b) {
  return !!a && a.n >= min && b.n >= min && a.p50 > 0 && b.p50 <= a.p50 * 0.7 && b.p95 <= a.p95 * 0.7
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const hashes = [],
      rows = []
    const replicateChat = process.argv[2] === '--replicate-chat'
    for (const path of process.argv.slice(replicateChat ? 3 : 2)) {
      const data = readFileSync(path)
      hashes.push(createHash('sha256').update(data).digest('hex'))
      for (const line of data.toString('utf8').split(/\r?\n/)) if (line.trim()) rows.push(JSON.parse(line))
    }
    const result = audit(rows, replicateChat)
    console.log(JSON.stringify({ ...result, hashes }, null, 2))
    if (!result.passes) process.exitCode = 1
  } catch {
    console.error('Invalid input. Supply only complete anonymized warm JSONL.')
    process.exitCode = 2
  }
}
