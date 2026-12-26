// Explicitly convert only the introductory start-ruler work to practice,
// then ask for clarification. Never submit the work.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_INTRO_HELP_LIVE, '1')
const id = '78bfd23a-9c14-4417-9c7a-2dddef30a91b'
const origin = 'http://127.0.0.1:19550'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-intro-help.json')
assert(!existsSync(marker), 'Действия уже запрашивались. Повтор запрещён.')
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(90000)
  const turns = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
      turns.push(r.postDataJSON()?.purpose)
  })
  async function read() {
    for (let n = 0; n < 60; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(1000)
    }
    throw Error('Не удалось сверить занятие')
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: 'Проверка самостоятельной F1', exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await read()
  assert(before.questionId && before.trainingConsent?.status === 'available')
  assert.equal(before.presentations?.length, 1)
  assert.equal(before.presentations[0].public.source.id, 'learning-demo:start-ruler')
  assert.equal(before.canAskHelp, false)
  writeFileSync(marker, JSON.stringify({ generation: before.generation, questionId: before.questionId,
    version: before.version }), { mode: 0o600, flag: 'wx' })
  await page.getByRole('button', { name: 'Согласиться на практику' }).click()
  let accepted
  for (let n = 0; n < 60; n++) {
    accepted = await read()
    if (accepted.trainingConsent?.status === 'accepted' && accepted.canAskHelp) break
    await page.waitForTimeout(1000)
  }
  assert.equal(accepted.trainingConsent?.status, 'accepted')
  assert.equal(accepted.canAskHelp, true)
  assert.equal(accepted.questionId, before.questionId)
  assert.deepEqual(accepted.draft, before.draft)
  await page.getByText('Задать вопрос преподавателю').click()
  await page.getByLabel('Ваш вопрос', { exact: true }).fill(
    'В задании вопрос о пути за время остановки. Уточните, пожалуйста, за какой промежуток нужно назвать путь, без решения и подсказки.')
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Спросить преподавателя' }).click()
  const r = await response
  assert.equal(r.request().postDataJSON()?.purpose, 'help')
  assert.equal(r.status(), 200, 'Уточнение не принято. Повтор запрещён.')
  let after
  for (let n = 0; n < 180; n++) {
    after = await read()
    if (after.lastAction?.kind === 'help' && ['confirmed', 'rejected', 'review'].includes(after.lastAction.status)) break
    await page.waitForTimeout(1000)
  }
  assert.equal(after.questionId, before.questionId)
  assert.equal(after.generation, before.generation)
  assert.deepEqual(after.draft, before.draft)
  assert.deepEqual(turns, ['help'])
  console.log('Практика и уточнение', { consent: after.trainingConsent?.status,
    lastAction: after.lastAction, questionPreserved: true, submitted: false })
} finally { await browser.close() }
