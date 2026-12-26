// Read-only recovery check after an attempted submission. Never retries.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-submission.json')
const attempted = JSON.parse(readFileSync(marker, 'utf8'))
const baseline = JSON.parse(readFileSync(join(homedir(),
  '.local/share/persea-learning-lab/demo/transfer-checks', id + '.json'), 'utf8')).forward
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
  for (let n = 0; n < 2; n++) {
    const v = await get('/mastery')
    assert.equal(v.lastAction?.status, 'rejected')
    assert.equal(v.lastAction?.reason, 'not_started')
    assert.equal(v.generation, attempted.generation)
    assert.equal(v.questionId, attempted.questionId)
    // A rejected submission may create a new preserved draft revision.
    assert.equal(v.draft?.revision, attempted.draftRevision + 1)
    assert.equal(v.draft.criterionAnswers.stop, '1–2 с')
    assert.equal(v.draft.criterionAnswers.distance, '3 м')
    assert.equal(v.draft.origins['criterion:stop']?.source, 'edited_transcript')
    const rows = []
    for (const meeting of (await get('/meetings')).meetingIds) {
      for (const s of (await get('/meetings/' + meeting + '/review')).submissions)
        rows.push([meeting, s.submissionId, s.attemptId, s.workRevision])
    }
    rows.sort((a,b) => JSON.stringify(a).localeCompare(JSON.stringify(b)))
    assert.deepEqual(rows, baseline.submissions)
    if (!n) { await page.reload(); await page.locator('article.lc-mastery').waitFor() }
  }
  assert.deepEqual(writes, [])
  console.log('Отказ и черновик восстановлены после reload', { generation: attempted.generation,
    submittedDraftRevision: attempted.draftRevision, submissionsUnchanged: true })
} finally { await browser.close() }
