/** Local synthetic pilot only. No transcript, audio or secrets in logs. */
import assert from 'node:assert/strict'
import { learner, verifyBinding, microphone } from './live-fixtures.ts'
import { fileURLToPath } from 'node:url'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright'
import type { DTO } from '@persea/courses-contracts'

const url = process.env.COURSES_ORIGIN || ''
import type { Page } from 'playwright'
import { reference, summarize, type Trace } from './live-timing.ts'

declare global {
  interface Window {
    liveTrace: Trace
    armTrace: (kind?: string, pattern?: string) => void
  }
}
const { LIVE_VERSION: version, COURSES_ENGINE: engine, LIVE_MODE: mode } = process.env
const first = Number(process.env.LIVE_FIRST || 1)
const pairs = Number(process.env.LIVE_PAIRS || 1)
assert(Number.isSafeInteger(first) && first >= 1 && first <= 35 && first % 2 === 1)
assert(Number.isSafeInteger(pairs) && pairs > 0 && first + 2 * pairs <= 37)
assert(version === 'base' || version === 'candidate')
assert(mode === 'auto' || mode === 'review')
assert(engine === 'deeptutor' || engine === 'reference')
const port = version === 'base' ? 18750 : 18850
assert(url === 'http://127.0.0.1:' + port && process.env.COURSES_MV_TEST === '1')
assert(new URL(process.env.COURSES_DSN || '').port === String(port - 1))
async function setup(page: Page, token: string, hotel: boolean) {
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
  await page.addInitScript({ path: fileURLToPath(new URL('./live-observe.js', import.meta.url)) })
  await page.goto(url)
  await page.getByLabel('Ключ доступа').fill(token)
  await click('Войти')
  await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
  await click(hotel ? 'Дальше' : 'Начать')
  await page.locator('textarea:enabled').waitFor()
  await click('Материал')
  await click('Скрыть')
  const name = mode === 'auto' ? 'Автоматически' : 'С проверкой'
  const control = page.getByRole('button', { name, exact: true })
  await control.waitFor()
  if ((await control.getAttribute('aria-pressed')) !== 'true') await control.click()
  await page.locator('button[aria-pressed=true]').filter({ hasText: name }).waitFor()
  if (version === 'candidate') {
    const voice = page.getByTestId('auto-speak')
    await voice.waitFor()
    if ((await voice.getAttribute('aria-pressed')) !== 'true') await voice.click()
    await page.locator('[data-testid=auto-speak][aria-pressed=true]').waitFor()
  }
  await page.evaluate(() => window.armTrace())
  await click('Говорить')
  await page.waitForFunction(() => {
    const t = window.liveTrace
    return t.denied || t.marks.receipt || (t.manual && t.marks.review)
  })
  const { manual, denied } = await page.evaluate(() => window.liveTrace)
  if (denied) return 'denied'
  if (manual && mode === 'auto') return 'clarify'
  if (!manual && mode === 'review') return 'error'
  if (manual) await click('Отправить')
  await page.waitForFunction(() => window.liveTrace.marks.screen)
  if (version === 'candidate') {
    await page.waitForFunction(
      () => {
        const t = window.liveTrace
        return t.complete || t.interrupted || t.denied
      },
      undefined,
      { timeout: 30000 },
    )
  }
  return 'ok'
}

async function measure(run: number, token: string) {
  const hotel = run % 2 === 0
  const meta = { version, engine, mode, kind: 'feedback', scenario: hotel ? 'A07' : 'A02', run }
  const dir = mkdtempSync(join(tmpdir(), 'course-synthetic-'))
  let page: Page | undefined
  let outcome = 'error'
  let wav: ReturnType<typeof reference> | undefined
  let latest: DTO['Progress'] | undefined
  let enrollmentId: string | undefined
  let browser
  try {
    const mic = microphone(dir, hotel)
    wav = mic.wav
    browser = await chromium.launch({
      channel: 'chrome',
      ignoreDefaultArgs: ['--mute-audio'],
      args: [
        '--use-fake-device-for-media-stream',
        '--use-fake-ui-for-media-stream',
        '--use-file-for-fake-audio-capture=' + mic.path,
      ],
    })
    page = await browser.newPage({ permissions: ['microphone'] })
    page.setDefaultTimeout(300000)
    page.on('response', async (r) => {
      if (r.ok() && r.url().endsWith('/progress')) latest = await r.json().catch(() => undefined)
      const match = new URL(r.url()).pathname.match(/\/enrollments\/([^/]+)$/)
      if (match && r.ok()) enrollmentId = match[1]
    })
    outcome = await setup(page, token, hotel)
    if (outcome === 'ok') {
      await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {})
      assert(enrollmentId)
      verifyBinding(enrollmentId)
      assert.equal(latest?.attempts.length, hotel ? 2 : 1)
      const result = latest?.attempts.at(-1)
      assert.equal(result?.state, 'confirmed')
      assert.deepEqual(
        result?.result?.credit.slice().sort(),
        hotel ? ['polite-request', 'quantity'] : ['polite-request'],
      )
    }
  } catch (error) {
    outcome = error instanceof Error && error.name === 'TimeoutError' ? 'timeout' : 'error'
  } finally {
    const trace = await page?.evaluate(() => window.liveTrace).catch(() => undefined)
    const sample = trace && wav ? summarize(trace, mode!, wav) : undefined
    if (trace?.interrupted) outcome = 'cancelled'
    else if (trace?.denied) outcome = 'denied'
    else if (trace?.mismatch) outcome = 'error'
    else if (outcome === 'timeout' && sample?.marks.screen && !sample.marks.sound) outcome = 'text'
    else if (
      outcome === 'ok' &&
      (sample?.c1 === undefined ||
        sample.c3 === undefined ||
        sample.toScreen === undefined ||
        (version === 'candidate' && (!trace?.complete || sample.c2 === undefined)))
    )
      outcome = 'lost'
    console.log(JSON.stringify({ ...meta, outcome, marks: {}, gaps: [], ...sample }))
    await browser?.close()
    rmSync(dir, { recursive: true, force: true })
  }
  return outcome
}

for (let i = first; i < first + 2 * pairs; i += 2) {
  const token = learner()
  const result = await measure(i, token)
  if (process.env.LIVE_WARMUP === '1') break
  if (result === 'ok') await measure(i + 1, token)
  else
    console.log(
      JSON.stringify({
        version,
        engine,
        mode,
        kind: 'feedback',
        scenario: 'A07',
        run: i + 1,
        outcome: 'not_started',
        marks: {},
        gaps: [],
      }),
    )
}
