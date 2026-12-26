// Resolve the reported explanation as the assigned reviewer, then read as learner.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_INTRO_RESOLVE_LIVE, '1')
const id = '78bfd23a-9c14-4417-9c7a-2dddef30a91b'
const message = '37b5f59e-80f7-598c-8ea4-b8e24f4436a2'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-intro-resolve.json')
const verify = process.env.LAB_INTRO_RESOLVE_VERIFY === '1'
assert(verify ? existsSync(marker) : !existsSync(marker), 'Решение уже отправлялось. Повтор запрещён.')
const correction = 'Остановка с 1 по 2 с, так как координата равна 3 м на всём интервале. ' +
  'За остановку путь 0 м, за всё движение 2 + 0 + 1 = 3 м. ' +
  'В общем случае нужно складывать модули изменений координаты.'
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  if (!verify) {
  const reviewer = await browser.newContext()
  const page = await reviewer.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверяющий', { exact: true }).click()
  await page.getByRole('button', { name: 'Вера', exact: true }).click()
  const article = page.locator('article').filter({ hasText: 'В объяснении остановкой назван весь интервал 0–3 с' })
  await article.waitFor()
  await article.getByLabel('Исправленный текст').fill(correction)
  await article.getByLabel('Основание решения').fill('Границы остановки сверены по постоянной координате на линейке.')
  writeFileSync(marker, JSON.stringify({ message }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.includes('/explanation-reviews/'))
  await article.getByRole('button', { name: 'Сохранить решение' }).click()
  assert.equal((await response).status(), 200)
  assert.equal(writes.length, 1)
  }
  const learner = await browser.newContext()
  const lp = await learner.newPage()
  lp.setDefaultTimeout(120000)
  await lp.goto(origin + '/?learning=1')
  await lp.getByText('Проверка замысла').click()
  await lp.getByRole('button', { name: 'Проверка самостоятельной F1', exact: true }).click()
  await lp.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await lp.goto(origin + '/?learning=1&enrollment=' + id)
  await lp.locator('article.lc-mastery').waitFor()
  await lp.getByText('Сообщить об ошибке объяснения').click()
  await lp.getByText('Исправление для вас · ' + correction).waitFor()
  const view = await (await learner.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery',
    { timeout: 120000 })).json()
  assert(!view.messages.some(m => m.id === message), 'Ошибочное объяснение не отозвано')
  assert(view.messages.some(m => m.text.includes('В каких единицах измеряется путь?')),
    'Текущий вопрос потерян')
  const records = await (await learner.request.get(origin + '/v2/courses/records', { timeout: 120000 })).json()
  const practice = records.items.filter(item => item.enrollmentId === id)
  assert(practice.length && practice.every(item => item.decisions.every(d => d.level === 'unobserved')),
    'Практика не должна создавать самостоятельный зачёт')
  console.log('Исправление показано ученику, текущий вопрос сохранён, критерии практики не подтверждены.')
} finally { await browser.close() }
