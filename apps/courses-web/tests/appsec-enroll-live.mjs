// Start exactly one course on the fresh synthetic A-17 profile.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { mkdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_APPSEC_ENROLL_LIVE, '1')
const actor = 'pilot-a17-privacy-check'
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  page.on('request', r => assert.equal(new URL(r.url()).origin, origin))
  async function get(path) {
    const r = await context.request.get(origin + '/v2/courses' + path, { timeout: 120000 })
    assert.equal(r.status(), 200)
    return r.json()
  }
  const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  await page.goto(origin + '/?learning=1')
  await page.evaluate(a => sessionStorage.setItem('labWho', a), actor)
  await page.reload()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  const catalog = await get('/catalog')
  const progress = await get('/progress')
  assert(!catalog.enrollments.length && !progress.courses.length, 'Профиль уже использовался')
  const candidates = catalog.courses.filter(c => c.requiredCapabilities.includes('appsec.v1'))
  console.log('Доступные редакции AppSec', candidates.map(c => ({ id: c.id, title: c.title })))
  const courses = candidates.filter(c => c.title === process.env.LAB_EDITION_TITLE)
  assert.equal(courses.length, 1, 'Нужна единственная доступная редакция AppSec')
  const course = courses[0]
  const card = page.locator('.lc-grid article').filter({ has: page.getByRole('heading', { name: course.title, exact: true }) })
  await card.getByRole('button', { name: 'Начать курс' }).waitFor()
  const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
  mkdirSync(dir, { recursive: true, mode: 0o700 })
  writeFileSync(join(dir, actor + '-enroll.json'), JSON.stringify({ editionId: course.id }),
    { flag: 'wx', mode: 0o600 })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname === '/v2/courses/enrollments')
  await card.getByRole('button', { name: 'Начать курс' }).click()
  assert.equal((await response).status(), 200, 'Исход проверьте в каталоге без повторного зачисления')
  await page.locator('article.lc-mastery').waitFor()
  const after = await get('/catalog')
  const entries = after.enrollments.filter(e => e.title === course.title && e.requiredCapabilities.includes('mastery.v1'))
  assert.equal(entries.length, 1)
  const id = entries[0].id
  let view
  for (let n = 0; n < 120; n++) {
    view = await get('/enrollments/' + id + '/mastery')
    if (view.lastAction && ['confirmed', 'rejected', 'review'].includes(view.lastAction.status)) break
    await page.waitForTimeout(3000)
  }
  console.log(JSON.stringify({ enrollmentId: id, version: view.version, generation: view.generation,
    status: view.status, lastAction: view.lastAction, canStartDiagnostic: view.canStartDiagnostic,
    questionId: view.questionId, presentations: view.presentations?.map(p => ({ id: p.id, status: p.status })) }))
} finally { await browser.close() }
