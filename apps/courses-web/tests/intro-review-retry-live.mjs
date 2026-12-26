// Explicitly retry one immutable review, never the learner's submission.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_REVIEW_RETRY_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_PROFILE
const meeting = process.env.LAB_MEETING_ID, submission = process.env.LAB_SUBMISSION_ID
assert([id, meeting, submission].every(x => x && /^[0-9a-f-]{36}$/.test(x)) && profile)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', submission + '-review-retry.json')
assert(!existsSync(marker), 'Повторный запрос разбора уже выполнялся. Сверьте состояние.')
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
  async function review() {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id +
      '/meetings/' + meeting + '/review', { timeout: 120000 })
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  const before = await review()
  const work = before.submissions.find(s => s.submissionId === submission)
  assert(work?.canRetry && work.status === 'review')
  const button = page.getByRole('button', { name: 'Повторить разбор работы' })
  await button.waitFor()
  writeFileSync(marker, JSON.stringify({ meeting, submission, revision: before.revision, workRevision: work.workRevision }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/review/retry'))
  await button.click()
  const r = await response
  assert.equal(r.status(), 200, 'Исход требует сверки. Повтор запрещён.')
  assert.equal(r.request().postDataJSON().submissionId, submission)
  const receipt = await r.json()
  assert.equal(receipt.state, 'confirmed')
  assert.equal(receipt.resourceId, submission)
  for (let n = 0; n < 180; n++) {
    const current = await review()
    const item = current.submissions.find(s => s.submissionId === submission)
    assert.equal(item?.workRevision, work.workRevision)
    if (['complete', 'review', 'unknown'].includes(item.status)) {
      console.log('Повторный разбор', JSON.stringify({ status: item.status,
        criteria: item.criteria.map(c => ({ id: c.criterionId, status: c.status, reason: c.reason })) }))
      break
    }
    await page.waitForTimeout(3000)
  }
  assert.equal(writes.length, 1)
} finally { await browser.close() }
