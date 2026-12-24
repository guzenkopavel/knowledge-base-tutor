/** Only run against the disposable pilot described in inputs/browser-transfer.md. */
import { chromium } from 'playwright'
import { readFileSync } from 'node:fs'
import { spawn, type ChildProcess } from 'node:child_process'
import { once } from 'node:events'
import { setTimeout as sleep } from 'node:timers/promises'
import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import type { DTO } from '@persea/courses-contracts'

const url = 'http://127.0.0.1:18555'
assert.equal(process.env.COURSES_ORIGIN, url)
assert(process.env.COURSES_HOME?.endsWith('/persea-courses-webtransfer'))
assert(process.env.COURSES_DSN?.includes('@127.0.0.1:18554/'))
const token = JSON.parse(readFileSync(resolve(process.env.COURSES_HOME!, 'logins.json'), 'utf8'))['a-pilot']
const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL })
const services: ChildProcess[] = []
const root = resolve(import.meta.dirname, '../../..')
async function stop() {
  await Promise.all(
    services.splice(0).map(async (proc) => {
      if (proc.exitCode !== null || proc.signalCode !== null) return
      const exit = once(proc, 'exit')
      proc.kill('SIGTERM')
      await exit
    }),
  )
}
async function start(reference: boolean) {
  const env = {
    ...process.env,
    COURSES_ROUTES: reference ? 'reference' : 'reference,deeptutor',
    COURSES_ENGINE: reference ? 'reference' : 'deeptutor',
  }
  if (reference)
    for (const key of Object.keys(env)) {
      if (/ROUTER|DEEPTUTOR|DEEPSEEK|OPENAI/.test(key)) delete (env as NodeJS.ProcessEnv)[key]
    }
  function run(...args: string[]) {
    services.push(
      spawn(resolve(root, '.venv/bin/python'), ['-m', ...args], { cwd: root, env, stdio: 'ignore' }),
    )
  }
  run(
    'uvicorn',
    'services.courses.http:create_app',
    '--factory',
    '--no-access-log',
    '--host',
    '127.0.0.1',
    '--port',
    '18555',
  )
  run('services.courses.worker')
  if (!reference) run('services.courses.transfer')
  for (let i = 0; i < 40; i++) {
    await sleep(500)
    assert(services.every((p) => p.exitCode === null))
    if (
      await fetch(url + '/health/ready')
        .then((r) => r.ok)
        .catch(() => false)
    )
      return
  }
  throw Error('pilot startup failed')
}

let stage = 'boot'
try {
  await start(false)
  const page = await browser.newPage()
  page.setDefaultTimeout(180000)
  const bundles: string[] = []
  page.on('request', (r) => {
    assert.equal(new URL(r.url()).origin, url)
    if (r.resourceType() === 'script') bundles.push(r.url())
  })
  const click = async (name: string) => {
    stage = name
    await page.getByRole('button', { name, exact: true }).click()
  }
  const answer = async (text: string) => {
    await page.getByLabel('Ваш ответ').fill(text)
    await click('Отправить')
    await page.locator('.lesson .feedback').waitFor()
  }
  await page.goto(url)
  await page.getByLabel('Ключ доступа').fill(token)
  await click('Войти')
  await page.locator('.course').click()
  await click('Начать')
  await answer('Could I get a cup of tea, please?')
  await click('Дальше')
  await page.locator('textarea:enabled').waitFor()
  await click('Подсказка')
  await page.locator('.help strong').waitFor()
  await page.locator('textarea:enabled').waitFor()
  stage = 'capture'
  const endpoint = url + '/v1/courses'
  const read = async (path: string) => {
    const r = await page.request.get(endpoint + path)
    assert(r.ok())
    return r.json()
  }
  const csrf = (await read('/session')).csrf
  const path = '/enrollments/' + (await read('/catalog')).courses[0].enrollmentId
  async function operator(resource: string, data: object, version: number): Promise<DTO['Transfer']> {
    const r = await page.request.post(endpoint + resource, {
      headers: {
        origin: url,
        'X-CSRF-Token': csrf,
        'If-Match': '"' + version + '"',
        'Idempotency-Key': crypto.randomUUID(),
      },
      data,
    })
    assert(r.ok(), String(r.status()))
    return r.json()
  }
  const before: DTO['Enrollment'] = await read(path)
  const progress: DTO['Progress'] = await read(path + '/progress')
  assert.equal(before.current?.activity, 'hotel.towels')
  assert.equal(before.current.assistance, 'example')
  assert(before.current.shown)
  assert.deepEqual(progress.attempts[0].result?.credit, ['polite-request'])
  console.log('DeepTutor A02 confirmed, open assisted hotel task')
  stage = 'transfer'
  let move = await operator(path + '/transfers', { target: 'reference' }, before.version)
  const transfer = '/transfers/' + move.transferId
  for (let i = 0; i < 120 && ['requested', 'staging'].includes(move.state); i++) {
    await sleep(1000)
    move = await read(transfer)
  }
  assert.equal(move.state, 'verified')
  assert.equal((await operator(transfer + '/actions', { action: 'commit' }, move.version)).state, 'committed')
  await stop()
  await start(true)
  console.log('Committed. Old processes stopped. Reference-only pilot started.')
  stage = 'reload'
  await page.reload()
  await page.locator('.help strong').waitFor()
  await page.locator('textarea:enabled').waitFor()
  assert.equal(bundles.length, 2)
  assert.equal(bundles[0], bundles[1])
  const after: DTO['Enrollment'] = await read(path)
  assert.equal(before.editionId, after.editionId)
  assert.equal(before.enrollmentId, after.enrollmentId)
  assert.deepEqual(before.current, after.current)
  assert.deepEqual(progress, await read(path + '/progress'))
  await answer('Can I have two towels, please?')
  assert.deepEqual((await read(path)).feedback.credit, [])
  await click('Дальше')
  await page.locator('textarea:enabled').waitFor()
  assert.equal((await read(path)).current.activity, 'hotel.pillows')
  await answer('Could I get three pillows, please?')
  await page.getByRole('heading', { name: 'Курс завершён' }).waitFor()
  const final: DTO['Progress'] = await read(path + '/progress')
  assert.equal(final.attempts.length, 3)
  assert.deepEqual(final.attempts[0], progress.attempts[0])
  assert.equal(final.attempts[1].attemptId, before.current.attemptId)
  assert.deepEqual(
    final.goals.map((g) => g.state),
    ['met', 'met'],
  )
  assert.equal(final.attempts[2].result?.credit.length, 2)
  await click('Выйти')
  await page.getByLabel('Ключ доступа').waitFor()
  console.log(
    'Same bundle, edition, card, assistance, prior history and deadlines. Reference assessed 2 new answers; A09 complete.',
  )
} catch (e) {
  console.error('Failed at', stage, e instanceof Error ? e.name : 'error')
  if (stage !== 'boot' && stage !== 'Войти' && e instanceof Error)
    console.error(
      e.stack
        ?.split('\n')
        .filter((s) => s.includes('transfer.ts:'))
        .slice(-1),
    )
  process.exitCode = 1
} finally {
  await browser.close()
  await stop()
}
