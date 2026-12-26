// Close one confirmed introductory assessment and inspect its immutable review.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_INTRO_MEETING_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-intro-close.json')
const verify = process.env.LAB_VERIFY_ONLY === '1'
assert(verify ? existsSync(marker) : !existsSync(marker), 'Проверьте ранее запрошенное закрытие без повтора')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  async function read(path) {
    for (let n = 0; n < 120; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + path, { timeout: 120000 })
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(2000)
    }
    throw Error('Чтение требует сверки')
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  if (!verify) {
    let view
    for (let n = 0; n < 180; n++) {
      view = await read('/mastery')
      if (view.lastAction?.kind === 'turn' && view.lastAction.status === 'confirmed') break
      assert(!['rejected', 'review'].includes(view.lastAction?.status), 'Сдача требует сверки')
      await page.waitForTimeout(3000)
    }
    assert.equal(view.lastAction?.status, 'confirmed')
    const meeting = await read('/mastery/meeting')
    assert.equal(meeting.status, 'open')
    writeFileSync(marker, JSON.stringify({ meetingId: meeting.id, revision: meeting.revision,
      generation: view.generation }), { mode: 0o600, flag: 'wx' })
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/meeting/close'))
    await page.getByRole('button', { name: 'Закрыть встречу' }).click()
    assert.equal((await response).status(), 200)
    assert.equal(writes.length, 1)
  } else assert.deepEqual(writes, [])
  const expected = JSON.parse(readFileSync(marker, 'utf8'))
  let meeting
  for (let n = 0; n < 60; n++) {
    meeting = await read('/mastery/meeting')
    if (meeting.status === 'closed') break
    await page.waitForTimeout(2000)
  }
  assert.equal(meeting.status, 'closed')
  assert.equal(meeting.id, expected.meetingId)
  let review
  for (let n = 0; n < 180; n++) {
    review = await read('/meetings/' + meeting.id + '/review')
    if (['complete', 'review', 'unknown'].includes(review.status)) break
    await page.waitForTimeout(3000)
  }
  assert(review.submissions.length > 0)
  console.log('Разбор встречи', JSON.stringify({ meeting: meeting.id, status: review.status,
    submissions: review.submissions.map(s => ({ id: s.submissionId, revision: s.workRevision,
      criteria: s.criteria.map(c => ({ id: c.criterionId, status: c.status, reason: c.reason })) })) }))
} finally { await browser.close() }
