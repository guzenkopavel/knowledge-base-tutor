// One manual selection and saved answer on a fresh, independent F2 card.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_F2_WORK_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_PROFILE
const version = process.env.LAB_EXPECT_VERSION
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && version)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-f2-work.json')
const resume = process.env.LAB_F2_RESUME === '1'
assert(resume ? existsSync(marker) : !existsSync(marker), 'Сверьте исходную работу без повторной записи.')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext({ viewport: { width: 1100, height: 850 } })
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && /\/mastery\/(draft|turn)$/.test(new URL(r.url()).pathname))
      writes.push(new URL(r.url()).pathname.split('/').at(-1))
  })
  async function read() {
    for (let n = 0; n < 60; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(1000)
    }
    throw Error('Проверка состояния недоступна')
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await read(), p = before.presentations.find(p => p.public.source.id === 'learning-demo:F2-ruler')
  assert.equal(String(before.version), version)
  assert(before.questionId && p?.public.mode === 'assessment' && !before.draft?.revision)
  assert.deepEqual(p.public.data.t, [0, 1, 3, 5]); assert.deepEqual(p.public.data.x, [5, 2, 2, 6])
  assert.deepEqual(p.control.teacherMarks, [])
  if (resume) {
    const saved = JSON.parse(readFileSync(marker, 'utf8'))
    assert.equal(before.questionId, saved.questionId); assert.equal(p.id, saved.presentationId)
    assert.deepEqual(p.control.selection?.interval, [1, 3])
  } else assert.equal(p.control.selection, null)
  assert.deepEqual(before.assessmentCriteria.map(c => c.id).sort(), ['distance', 'stop'])
  if (!resume) writeFileSync(marker, JSON.stringify({ questionId: before.questionId, presentationId: p.id, version: before.version }),
      { mode: 0o600, flag: 'wx' })
  await page.locator('[data-visible-part="ruler"]').scrollIntoViewIfNeeded()
  if (!resume) {
    if (p.control.controller === 'teacher') await page.getByRole('button', { name: 'Взять управление' }).click()
    await page.getByLabel('Начало, с').fill('1'); await page.getByLabel('Конец, с').fill('3')
    await page.getByRole('button', { name: 'Отметить интервал' }).click()
  }
  await page.locator('[data-visible-part="selection:ruler"]').scrollIntoViewIfNeeded()
  await page.getByLabel('Часть работы').selectOption('criterion:stop')
  const transfer = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/draft'))
  await page.getByRole('button', { name: 'Добавить выбранное в черновик' }).click()
  assert.equal((await transfer).status(), 200)
  await page.getByText('Выбор добавлен в черновик.', { exact: false }).waitFor()
  await page.getByRole('textbox', { name: before.assessmentCriteria.find(c => c.id === 'distance').title }).last().fill('7 м')
  const save = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/draft'))
  await page.getByRole('button', { name: 'Сохранить черновик' }).click()
  assert.equal((await save).status(), 200)
  await page.getByText('Черновик сохранён.').waitFor()
  await page.reload()
  const after = await read()
  assert.equal(after.questionId, before.questionId)
  assert.equal(after.draft.transfers.length, 1)
  assert.equal(after.draft.transfers[0].presentationId, p.id)
  assert.equal(after.draft.transfers[0].partId, 'criterion:stop')
  assert.equal(after.draft.transfers[0].label, 'Интервал 1–3 с')
  assert.equal(after.draft.criterionAnswers.distance, '7 м')
  assert.deepEqual(writes, ['draft', 'draft'])
  console.log('F2 черновик восстановлен', { revision: after.draft.revision, transfer: after.draft.transfers[0].label })
} finally { await browser.close() }
