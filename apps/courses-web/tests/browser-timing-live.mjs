// Read-only Chrome timings. Optional single authorized TTS replay.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_TIMING_LIVE, '1')
const actor = process.env.LAB_TIMING_ACTOR || 'pilot-f9-import-check'
assert(['pilot-f9-import-check', 'pilot-f6-f1-recheck', 'pilot-f9-ac03'].includes(actor))
const id = process.env.LAB_TIMING_ENROLLMENT
assert(/^[0-9a-f-]{36}$/.test(id || ''))
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  context.setDefaultTimeout(240000)
  const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  const page = await context.newPage()
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  const start = performance.now()
  await page.goto(origin + '/?learning=1')
  await page.evaluate(a => sessionStorage.setItem('labWho', a), actor)
  await page.reload()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  const catalogMs = Math.round(performance.now() - start)
  const reads = await page.evaluate(async id => {
    const rows = []
    for (const path of ['/progress', '/enrollments/' + id + '/mastery']) {
      const t = performance.now()
      const r = await fetch('/v2/courses' + path)
      await r.json()
      rows.push({ path: path.replace(/[a-f0-9-]{36}/g, ':id'), status: r.status,
        ms: Math.round(performance.now() - t) })
    }
    return rows
  }, id)
  assert(reads.every(r => r.status === 200))
  assert.deepEqual(writes, [])
  console.log('Chrome', { catalogMs, reads })
  if (process.env.LAB_TIMING_TTS === '1') {
    const base = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-timed-replay.json')
    const retry = process.env.LAB_TIMING_REPLAY_AFTER_OPEN_TIMEOUT === '1'
    if (retry) assert(existsSync(base), 'The original failed open must be reconciled first.')
    const full = process.env.LAB_TIMING_FULL_REPLAY === '1'
    const optimized = process.env.LAB_TIMING_RUN === 'library-optimized'
    if (optimized) {
      assert(!retry && !full, 'Choose one replay mode')
      const baseline = process.env.LAB_TIMING_BASELINE || id
      assert(/^[0-9a-f-]{36}$/.test(baseline))
      assert(existsSync(join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
        baseline + '-timed-replay.json.full')), 'The original full playback must be reconciled first.')
    }
    if (full) assert(existsSync(base + '.after-open-timeout'), 'The partial replay must be reconciled first.')
    const marker = optimized ? base + '.library-optimized' : full ? base + '.full' : retry ? base + '.after-open-timeout' : base
    assert(!existsSync(marker), 'Replay already attempted; inspect the existing result.')
    const events = []
    const segments = new Map()
    const received = new Map()
    const cursors = []
    let clickAt
    page.on('websocket', ws => {
      ws.on('framereceived', frame => {
        if (typeof frame.payload !== 'string') {
          if (clickAt && !events.some(e => e.type === 'pcm'))
            events.push({ type: 'pcm', ms: Math.round(performance.now() - clickAt) })
          return
        }
        try {
          const m = JSON.parse(frame.payload)
          if (clickAt && m.type === 'course.v2.audio') {
            const samples = Buffer.from(m.pcm, 'base64').length / 2
            received.set(m.segment, (received.get(m.segment) || 0) + samples)
            if (!events.some(e => e.type === 'audio')) events.push({ type: 'audio', ms: Math.round(performance.now() - clickAt) })
          }
          if (clickAt && ['course.v2.audioEnd', 'course.v2.error'].includes(m.type))
            events.push({ type: m.type, ms: Math.round(performance.now() - clickAt) })
        } catch { /* non-JSON frame */ }
      })
      ws.on('framesent', frame => {
        if (typeof frame.payload !== 'string' || !clickAt) return
        try {
          const m = JSON.parse(frame.payload)
          if (m.type === 'course.v2.played' && m.playedSamples > 0) {
            segments.set(m.segment, Math.max(segments.get(m.segment) || 0, m.playedSamples))
            const ms = Math.round(performance.now() - clickAt)
            cursors.push({ segment: m.segment, samples: m.playedSamples, ms })
            events.push({ type: 'played', ms })
          }
        } catch { /* non-JSON frame */ }
      })
    })
    await page.goto(origin + '/?learning=1&enrollment=' + id)
    await page.locator('article.lc-mastery').waitFor()
    const fragment = Number(process.env.LAB_TIMING_FRAGMENT || 1)
    assert(Number.isInteger(fragment) && fragment >= 1 && fragment <= 100)
    await page.getByText('Голос и озвучивание').click({ timeout: 15000 })
    const speak = page.getByRole('button', { name: new RegExp('^Озвучить фрагмент ' + fragment + ' ·') })
    await speak.waitFor({ timeout: 15000 })
    writeFileSync(marker, JSON.stringify({ id }), { mode: 0o600, flag: 'wx' })
    clickAt = performance.now()
    await speak.click()
    for (let i = 0; i < 480; i++) {
      if (events.some(e => e.type === 'course.v2.error')) break
      if (events.some(e => e.type === 'course.v2.audioEnd') && events.some(e => e.type === 'played') &&
          !await page.getByRole('button', { name: 'Остановить озвучивание' }).count()) break
      await page.waitForTimeout(1000)
    }
    const played = events.filter(e => e.type === 'played')
    const pcmSeconds = [...segments.values()].reduce((a, b) => a + b, 0) / 24000
    const endMs = events.find(e => e.type === 'course.v2.audioEnd')?.ms
    const completeSegments = received.size > 0 && [...received].every(([index, samples]) => segments.get(index) === samples)
    const indices = [...received.keys()].sort((a, b) => a - b)
    const contiguous = indices.every((index, i) => index === i)
    const longCursorGaps = cursors.slice(1).filter((cursor, i) => cursor.ms - cursors[i].ms > 1500).length
    const completedMs = Math.round(performance.now() - clickAt)
    console.log('Воспроизведение', { acknowledgements: played.length,
      firstAudioMs: events.find(e => e.type === 'audio')?.ms,
      firstPlayedMs: played[0]?.ms, lastPlayedMs: played.at(-1)?.ms, completedMs,
      endMs, pcmSeconds, segments: received.size, completeSegments, contiguous, longCursorGaps,
      nonPcmFraction: completedMs ? 1 - pcmSeconds / (completedMs / 1000) : null,
      error: events.find(e => e.type === 'course.v2.error')?.ms })
    assert(events.some(e => e.type === 'course.v2.audioEnd') && events.some(e => e.type === 'played') &&
      !events.some(e => e.type === 'course.v2.error') &&
      !await page.getByRole('button', { name: 'Остановить озвучивание' }).count())
    if (optimized) assert(completeSegments && contiguous, 'Not every PCM segment was acknowledged in full')
    assert(!writes.some(p => p.endsWith('/mastery/turn') || p.endsWith('/mastery/draft')))
  }
} finally { await browser.close() }
