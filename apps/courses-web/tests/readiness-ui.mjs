// Browser check of the readiness projection. Backend authorization has separate tests.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import { ensureLabSession } from './lab-session.mjs'

await ensureLabSession(import.meta.url)

const root = fileURLToPath(new URL('../../../', import.meta.url))
const python = root + '.venv/bin/python'
const port = Number(process.env.LAB_REVIEW_PORT || 19651)
assert(Number.isInteger(port) && port >= 1024 && port <= 65535)
const origin = 'http://127.0.0.1:' + port
const testEnv = { ...process.env, LEARNING_LAB_TEST: '1' }
const probe = createServer()
await new Promise((resolve, reject) => probe.once('error', reject).listen(port, '127.0.0.1', resolve))
await new Promise(resolve => probe.close(resolve))
execFileSync(python, ['-B', '-m', 'scripts.learning_lab.review_fixture', '--catalog-only'], { cwd: root, env: testEnv, timeout: 180000 })
const server = spawn(python, ['-B', '-m', 'scripts.learning_lab.web', '--instance', 'review-tests', '--port', String(port)],
  { cwd: root, env: testEnv, stdio: 'ignore' })
let browser
try {
  let ready = false
  for (let i = 0; i < 120; i++) {
    if (server.exitCode !== null) throw Error('Изолированный сервер завершился')
    try { ready = (await fetch(origin + '/v2/courses/capabilities')).status === 401 } catch {}
    if (ready) break
    await new Promise(resolve => setTimeout(resolve, 1000))
  }
  assert(ready)
  browser = await chromium.launch({ channel: 'chrome' })
  const context = await browser.newContext()
  assert.equal((await context.request.post(origin + '/lab/login/learner', { headers: { Origin: origin } })).status(), 200)
  const page = await context.newPage()
  let corrected = false
  const retries = []
  const block = (id, title, status, required, retryable = false) => ({ id, title, status, required, retryable, reason: '' })
  const report = () => ({
    version: corrected ? 2 : 1, title: 'Мобильная безопасность', summary: [], items: [], gaps: [],
    actions: [], digest: 'a'.repeat(64), publishable: corrected,
    readiness: { blocks: [
      block('text', 'Проверенный текст', 'ready', true),
      block('layout', 'Макет', 'ready', true),
      block('task', 'Задание', 'ready', true),
      block('audio', 'Аудио', 'incomplete', false),
      block('authorship', 'Проверка авторства', corrected ? 'ready' : 'failed', true, !corrected),
    ] },
  })
  const receipt = { state: 'confirmed', resourceId: 'personal-test', version: 1, actions: [] }
  await page.route('**/v2/courses/previews/personal-test', async route => route.fulfill({ json: report() }))
  await page.route('**/v2/courses/previews/personal-test/retry', async route => {
    retries.push(route.request().postDataJSON())
    corrected = true
    await route.fulfill({ json: { ...receipt, version: 2 } })
  })
  await page.goto(origin + '/?learning=1')
  await page.evaluate(() => sessionStorage.setItem('labWho', 'learner'))
  const catalog = await (await context.request.get(origin + '/v2/courses/catalog')).json()
  const course = catalog.courses.find(c => c.title.includes('Mobile AppSec'))
  assert(course, 'Нужна доступная программа AppSec')
  // A saved preview remains a supported direct link. New selections open the
  // intent workspace, which has a different set of actions.
  await page.goto(origin + '/?learning=1&course=' + encodeURIComponent(course.description) + '&preview=personal-test')
  const section = page.getByLabel('Готовность материалов')
  await section.getByText('Проверка авторства').waitFor()
  assert.equal(await page.getByRole('button', { name: 'Начать обучение' }).count(), 0)
  await section.getByRole('button', { name: 'Повторить этот блок' }).click()
  await page.getByRole('button', { name: 'Начать обучение' }).waitFor()
  assert.deepEqual(retries, [{ blockId: 'authorship' }])
  assert(await section.getByText('Аудио', { exact: true }).count())
  console.log('AC-57 Web подтверждён на заданной проекции готовности')
  await context.close()
} finally {
  if (browser) await browser.close()
  server.kill('SIGTERM')
}
