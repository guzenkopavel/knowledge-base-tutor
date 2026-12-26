// Explicitly revise the distance field of one reviewed motion assessment.
// A recorded attempt prevents resubmission if the browser loses the receipt.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
assert.equal(process.env.LAB_DRAFT_REVISION, '1')
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-distance-edit.json')
assert(!existsSync(marker), 'Попытка уже зафиксирована. Проверьте черновик без повторной записи.')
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
  async function state() {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await state()
  assert(before.questionId && before.draft?.revision === 1)
  assert.equal(before.draft.criterionAnswers.stop, '1–2 с')
  assert.equal(before.draft.criterionAnswers.distance, 'За 3 с тело прошло 3 м. Единица пути — метр.')
  assert.equal(before.draft.origins['criterion:stop']?.source, 'edited_transcript')
  const field = page.getByRole('textbox', { name: 'Назвать путь и единицы измерения.' })
  assert.equal(await field.inputValue(), before.draft.criterionAnswers.distance)
  await field.fill('3 м')
  writeFileSync(marker, JSON.stringify({ questionId: before.questionId, revision: before.draft.revision }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/draft'))
  await page.getByRole('button', { name: 'Сохранить черновик' }).click()
  assert.equal((await response).status(), 200)
  await page.getByText('Черновик сохранён.').waitFor()
  await page.reload()
  await page.locator('article.lc-mastery').waitFor()
  const after = await state()
  assert.equal(after.questionId, before.questionId)
  assert.equal(after.draft.revision, before.draft.revision + 1)
  assert.equal(after.draft.criterionAnswers.distance, '3 м')
  assert.equal(after.draft.criterionAnswers.stop, before.draft.criterionAnswers.stop)
  assert.deepEqual(after.draft.origins['criterion:stop'], before.draft.origins['criterion:stop'])
  assert.equal(await field.inputValue(), '3 м')
  assert.equal(writes.length, 1)
  assert(writes[0].endsWith('/mastery/draft'))
  console.log('Правка пути сохранена', { revision: after.draft.revision, voiceOriginPreserved: true })
} finally { await browser.close() }
