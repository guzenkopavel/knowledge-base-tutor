// Inspect available problem-report and clarification controls. Never sends a turn.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
  const page = await context.newPage()
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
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
  assert(v.questionId)
  await page.getByText('Сообщить об ошибке объяснения').click()
  const target = page.getByLabel('Объяснение', { exact: true })
  await target.waitFor({ timeout: 60000 })
  const targets = await target.locator('option').allTextContents()
  await page.getByText('Задать вопрос преподавателю').click()
  if (v.canAskHelp === true) {
    await page.getByLabel('Ваш вопрос', { exact: true }).waitFor()
    assert(await page.getByRole('button', { name: 'Спросить преподавателя' }).isDisabled())
  } else {
    await page.getByText(/Вопрос недоступен во время самостоятельной работы/).waitFor()
    assert.equal(await page.getByRole('button', { name: 'Спросить преподавателя' }).count(), 0)
  }
  assert(!writes.some(p => /\/mastery\/(turn|draft)$|\/explanation-reports$/.test(p)))
  console.log('Доступные действия', { version: v.version, question: v.prompt,
    reportTargets: targets, helpAvailable: v.canAskHelp === true, submitted: false,
    automaticReceipts: writes.filter(p => p.endsWith('/observe')).length })
} finally { await browser.close() }
