// Close or resume the reviewed F6 meeting once. A paused review worker is
// independent of these actions; no answer or model turn is sent here.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_ASSESSMENT_MEETING_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
const stage = process.env.LAB_MEETING_STAGE, work = process.env.LAB_CLOSED_WORK_ID
const workRevision = Number(process.env.LAB_CLOSED_WORK_REVISION || 4)
const expectedMeeting = process.env.LAB_MEETING_ID
if (expectedMeeting) assert(/^[0-9a-f-]{36}$/.test(expectedMeeting))
assert(Number.isSafeInteger(workRevision) && workRevision > 0)
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && ['close', 'resume'].includes(stage))
assert(work && /^[0-9a-f-]{36}$/.test(work))
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
  id + (expectedMeeting ? '-meeting-' + expectedMeeting : '-meeting') + '-' + stage + '.json')
const verify = process.env.LAB_MEETING_VERIFY === '1'
assert(verify ? existsSync(marker) : !existsSync(marker), 'Действие уже запрошено. Проверьте состояние без повтора.')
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
    for (let n = 0; n < 60; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + path)
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(1000)
    }
    throw Error('Чтение требует сверки')
  }
  await page.goto(origin + '/?learning=1')
  if (['pilot-f9-import-check', 'pilot-f6-f1-ac02', 'pilot-transfer-f6'].includes(process.env.LAB_ACTOR)) {
    const actor = process.env.LAB_ACTOR
    const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
    assert.equal(login.status(), 200)
    await page.evaluate(a => sessionStorage.setItem('labWho', a), actor)
    await page.reload()
  } else {
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: profile, exact: true }).click()
  }
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  const meeting = await get('/mastery/meeting')
  const view = await get('/mastery')
  if (verify) {
    const expected = JSON.parse(readFileSync(marker, 'utf8'))
    assert.equal(meeting.status, stage === 'close' ? 'closed' : 'open')
    if (stage === 'close') {
      assert.equal(meeting.id, expected.meetingId)
      const review = await get('/meetings/' + meeting.id + '/review')
      assert(review.submissions.some(s => s.submissionId === work && s.workRevision === workRevision))
      assert.equal(review.status, 'queued')
      await page.getByRole('region', { name: 'Разбор встречи' }).getByRole('status').filter({ hasText: 'Ожидает разбора' }).first().waitFor()
    }
    assert.deepEqual(writes, [])
    console.log('Состояние встречи проверено без записи', { meeting: meeting.id, status: meeting.status, work })
  } else {
  if (expectedMeeting) assert.equal(meeting.id, expectedMeeting, 'Встреча изменилась')
  assert.equal(meeting.status, stage === 'close' ? 'open' : 'closed')
  if (stage === 'close') assert.equal(view.lastAction?.status, 'confirmed')
  else {
    const review = await get('/meetings/' + meeting.id + '/review')
    assert(review.submissions.some(s => s.submissionId === work && s.workRevision === workRevision))
    assert(['queued', 'processing', 'unknown', 'review', 'complete'].includes(review.status))
  }
  writeFileSync(marker, JSON.stringify({ meetingId: meeting.id, revision: meeting.revision, work }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/meeting/' + stage))
  await page.getByRole('button', { name: stage === 'close' ? 'Закрыть встречу' : 'Возобновить встречу' }).click()
  assert.equal((await response).status(), 200)
  let after
  for (let n = 0; n < 60; n++) {
    after = await get('/mastery/meeting')
    if (after.status === (stage === 'close' ? 'closed' : 'open')) break
    await page.waitForTimeout(1000)
  }
  assert.equal(after.status, stage === 'close' ? 'closed' : 'open')
  if (stage === 'close') {
    assert.equal(after.id, meeting.id)
    const review = await get('/meetings/' + meeting.id + '/review')
    assert(review.submissions.some(s => s.submissionId === work && s.workRevision === workRevision))
    if (process.env.LAB_REVIEW_WORKER_ACTIVE === '1') {
      assert(['queued', 'unknown', 'review', 'complete'].includes(review.status))
    } else {
      assert.equal(review.status, 'queued', 'Разбор должен ожидать остановленный обработчик')
      await page.getByRole('region', { name: 'Разбор встречи' }).getByRole('status').filter({ hasText: 'Ожидает разбора' }).first().waitFor()
    }
  } else assert.notEqual(after.id, meeting.id)
  assert.equal(writes.length, 1)
  assert(writes[0].endsWith('/mastery/meeting/' + stage))
  console.log('Встреча', stage, { id: after.id, status: after.status, work })
  }
} finally { await browser.close() }
