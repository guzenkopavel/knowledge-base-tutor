// One newly authorized submission after a proven pre-dispatch rejection.
// This script never retries a POST or treats an unknown outcome as a refusal.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync, existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_ASSESSMENT_RETRY_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
const previous = JSON.parse(readFileSync(join(dir, id + '-submission.json'), 'utf8'))
const afterConflict = process.env.LAB_RETRY_AFTER_HTTP_CONFLICT === '1'
if (afterConflict) assert(existsSync(join(dir, id + '-submission-after-reconciliation.json')),
  'Нет контрольной записи предыдущего запроса')
const marker = join(dir, id + (afterConflict
  ? '-submission-after-http-conflict.json' : '-submission-after-reconciliation.json'))
assert(!existsSync(marker), 'Новая попытка уже запрошена. Только сверка.')
const recovery = JSON.parse(readFileSync(join(dir, id + '-restore-presentation.json'), 'utf8'))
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
  const v = await get('/mastery')
  assert.equal(v.lastAction?.status, 'rejected')
  assert.equal(v.lastAction?.reason, 'not_started')
  assert.equal(v.generation, previous.generation)
  assert.equal(v.questionId, previous.questionId)
  assert.equal(v.draft?.revision, previous.draftRevision + 1)
  assert.equal(v.draft.criterionAnswers.stop, '1–2 с')
  assert.equal(v.draft.criterionAnswers.distance, '3 м')
  assert.equal(v.draft.origins['criterion:stop']?.source, 'edited_transcript')
  assert(v.draft.origins['criterion:stop']?.transcriptId)
  assert.equal(v.questionId, recovery.questionId)
  assert.equal(v.draft.revision, recovery.revision)
  assert.equal(v.generation, recovery.generation)
  assert.equal(v.version, 6)
  const transfers = await get('/mastery/transfers')
  assert(transfers.transfers.some(t => t.id === 'e661cd32-59f0-42dc-9ef3-8ea4b47978f4' &&
    t.status === 'switched' && t.target === 'portable' && t.report?.verified && t.generation === v.generation))
  assert(v.presentations.some(p => p.id === '8e792bb3-126d-48fe-9231-85cb5cd313e1' &&
    p.status === 'shown' && p.shownParts.includes('ruler')))
  const baseline = JSON.parse(readFileSync(join(dir, id + '.json'), 'utf8')).forward
  const submissions = []
  for (const meeting of (await get('/meetings')).meetingIds) {
    for (const s of (await get('/meetings/' + meeting + '/review')).submissions)
      submissions.push([meeting, s.submissionId, s.attemptId, s.workRevision])
  }
  submissions.sort((a,b) => JSON.stringify(a).localeCompare(JSON.stringify(b)))
  assert.deepEqual(submissions, baseline.submissions)
  writeFileSync(marker, JSON.stringify({ questionId: v.questionId, generation: v.generation,
    draftRevision: v.draft.revision, submissions }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Отправить', exact: true }).click()
  const r = await response
  if (r.status() !== 200) throw Error('Сдача не принята HTTP ' + r.status() + '. Повтор запрещён.')
  const body = r.request().postDataJSON()
  assert.equal(body.purpose, 'answer')
  assert.equal(body.useDraft, true)
  assert.equal(body.baseRevision, v.draft.revision)
  assert.deepEqual(writes.length, 1)
  console.log('Новая сдача после подтверждённого отказа', (await r.json()).state,
    'черновик', v.draft.revision)
} finally { await browser.close() }
