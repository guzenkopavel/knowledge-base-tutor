// Close or resume exactly one reviewed AppSec meeting through the browser.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_APPSEC_MEETING_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
const stage = process.env.LAB_MEETING_STAGE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && ['close', 'resume', 'read'].includes(stage))
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-meeting-' + stage + '.json')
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
  async function get(path) {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + path)
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const meeting = await get('/mastery/meeting')
  assert(meeting.id.startsWith('97d6f8a5'), 'Не та встреча')
  const view = await get('/mastery')
  assert.equal(view.lastAction?.status, 'confirmed')
  if (stage === 'read' || stage === 'resume') {
    assert.equal(meeting.status, 'closed')
    const review = await get('/meetings/' + meeting.id + '/review')
    assert(['complete', 'review'].includes(review.status), 'Разбор ещё не завершён')
    const submission = review.submissions.find(s => s.submissionId.startsWith('a3f29344'))
    assert(submission && submission.criteria.some(c => c.criterionId === 'retention'))
    const criterion = submission.criteria.find(c => c.criterionId === 'retention')
    assert(!['pending', 'training'].includes(criterion.status))
    const region = page.getByRole('region', { name: 'Разбор встречи' })
    await region.getByText(/Назвать владельца и способ проверки сохранности/).waitFor()
    console.log('Разбор retention', { status: criterion.status, decisionRevision: criterion.decisionRevision })
  } else assert.equal(meeting.status, 'open')
  if (stage !== 'read') {
    assert(!existsSync(marker), 'Операция уже запрошена')
    writeFileSync(marker, JSON.stringify({ meetingId: meeting.id, revision: meeting.revision }),
      { mode: 0o600, flag: 'wx' })
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/meeting/' + stage))
    await page.getByRole('button', { name: stage === 'close' ? 'Закрыть встречу' : 'Возобновить встречу' }).click()
    assert.equal((await response).status(), 200)
    const target = stage === 'close' ? 'closed' : 'open'
    let after
    for (let i = 0; i < 30; i++) {
      after = await get('/mastery/meeting')
      if (after.status === target) break
      await page.waitForTimeout(1000)
    }
    assert.equal(after.status, target)
    if (stage === 'close') assert.equal(after.id, meeting.id)
    else assert.notEqual(after.id, meeting.id)
    assert.equal(writes.filter(p => p.endsWith('/mastery/meeting/' + stage)).length, 1)
    assert.equal(writes.length, 1)
    console.log('Встреча', stage, { status: after.status, id: after.id })
  } else assert.deepEqual(writes, [])
} finally { await browser.close() }
