// Send one explicit readiness message to a checked, existing synthetic lesson.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_READINESS_MESSAGE_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_PROFILE
const version = process.env.LAB_EXPECT_VERSION, prompt = process.env.LAB_EXPECT_PROMPT
const message = process.env.LAB_READINESS_MESSAGE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && version && prompt && message)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-readiness-' + version + '.json')
assert(!existsSync(marker), 'Сообщение уже запрашивалось. Повтор запрещён.')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext(), page = await context.newPage()
  page.setDefaultTimeout(120000)
  async function read() {
    for (let n = 0; n < 60; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(2000)
    }
    throw Error('Состояние требует сверки')
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await read()
  assert.equal(String(before.version), version)
  assert.equal(before.prompt, prompt)
  assert(before.canAnswerText && !before.questionId && before.lastAction?.status === 'confirmed')
  assert(['ready', 'waiting_input'].includes(before.status))
  await page.getByLabel('Текст для преподавателя').fill(message)
  writeFileSync(marker, JSON.stringify({ version: before.version, generation: before.generation }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Отправить сообщение', exact: true }).click()
  const r = await response
  assert.equal(r.status(), 200)
  assert.equal(r.request().postDataJSON().purpose, 'message')
  console.log('Сообщение принято. Ожидаем результат без повторной отправки.')
  let after
  for (let n = 0; n < 180; n++) {
    after = await read()
    if (after.version > before.version && ['confirmed', 'rejected', 'review'].includes(after.lastAction?.status)) break
    await page.waitForTimeout(3000)
  }
  console.log('Результат', { version: after.version, lastAction: after.lastAction, questionId: after.questionId,
    prompt: after.prompt, criteria: after.assessmentCriteria, presentations: after.presentations.map(p => ({ source: p.public.source.id, status: p.status })) })
} finally { await browser.close() }
