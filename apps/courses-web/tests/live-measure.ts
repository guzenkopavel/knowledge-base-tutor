/** Local synthetic pilot only. No transcript, audio or secrets in logs. */
import {bindTts} from './tts-operator.ts'
import {latencyEndpoint, latencyTrace} from './live-latency.ts'
import assert from 'node:assert/strict'
import { learner, verifyBinding, microphone, matrixToken } from './live-fixtures.ts'
import { fileURLToPath } from 'node:url'
import { setupStep, type SetupEvidence } from './matrix-setup.ts'
import { matrixCampaign } from './matrix-fixture.ts'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright'
import type { DTO } from '@persea/courses-contracts'

const url = process.env.COURSES_ORIGIN || ''
import type { Page } from 'playwright'
import { feedbackCase, feedbackEvidence, reference, summarize, type Trace } from './live-timing.ts'

declare global {
  interface Window {
    liveTrace: Trace
    armTrace: (kind?: string, pattern?: string) => void
  }
}
const { LIVE_VERSION: version, COURSES_ENGINE: engine, LIVE_MODE: mode } = process.env
const matrix = matrixCampaign()
const single = process.env.PILOT_SINGLE === '1'
const trial = single ? process.env.PILOT_CASE : 'success'
assert(!single || (process.env.PILOT_VOICE && process.env.COURSES_TTS_ISOLATED==='1' &&
  ['success','error','help'].includes(trial??'')))
const first = Number(process.env.LIVE_FIRST || 1)
const pairs = Number(process.env.LIVE_PAIRS || 1)
assert(Number.isSafeInteger(first) && first >= 1 && (single ? first<=36 : first <= 35 && first % 2 === 1))
assert(Number.isSafeInteger(pairs) && pairs > 0 && (single ? pairs===1 : first + 2 * pairs <= 37))
assert(version === 'base' || version === 'candidate')
assert(mode === 'auto' || mode === 'review')
assert(engine === 'deeptutor' || engine === 'reference')
const endpoint = latencyEndpoint()
const port = version === 'base' ? 18750 : 18850
assert(url === (endpoint?.origin ?? 'http://127.0.0.1:' + port) && process.env.COURSES_MV_TEST === '1')
const db = new URL(process.env.COURSES_DSN || '')
assert(endpoint || db.hostname==='127.0.0.1' && (db.port===String(port-1) ||
  (version==='candidate' && process.env.COURSES_TTS_ISOLATED==='1' && db.port==='19549')))
async function setup(page: Page, token: string, hotel: boolean, proof: SetupEvidence) {
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
  await setupStep(proof, 'initial', async () => {
    await page.addInitScript({ path: fileURLToPath(new URL('./live-observe.js', import.meta.url)) })
    await page.goto(url)
    await page.getByLabel('Ключ доступа').fill(token)
    await click('Войти')
    await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
  })
  await setupStep(proof, 'hotel_prepare', async () => {
    if(single && hotel) {
      await click('Начать')
      await page.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
      await click('Отправить')
      await page.getByRole('heading',{name:'Результат попытки'}).waitFor()
    }
    await click(hotel ? 'Дальше' : 'Начать')
  })
  await setupStep(proof, 'controls', async () => {
  await page.locator('textarea:enabled').waitFor()
  await click('Материал')
  await click('Скрыть')
  if(trial==='help') {
    await click('Подсказка')
    await page.getByText(/С подсказкой ·/).waitFor()
    await click('Повторить')
    await page.locator('textarea:enabled').waitFor()
  }
  const name = mode === 'auto' ? 'Автоматически' : 'С проверкой'
  const control = page.getByRole('button', { name, exact: true })
  await control.waitFor()
  if ((await control.getAttribute('aria-pressed')) !== 'true') await control.click()
  await page.locator('button[aria-pressed=true]').filter({ hasText: name }).waitFor()
  if (version === 'candidate' || endpoint) {
    const voice = page.getByTestId('auto-speak')
    await voice.waitFor()
    if ((await voice.getAttribute('aria-pressed')) !== 'true') await voice.click()
    await page.locator('[data-testid=auto-speak][aria-pressed=true]').waitFor()
  }
  })
  // Matrix setup may be slow. Keep the measured turn on the normal deadline.
  if (matrix) page.setDefaultTimeout(30000)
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
  if (version === 'candidate' || endpoint) {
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
  const example = feedbackCase(hotel, trial)
  const meta = { version, engine, mode, kind: 'feedback', scenario: example.scenario, run }
  const dir = mkdtempSync(join(tmpdir(), 'course-synthetic-'))
  let page: Page | undefined
  let trace: ReturnType<typeof latencyTrace> | undefined
  let binding: Awaited<ReturnType<typeof bindTts>>
  let outcome = 'error'
  let wav: ReturnType<typeof reference> | undefined
  let latest: DTO['Progress'] | undefined
  let enrollmentId: string | undefined
  let browser
  const setupEvidence: SetupEvidence = { durations: {} }
  try {
    const mic = microphone(dir, hotel,1100,example.text)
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
    trace = latencyTrace(page)
    binding = await bindTts(page,run,undefined,trace?.voice)
    page.setDefaultTimeout(300000)
    page.on('response', async (r) => {
      if (r.ok() && r.url().endsWith('/progress')) latest = await r.json().catch(() => undefined)
      const match = new URL(r.url()).pathname.match(/\/enrollments\/([^/]+)$/)
      if (match && r.ok()) enrollmentId = match[1]
    })
    outcome = await setup(page, token, hotel, setupEvidence)
    if (outcome === 'ok') {
      await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {})
      assert(enrollmentId)
      verifyBinding(enrollmentId)
      assert.equal(latest?.attempts.length, hotel ? 2 : 1)
      const result = latest?.attempts.at(-1)
      assert.equal(result?.state, 'confirmed')
      assert.deepEqual(
        result?.result?.credit.slice().sort(),
        example.credit,
      )
    }
  } catch (error) {
    outcome = error instanceof Error && error.name === 'TimeoutError' ? 'timeout' : 'error'
  } finally {
    const browserTrace = await page?.evaluate(() => window.liveTrace).catch(() => undefined)
    const sample = browserTrace && wav ? summarize(browserTrace, mode!, wav) : undefined
    if (browserTrace?.interrupted) outcome = 'cancelled'
    else if (browserTrace?.denied) outcome = 'denied'
    else if (browserTrace?.mismatch) outcome = 'error'
    else if (outcome === 'timeout' && sample?.marks.screen && !sample.marks.sound) outcome = 'text'
    else if (outcome === 'ok') {
      if (!browserTrace || !sample) outcome = 'lost'
      else if (version === 'candidate' || endpoint) outcome = feedbackEvidence(browserTrace, sample, mode!)
      else if (sample.c1 === undefined || sample.c3 === undefined || sample.toScreen === undefined)
        outcome = 'lost'
    }
    console.log(JSON.stringify({ ...meta, outcome, marks: {}, gaps: [], ...sample,
      ...(matrix ? { setup: setupEvidence } : {}), binding: binding?.(), ...(endpoint ? {trace: trace?.(), fullCursor: !!browserTrace?.complete && sample?.c2 !== undefined} : {}) }))
    await browser?.close()
    rmSync(dir, { recursive: true, force: true })
  }
  return outcome
}

for (let i = first; i < first + 2 * pairs; i += 2) {
  const token = matrix
    ? matrixToken() : learner()
  const result = await measure(i, token)
  if (single || process.env.LIVE_WARMUP === '1') break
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
