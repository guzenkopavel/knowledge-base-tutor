// One explicit T-022 diagnostic on the existing synthetic AppSec enrollment.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_APPSEC_T022_LIVE, '1')
const id = '26211ca2-02f5-4a07-903a-d2e2c767bba1'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-t022-diagnostic-v11.json')
assert(!existsSync(marker), 'Диагностика уже запрашивалась. Повтор запрещён.')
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
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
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
  assert.equal(before.version, 10)
  assert.equal(before.lastAction?.reason, 'native_failed_unchanged')
  assert(before.canStartDiagnostic && !before.questionId && !before.presentations.length)
  await page.getByLabel('Тема диагностики (необязательно)').fill(
    'Хочу самостоятельно проверить условия доступа к превью уведомлений на общем устройстве. ' +
    'Дайте мне задачу о том, что может увидеть второй пользователь, без ответа и подсказок.')
  writeFileSync(marker, JSON.stringify({ version: before.version, generation: before.generation }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Начать диагностику' }).click()
  assert.equal((await response).status(), 200)
  console.log('Одна диагностика А-17 принята.')
  let after
  for (let n = 0; n < 120; n++) {
    after = await read()
    if (after.lastAction?.purpose === 'diagnostic' && ['rejected', 'review'].includes(after.lastAction.status)) break
    if (after.version > before.version && after.lastAction?.purpose === 'diagnostic' &&
      after.lastAction.status === 'confirmed') break
    await page.waitForTimeout(3000)
  }
  assert.deepEqual(turns, ['diagnostic'])
  console.log('Результат А-17', { version: after.version, status: after.status, lastAction: after.lastAction,
    questionId: after.questionId, criteria: after.assessmentCriteria?.map(c => c.id),
    presentations: after.presentations.map(p => ({ source: p.public.source.id, status: p.status })) })
} finally { await browser.close() }
