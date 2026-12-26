// Read the current lesson and its visible next action. Never starts a turn.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  const turns = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn')) turns.push(r.url())
  })
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
  assert.equal(r.status(), 200)
  const v = await r.json()
  let transferIndex
  if (process.env.LAB_SHOW_TRANSFERS === '1') {
    const t = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery/transfers')
    assert.equal(t.status(), 200)
    transferIndex = await t.json()
  }
  if (v.canStartDiagnostic) await page.getByRole('button', { name: 'Начать диагностику' }).waitFor()
  if (v.canAnswerText) await page.getByRole('button', { name: 'Отправить предметный ответ' }).waitFor()
  console.log(JSON.stringify({ version: v.version, status: v.status, canStartDiagnostic: v.canStartDiagnostic,
    canAnswerText: v.canAnswerText, question: !!v.questionId, prompt: v.prompt,
    lastAction: v.lastAction, turns: turns.length,
    ...(process.env.LAB_SHOW_CONSENT === '1' ? { trainingConsent: v.trainingConsent } : {}),
    ...(process.env.LAB_SHOW_MESSAGES === '1' ? { messages: v.messages } : {}),
    ...(process.env.LAB_SHOW_PUBLIC === '1' ? {
      criteria: v.assessmentCriteria, presentations: v.presentations?.map(p => ({
        template: p.public.template, data: p.public.data, status: p.status, shownParts: p.shownParts,
      })),
    } : {}),
    ...(process.env.LAB_SHOW_DRAFT === '1' ? { draft: v.draft } : {}),
    ...(transferIndex ? { transferIndex } : {}),
  }))
  assert.deepEqual(turns, [])
  await context.close()
} finally { await browser.close() }
