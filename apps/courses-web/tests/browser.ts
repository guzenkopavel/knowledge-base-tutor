/** Real UI acceptance on the published A1 course. Use two fresh synthetic accounts.
 * No API fixtures. Fault injection drops a real response AFTER server acceptance.
 */
import { chromium } from 'playwright'
import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'
import { resolve } from 'node:path'
import type { DTO } from '@persea/courses-contracts'
import manifest from '../../../packages/courses-contracts/manifest.a1.json'

const env = process.env
const url = env.COURSES_URL || 'http://127.0.0.1:18550'
assert(['127.0.0.1', 'localhost'].includes(new URL(url).hostname))
const isolated = env.COURSES_TTS_ISOLATED === '1'
if (isolated) {
  const db = new URL(env.COURSES_DSN!)
  assert(url === 'http://127.0.0.1:18850' && env.COURSES_MV_TEST === '1')
  assert(db.hostname === '127.0.0.1' && db.port === '19549')
  assert(env.PILOT_VOICE === 'L' && env.COURSES_ROUTE)
} else assert(env.COURSES_HOME)
const tokens = isolated ? undefined : JSON.parse(readFileSync(resolve(env.COURSES_HOME!, 'logins.json'), 'utf8'))
const users = (env.COURSES_STUDENTS || 'a-student,a-other').split(',')
assert(!env.COURSES_ROUTE || ['independent', 'assisted'].includes(env.COURSES_ROUTE))
const course = env.COURSES_COURSE || manifest.course
const edition = env.COURSES_EDITION || manifest.edition
const browser = await chromium.launch({ channel: env.CHROME_CHANNEL })
const title = manifest.title
const prompts = Object.fromEntries(manifest.lessons.flatMap((l) => l.activities.map((a) => [a.id, a.prompt])))
const timeout = Number(env.COURSES_TIMEOUT || 180000)
let stage = 'start'

async function route(assisted: boolean) {
  const token = isolated ? (await import('./live-fixtures.ts')).learner() : tokens[users[+assisted]]
  assert(token)
  const context = await browser.newContext({
    viewport: assisted ? { width: 390, height: 844 } : { width: 1280, height: 900 },
  })
  context.setDefaultTimeout(timeout)
  const page = await context.newPage()
  const errors: string[] = []
  if (isolated) {
    context.on('page', (tab) => tab.on('websocket', () => errors.push('unexpected-voice')))
    page.on('websocket', () => errors.push('unexpected-voice'))
    context.on('request', (request) => {
      if (/\/lesson\/(live-)?calls$/.test(request.url())) errors.push('unexpected-call-ticket')
    })
  }
  const submissions: string[] = []
  const reports: DTO['Progress'][] = []
  const views: DTO['Enrollment'][] = []
  page.on('pageerror', (e) => errors.push(e.name))
  page.on('request', (r) => {
    assert.equal(new URL(r.url()).origin, url)
    if (r.url().endsWith('/submissions')) submissions.push(r.postDataJSON().text)
  })
  page.on('response', async (r) => {
    if (!r.ok()) return
    if (r.url().endsWith('/progress')) reports.push(await r.json())
    if (/\/enrollments\/[^/]+$/.test(r.url())) views.push(await r.json())
  })
  const click = async (name: string) => {
    stage = name
    await page.getByRole('button', { name, exact: true }).click()
  }
  const snap = async (name: string) => {
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    if (env.COURSES_BROWSER_DIR)
      await page.screenshot({ path: resolve(env.COURSES_BROWSER_DIR, name + '.png') })
  }
  const login = async () => {
    stage = 'login'
    await page.goto(url)
    // Never pass a credential into an assertion or a failure report.
    await page.getByLabel('Ключ доступа').fill(token)
    await click('Войти')
    await page
      .locator('.course')
      .filter({ hasText: title })
      .filter({
        has: page.getByText('Редакция ' + edition, { exact: true }),
      })
      .click()
  }
  const card = async (activity: string) => {
    stage = activity
    await page.locator('#prompt').filter({ hasText: prompts[activity] }).waitFor()
    await page.locator('textarea:enabled').waitFor()
    assert.equal(views.at(-1)?.course, course)
    assert.equal(views.at(-1)?.current?.activity, activity)
    assert.equal(views.at(-1)?.current?.shown, true)
    await snap(activity)
  }
  const send = async (answer: string, credits: string[], final = false) => {
    await page.getByLabel('Ваш ответ').fill(answer)
    await click('Отправить')
    stage = 'result'
    await page.getByRole('heading', { name: final ? 'Курс завершён' : 'Результат попытки' }).waitFor()
    await page.locator('.lesson .feedback:has(> strong)').waitFor()
    assert.equal(views.at(-1)?.feedback?.credit.slice().sort().join(','), credits.sort().join(','))
    assert.equal(submissions.at(-1), answer)
  }
  await login()
  await click('Начать')
  await card('cafe.order')
  if (assisted) {
    await click('Материал')
    await page.getByText(manifest.lessons[0].source.text).waitFor()
    await click('Объяснить')
    await page.getByLabel('Вопрос').fill('Как попросить вежливо?')
    await click('Спросить')
    await page.getByText(manifest.lessons[0].activities[0].explanation).waitFor()
    const previous = views.at(-1)?.current?.deliveryId
    assert(previous)
    const repeated = page.waitForResponse(async (r) => {
      if (!r.ok() || !/\/enrollments\/[^/]+$/.test(r.url())) return false
      const next: DTO['Enrollment'] = await r.json()
      return !!next.current?.shown && next.current.deliveryId !== previous
    })
    await click('Повторить')
    await repeated
    await click('Подсказка')
    await page.getByText('Can I have tea, please?', { exact: true }).waitFor()
    await card('cafe.order')
    await click('Пауза')
    await page.getByRole('heading', { name: 'Занятие на паузе' }).waitFor()
    await page.reload({ waitUntil: 'networkidle' })
    await click('Продолжить')
    await card('cafe.order')
    assert.equal(views.at(-1)?.current?.assistance, 'example')
    assert.equal(submissions.length, 0)
    await send('Can I have tea, please?', [])
    await click('Выйти')
    await page.getByLabel('Ключ доступа').waitFor()
    await login()
    await click('Дальше')
    await card('cafe.water')
    await send('May I have some water, please?', ['polite-request'])
    await click('Дальше')
    await card('hotel.towels')
    await send('Could I have one towel, please?', ['polite-request'])
    assert.equal(views.at(-1)?.feedback?.criteria.quantity, 'retry')
    await click('Дальше')
    await card('hotel.pillows')
    await send('Could I get three pillows, please?', ['polite-request', 'quantity'], true)
  } else {
    const stale = await context.newPage()
    await stale.goto(url)
    await stale
      .locator('.course')
      .filter({ hasText: title })
      .filter({
        has: stale.getByText('Редакция ' + edition, { exact: true }),
      })
      .click()
    await stale.getByLabel('Ваш ответ').fill('Tea.')
    await page.bringToFront()
    let dropped = false
    await page.route(
      '**/submissions',
      async (r) => {
        const real = await r.fetch()
        assert(real.ok())
        dropped = true
        await r.abort()
      },
      { times: 1 },
    )
    await send('Could I get a cup of tea, please?', ['polite-request'])
    assert(dropped)
    await stale.getByRole('button', { name: 'Отправить' }).click()
    await stale.getByText(/Занятие изменилось/).waitFor()
    await stale.close()
    await page.reload()
    await click('Дальше')
    await card('hotel.towels')
    await page.getByLabel('Ваш ответ').fill('Can I have one towel?')
    await send('Can I have two towels, please?', ['polite-request', 'quantity'], true)
  }
  const expected = assisted ? 4 : 2
  assert.equal(submissions.length, expected)
  assert.equal(reports.at(-1)?.attempts.length, expected)
  assert.deepEqual(
    reports.at(-1)?.goals.map((g) => g.state),
    ['met', 'met'],
  )
  assert.deepEqual(errors, [])
  await snap(assisted ? 'assisted' : 'independent')
  await click('Выйти')
  await page.getByLabel('Ключ доступа').waitFor()
  await context.close()
  console.log(assisted ? 'A04 A05 A06 A09' : 'A02 A07', 'passed', expected, 'attempts')
}
try {
  for (const assisted of [false, true]) {
    if (!env.COURSES_ROUTE || env.COURSES_ROUTE === (assisted ? 'assisted' : 'independent'))
      await route(assisted)
  }
} catch (e) {
  console.error('Failed at', stage, e instanceof Error ? e.name : 'error')
  if (stage !== 'login' && stage !== 'Войти' && e instanceof Error)
    console.error(e.message.split('\n').slice(0, 4).join('\n'))
  process.exitCode = 1
} finally {
  await browser.close()
}
