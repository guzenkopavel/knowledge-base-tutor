// Start only the dedicated F1 pilot through the catalog. A durable marker
// prevents a second enrollment if the response is lost.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_PILOT_F1_START_LIVE, '1')
const recheck = process.env.LAB_PILOT_F1_RECHECK === '1'
const ac02 = process.env.LAB_PILOT_F1_AC02 === '1'
const ac03 = process.env.LAB_PILOT_F1_AC03 === '1'
assert([recheck, ac02, ac03].filter(Boolean).length <= 1)
const profile = ac02 ? 'Проверка ответа и диктовки F1'
  : ac03 ? 'Проверка средней скорости F1'
  : recheck ? 'Повторная проверка самостоятельной F1' : 'Проверка самостоятельной F1'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
  ac03 ? 'pilot-f1-ac03-start.json' : ac02 ? 'pilot-f1-ac02-start.json' : recheck ? 'pilot-f1-recheck-start.json' : 'pilot-f1-start.json')
assert(!existsSync(marker), 'Зачисление уже запрошено. Проверьте каталог без повторной отправки.')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(180000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  await page.goto(origin + '/?learning=1')
  if (ac02 || ac03) {
    const actor = ac03 ? 'pilot-f6-f1-ac03' : 'pilot-f6-f1-ac02'
    const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
    assert.equal(login.status(), 200)
    await page.evaluate(a => sessionStorage.setItem('labWho', a), actor)
    await page.reload()
  } else {
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: profile, exact: true }).click()
  }
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  const title = 'Физика · самостоятельная проба F1'
  assert.equal(await page.locator('button.lc-enroll').filter({ hasText: title }).count(), 0)
  const card = page.locator('.lc-grid article').filter({ hasText: title })
  await card.waitFor()
  assert.equal(await card.getByRole('button', { name: 'Подобрать программу' }).count(), 0)
  writeFileSync(marker, JSON.stringify({ title, attempted: true }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname === '/v2/courses/enrollments')
  await card.getByRole('button', { name: 'Начать курс' }).click()
  const r = await response
  assert.equal(r.status(), 200)
  const receipt = await r.json()
  assert(receipt.resourceId)
  writeFileSync(marker, JSON.stringify({ title, enrollment: receipt.resourceId, state: receipt.state }), { mode: 0o600 })
  const id = receipt.resourceId
  await page.locator('article.lc-mastery').waitFor()
  let v
  for (let n = 0; n < 180; n++) {
    const response = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery',
      { timeout: 120000 })
    if (response.status() === 200) {
      v = await response.json()
      if (['ready', 'waiting_input', 'rejected', 'requires_review', 'unknown'].includes(v.status)) break
    } else assert([409, 503].includes(response.status()))
    await page.waitForTimeout(1000)
  }
  assert(v && ['ready', 'waiting_input'].includes(v.status), 'Первый ход требует сверки')
  assert.equal(writes.filter(p => p === '/v2/courses/enrollments').length, 1)
  assert(!writes.some(p => p.endsWith('/mastery/turn')))
  console.log('Первый ход F1', { enrollment: id, version: v.version, status: v.status,
    question: !!v.questionId, criteria: v.assessmentCriteria?.map(c => c.title),
    canStartDiagnostic: v.canStartDiagnostic, prompt: v.prompt,
    presentations: v.presentations?.map(p => [p.public.template, p.status]) })
} finally { await browser.close() }
