// One explicit request to move to the independent privacy task.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_APPSEC_PRIVACY_LIVE, '1')
const id = '26211ca2-02f5-4a07-903a-d2e2c767bba1'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-privacy-request.json')
assert(!existsSync(marker), 'Запрос уже отправлялся. Повтор запрещён.')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const turns = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
      turns.push(r.postDataJSON()?.purpose)
  })
  async function read() {
    for (let n = 0; n < 60; n++) {
      try {
        const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
        if (r.status() === 200) return r.json()
        assert([409, 503].includes(r.status()))
      } catch (e) { if (!/ECONNREFUSED|Timeout/.test(String(e))) throw e }
      await page.waitForTimeout(2000)
    }
    throw Error('Чтение недоступно')
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: 'Проверка голосового маршрута А-17', exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await read()
  assert.equal(before.version, 7)
  assert.equal(before.lastAction?.status, 'confirmed')
  assert(!before.questionId && !before.presentations.length)
  const field = page.getByLabel(before.canAnswerText ? 'Текст для преподавателя' : 'Ваш ответ')
  await field.fill('Хочу перейти к самостоятельной задаче о приватности (privacy). ' +
    'Откройте задачу о видимости превью Анны после входа Бориса на общем устройстве. ' +
    'Дайте мне решить её самостоятельно, без ответа и подсказок.')
  writeFileSync(marker, JSON.stringify({ version: before.version, generation: before.generation }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: before.canAnswerText ? 'Отправить сообщение' : 'Отправить', exact: true }).click()
  assert.equal((await response).status(), 200)
  console.log('Один запрос privacy принят.')
  let after
  for (let n = 0; n < 120; n++) {
    after = await read()
    if (after.version > before.version && ['confirmed', 'rejected', 'review'].includes(after.lastAction?.status)) break
    await page.waitForTimeout(3000)
  }
  assert.equal(turns.length, 1)
  console.log('Результат privacy', { version: after.version, status: after.status, lastAction: after.lastAction,
    questionId: after.questionId, prompt: after.prompt, criteria: after.assessmentCriteria,
    presentations: after.presentations.map(p => ({ source: p.public.source.id, status: p.status })) })
} finally { await browser.close() }
