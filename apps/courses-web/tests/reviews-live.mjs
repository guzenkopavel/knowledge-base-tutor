// Real browser and Courses API, isolated synthetic review-tests database.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { execFileSync, spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import { readFile, unlink } from 'node:fs/promises'
import { join } from 'node:path'
import { ensureLabSession } from './lab-session.mjs'

await ensureLabSession(import.meta.url)

const root = fileURLToPath(new URL('../../../', import.meta.url))
const python = root + '.venv/bin/python'
const port = Number(process.env.LAB_REVIEW_PORT || 19651)
assert(Number.isInteger(port) && port >= 1024 && port <= 65535)
const origin = 'http://127.0.0.1:' + port
const testEnv = { ...process.env, LEARNING_LAB_TEST: '1' }
const portCheck = createServer()
await new Promise((resolve, reject) => portCheck.once('error', reject).listen(port, '127.0.0.1', resolve))
await new Promise(resolve => portCheck.close(resolve))
const seeded = execFileSync(python, ['-B', '-m', 'scripts.learning_lab.review_fixture'], {
  cwd: root, env: testEnv, encoding: 'utf8', timeout: 180000,
})
const { enrollmentId } = JSON.parse(seeded.trim().split('\n').at(-1))
const instance = execFileSync(python, ['-c',
  'import os; from scripts.learning_lab.database import lab_instance; print(lab_instance("review-tests", os.environ))'
], { cwd: root, env: testEnv, encoding: 'utf8' }).trim()
const tokenFile = join(testEnv.PERSEA_PYTEST_LAB_ROOT, instance, 'review-token-' + enrollmentId)
const server = spawn(python, ['-B', '-m', 'scripts.learning_lab.web', '--instance', 'review-tests', '--port', String(port)], {
  cwd: root, env: testEnv, stdio: 'ignore',
})
let browser
try {
  let ready = false
  for (let i = 0; i < 120; i++) {
    if (server.exitCode !== null) throw Error('Изолированный сервер завершился')
    try { ready = (await fetch(origin + '/v2/courses/capabilities')).status === 401 } catch {}
    if (ready) break
    await new Promise(resolve => setTimeout(resolve, 1000))
  }
  assert(ready, 'Изолированный сервер не готов')
  browser = await chromium.launch({ channel: 'chrome' })
  const traffic = []
  async function signIn(who) {
    const context = await browser.newContext()
    const login = who === 'learner'
      ? await context.request.post(origin + '/v1/courses/session', {
          headers: { Origin: origin }, data: { token: await readFile(tokenFile, 'utf8') },
        })
      : await context.request.post(origin + '/lab/login/' + who, { headers: { Origin: origin } })
    if (who === 'learner') await unlink(tokenFile)
    assert.equal(login.status(), 200)
    const page = await context.newPage()
    page.on('response', response => {
      const path = new URL(response.url()).pathname
      if (/\/(appeals|reviews|confirm-review|portfolio)$/.test(path))
        traffic.push([response.request().method(), path.split('/').at(-1), response.status()])
    })
    await page.goto(origin + '/?learning=1')
    await page.evaluate(who => sessionStorage.setItem('labWho', who), who)
    await page.reload()
    if (who !== 'teacher') await page.getByRole('button', { name: 'Работы' }).click()
    await page.getByRole('heading', { name: who === 'teacher' ? 'Оспоренные фрагменты' : 'Мои работы' }).waitFor()
    return { context, page }
  }
  const owner = await signIn('learner')
  const card = owner.page.locator('article').filter({ hasText: 'Ирина сохранит документ' })
  await card.getByRole('button', { name: 'В портфолио' }).click()
  await owner.page.getByLabel('Только портфолио').check()
  await card.getByRole('button', { name: 'Убрать из портфолио' }).waitFor()
  await card.getByText('Сданная версия и авторство частей').click()
  assert(await card.getByText('Текст ученика', { exact: false }).count())
  await card.getByText('Оспорить вывод').click()
  await card.getByPlaceholder('Основание').fill('Прошу проверить сохранение.')
  await card.getByRole('button', { name: 'Отправить' }).click()
  await card.getByText('Прошу проверить сохранение.').waitFor()
  const reviewer = await signIn('teacher')
  const disputed = reviewer.page.locator('article').filter({ hasText: 'Ирина сохранит документ' })
  assert.equal(await disputed.getByText('Сданная версия и авторство частей').count(), 0)
  await disputed.getByText('Предложить решение').click()
  await disputed.getByLabel('Предложение').selectOption('revoke')
  await disputed.getByPlaceholder('Основание').fill('Нужно уточнение.')
  await disputed.getByRole('button', { name: 'Отправить' }).click()
  await disputed.getByText('Нужно уточнение.', { exact: false }).waitFor()
  await owner.page.reload()
  await owner.page.getByRole('button', { name: 'Работы' }).click()
  await card.getByRole('button', { name: 'Подтвердить пересмотр' }).click()
  await card.getByText('Отозвано', { exact: false }).first().waitFor()
  await card.getByText('История решения').click()
  assert(await card.getByText('Версия 3', { exact: false }).count())
  assert.deepEqual(traffic.map(x => x[1]), ['portfolio', 'appeals', 'reviews', 'confirm-review'])
  assert(traffic.every(x => x[0] === 'POST' && x[2] === 200))
  console.log('Пересмотр Web подтверждён', enrollmentId, traffic)
  await owner.context.close()
  await reviewer.context.close()
} finally {
  if (browser) await browser.close()
  server.kill('SIGTERM')
  await unlink(tokenFile).catch(() => {})
}
