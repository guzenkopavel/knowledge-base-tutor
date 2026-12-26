/** Local Courses UI rehearsal. No voice, model, memory or campaign credentials. */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { performance } from 'node:perf_hooks'
import { chromium } from 'playwright'
import { loginRegistered, selectRegisteredCourse, checkEnrollment, waitGradeResult } from '../../apps/courses-web/tests/course-fixture-proof.ts'

const origin = process.env.COURSES_ORIGIN!
const mode = process.env.REHEARSAL_MODE
const scenario = process.env.REHEARSAL_CASE ?? 'standard'
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin ?? '') || !['review', 'auto'].includes(mode ?? '') ||
    !['standard', 'assisted', 'independent', 'retry', 'hotel-retry', 'skip'].includes(scenario) ||
    !process.env.COURSES_HOME) throw Error('Invalid rehearsal scope')
const token = readFileSync(join(process.env.COURSES_HOME, 'learner'), 'utf8')
let stage = 'launch'
const times: Record<string, number> = {}
const begin = performance.now()
const mark = (name: string) => { stage = name; times[name] = Math.round(performance.now() - begin) }
const browser = await chromium.launch({
  ...(process.env.CHROME_CHANNEL ? { channel: process.env.CHROME_CHANNEL } : {}),
  args: ['--mute-audio', '--disable-background-networking'],
})
try {
  const context = await browser.newContext({ serviceWorkers: 'block' })
  await context.route('**/*', route => {
    const url = new URL(route.request().url())
    return url.origin === origin ? route.continue() : route.abort()
  })
  const page = await context.newPage()
  // Controlled transport only. The application still obtains its real local
  // grant and uses its normal AudioContext and played cursor.
  const finished: (() => void)[] = []
  const deliveries: string[] = []
  let completed = 0
  const samples = 2400
  const pcm = Buffer.alloc(samples * 2)
  for (let i = 0; i < samples; i++) pcm.writeInt16LE(Math.round(2000 * Math.sin(i * 0.1)), i * 2)
  await page.routeWebSocket(/\/course\.v2$/, socket => {
    socket.onMessage(raw => {
      if (typeof raw !== 'string') return
      const e = JSON.parse(raw)
      if (e.type === 'course.v2.open') socket.send(JSON.stringify({ type: 'course.v2.ready', callId: e.callId }))
      if (e.type === 'course.v2.speak') {
        deliveries.push(e.deliveryId)
        const playbackId = 'local-' + e.requestId
        const address = { requestId: e.requestId, playbackId }
        socket.send(JSON.stringify({ type: 'course.v2.speaking', ...address }))
        socket.send(JSON.stringify({ type: 'course.v2.audio', ...address, deliveryId: e.deliveryId,
          segment: 0, spanStart: 0, spanEnd: 1, sampleRate: 24000, pcm: pcm.toString('base64') }))
        socket.send(JSON.stringify({ type: 'course.v2.audioEnd', ...address }))
      }
      if (e.type === 'course.v2.played' && e.segment === 0 && e.playedSamples === samples) {
        completed++
        finished.shift()?.()
      }
    })
  })
  const waitPlayed = (target: number) => completed >= target ? Promise.resolve() :
    new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => reject(Error('Local playback cursor timeout')), 20000)
      finished.push(() => { clearTimeout(timer); resolve() })
    })
  const feedback = async (target: number, receipt: Promise<import('playwright').Response>) => {
    const text = page.getByTestId('teacher-feedback')
    await text.waitFor()
    const response = await receipt
    assert(response.ok())
    const delivery = await response.json()
    const normalize = (s: string) => s.trim().replace(/\s+/gu, ' ')
    assert.equal(normalize(await text.innerText()), normalize(delivery.parts.map((p: { text: string }) => p.text).join(' ')))
    await waitPlayed(target)
    assert.equal(deliveries[target - 1], delivery.deliveryId)
    const replay = page.getByTestId('replay-feedback')
    await page.getByRole('button', { name: 'Повторить разбор', exact: true }).waitFor()
    assert(await replay.isEnabled())
    await replay.click()
    await waitPlayed(target + 1)
  }
  const nextFeedback = () => {
    const response = page.waitForResponse(r =>
      r.url().endsWith('/lesson/feedback-deliveries') && r.request().method() === 'POST' && r.ok())
    void response.catch(() => {})
    return response
  }
  page.setDefaultTimeout(20000)
  mark('navigate')
  await page.goto(origin)
  mark('login')
  await loginRegistered(page, token)
  mark('catalog')
  const { editionId, enrollment } = await selectRegisteredCourse(page, () => mark('enroll'))
  mark('start')
  await page.getByRole('button', { name: 'Начать', exact: true }).click()
  await page.locator('textarea:enabled').waitFor()
  await checkEnrollment(page, enrollment, editionId, 'cafe')
  mark('cafe')
  const button = page.getByRole('button', { name: mode === 'auto' ? 'Автоматически' : 'С проверкой', exact: true })
  await button.click()
  await page.waitForFunction(name => [...document.querySelectorAll('button')]
    .some(b => b.textContent?.trim() === name && b.getAttribute('aria-pressed') === 'true'),
    mode === 'auto' ? 'Автоматически' : 'С проверкой')
  const sound = page.getByTestId('auto-speak')
  await sound.waitFor()
  assert.equal(await sound.getAttribute('aria-pressed'), 'false')
  await sound.click()
  await page.waitForFunction(() => document.querySelector('[data-testid="auto-speak"]')?.getAttribute('aria-pressed') === 'true')
  mark('mode')
  if (scenario !== 'standard') {
    let plays = 0
    const submit = async (answer: string | null, credits: string[], assistance = 'none') => {
      if (answer === null) await page.getByRole('button', { name: 'Пропустить', exact: true }).click()
      else {
        await page.getByLabel('Ваш ответ').fill(answer)
        const response = nextFeedback()
        await page.getByRole('button', { name: 'Отправить', exact: true }).click()
        await waitGradeResult(page, enrollment)
        await feedback(plays + 1, response)
        plays += 2
        const p = await page.request.get(origin + '/v1/courses/enrollments/' + enrollment + '/progress')
        assert(p.ok())
        const a = (await p.json()).attempts.at(-1)
        assert.deepEqual(a.result.credit, credits)
        assert.equal(a.result.assistance, assistance)
        return
      }
      await waitGradeResult(page, enrollment, 'skipped')
      const p = await page.request.get(origin + '/v1/courses/enrollments/' + enrollment + '/progress')
      assert(p.ok())
      const a = (await p.json()).attempts.at(-1)
      assert.equal(a.state, 'skipped')
      assert.deepEqual(a.result.credit, credits)
      assert.equal(a.result.assistance, assistance)
    }
    if (scenario === 'assisted') {
      await page.getByRole('button', { name: 'Подсказка', exact: true }).click()
      await page.getByText('Can I have tea, please?', { exact: true }).waitFor()
      await waitPlayed(1)
      const current = await page.request.get(origin + '/v1/courses/enrollments/' + enrollment)
      assert(current.ok())
      assert.equal(deliveries[0], (await current.json()).current.deliveryId)
      plays = 1
      await submit('Can I have tea, please?', [], 'example')
    } else if (scenario === 'independent') {
      await submit('Can I have tea, please?', ['polite-request'])
    } else if (scenario === 'retry') {
      await submit('Tea.', [])
      await page.getByRole('button', { name: 'Дальше', exact: true }).click()
      await submit('Water.', [])
    } else {
      await submit('Could I get a cup of tea, please?', ['polite-request'])
      await page.getByRole('button', { name: 'Дальше', exact: true }).click()
      await page.locator('textarea:enabled').waitFor()
      await checkEnrollment(page, enrollment, editionId, 'hotel')
      if (scenario === 'skip') await submit(null, [])
      else await submit('Could I have one towel, please?', ['polite-request'])
    }
    mark('complete')
    console.log(JSON.stringify({ status: 'passed', times }))
  } else {
  await page.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
  const firstFeedback = nextFeedback()
  await page.getByRole('button', { name: 'Отправить', exact: true }).click()
  assert.equal(await waitGradeResult(page, enrollment), 'Результат попытки')
  await feedback(1, firstFeedback)
  const progress = await page.request.get(origin + '/v1/courses/enrollments/' + enrollment + '/progress')
  assert(progress.ok())
  const data = await progress.json()
  assert.equal(data.attempts?.length, 1)
  assert(data.attempts[0].result?.credit?.includes('polite-request'))
  mark('graded')
  await page.getByRole('button', { name: 'Дальше', exact: true }).click()
  await page.locator('textarea:enabled').waitFor()
  await checkEnrollment(page, enrollment, editionId, 'hotel')
  mark('hotel')
  await page.getByLabel('Ваш ответ').fill('Could I have two towels, please?')
  const finalFeedback = nextFeedback()
  await page.getByRole('button', { name: 'Отправить', exact: true }).click()
  assert.equal(await waitGradeResult(page, enrollment), 'Курс завершён')
  await feedback(3, finalFeedback)
  const final = await page.request.get(origin + '/v1/courses/enrollments/' + enrollment + '/progress')
  assert(final.ok())
  const attempts = (await final.json()).attempts
  assert.equal(attempts.length, 2)
  assert(['polite-request', 'quantity'].every(k => attempts[1].result?.credit?.includes(k)))
  mark('complete')
  console.log(JSON.stringify({ status: 'passed', times }))
  }
  await context.close()
} catch (error) {
  console.log(JSON.stringify({ status: 'failed', stage, category: error instanceof Error ? error.name : 'unknown', times }))
  process.exitCode = 1
} finally {
  await browser.close()
}
