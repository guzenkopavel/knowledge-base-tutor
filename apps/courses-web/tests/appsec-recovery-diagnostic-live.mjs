// One diagnostic request after the completed AppSec retention work.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_APPSEC_RECOVERY_LIVE, '1')
const id = '26211ca2-02f5-4a07-903a-d2e2c767bba1'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-recovery-diagnostic.json')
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
      try {
        const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
        if (r.status() === 200) return r.json()
        assert([409, 503].includes(r.status()))
      } catch (e) { if (!String(e).includes('ECONNREFUSED') && !String(e).includes('Timeout')) throw e }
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
  assert.equal(before.version, 6)
  assert(before.canStartDiagnostic && !before.questionId && !before.presentations.length)
  assert.equal(before.lastAction?.purpose, 'answer')
  assert.equal(before.lastAction?.status, 'confirmed')
  writeFileSync(marker, JSON.stringify({ version: before.version, generation: before.generation }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Начать диагностику' }).click()
  assert.equal((await response).status(), 200)
  console.log('Одна диагностика А-17 принята.')
  let view
  for (let n = 0; n < 100; n++) {
    view = await read()
    if (view.questionId || ['rejected', 'review', 'confirmed'].includes(view.lastAction?.status)) break
    await page.waitForTimeout(3000)
  }
  assert.deepEqual(turns, ['diagnostic'])
  console.log('Результат А-17', { version: view.version, status: view.status, lastAction: view.lastAction,
    questionId: view.questionId, prompt: view.prompt, criteria: view.assessmentCriteria,
    presentations: view.presentations?.map(p => ({ source: p.public.source.id, status: p.status })) })
} finally { await browser.close() }
