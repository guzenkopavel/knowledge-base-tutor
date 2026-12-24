/** Synthetic diagnostic and warm C4/C5/C6 series. Only log anonymized marks. */
import { strict as assert } from 'node:assert'
import { fileURLToPath } from 'node:url'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright'
import { learner, verifyBinding, microphone } from './live-fixtures.ts'
import { dialogueProbe } from './live-content.ts'
import { locate, type Trace } from './live-timing.ts'

const {
  LIVE_VERSION: version,
  LIVE_KIND: kind,
  LIVE_PHASE: phase,
  COURSES_ENGINE: engine,
  COURSES_ORIGIN: url,
} = process.env
const port = version === 'base' ? 18750 : 18850
assert(version === 'base' || version === 'candidate')
assert(kind === 'personal' || kind === 'role' || kind === 'interrupt')
assert(kind === 'interrupt' ? ['early', 'middle', 'late', 'before'].includes(phase || '') : !phase)
assert(engine === 'reference' || engine === 'deeptutor')
assert(process.env.COURSES_MV_TEST === '1' && url === 'http://127.0.0.1:' + port)
const dbPort = process.env.LIVE_REVIEW_DB === '1' ? (version === 'base' ? 19359 : 19369) : port - 1
assert(new URL(process.env.COURSES_DSN || '').port === String(dbPort))
declare global {
  interface Window {
    configureStimulus: (options: { pcm: string; offset: number }) => Promise<void>
  }
}
const first = Number(process.env.LIVE_FIRST || 1),
  count = Number(process.env.LIVE_COUNT || 1)
assert(Number.isInteger(first) && first >= 1 && Number.isInteger(count) && count >= 1 && first + count <= (kind === 'interrupt' ? 37 : 73))

async function measure(run: number) {
  const hotel = run % 2 === 0
  const probe = dialogueProbe(kind === "personal", hotel)
  const dir = mkdtempSync(join(tmpdir(), 'live-dialogue-'))
  let correlation: number | undefined, httpFailure: number | undefined
  let enrollment: string | undefined,
    stage = 'init',
    outcome = 'error'
  let browser, page
  let mic: ReturnType<typeof microphone> | undefined
  try {
    const token = learner(kind === "personal" ? probe.setup : [])
    const args = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']
    if (phase) {
      mic = microphone(dir, hotel, 0, 'Wait, please, I need a moment.')
    }
    browser = await chromium.launch({ channel: 'chrome', args, ignoreDefaultArgs: ['--mute-audio'] })
    const tab = (page = await browser.newPage({ permissions: ['microphone'] }))
    tab.on('response', (r) => {
      const match = new URL(r.url()).pathname.match(/\/enrollments\/([^/]+)$/)
      if (match && r.ok()) enrollment = match[1]
    })
    const click = (name: string) => tab.getByRole('button', { name, exact: true }).click()
    tab.setDefaultTimeout(300000)
    if (phase)
      await tab.addInitScript({ path: fileURLToPath(new URL('./live-stimulus.js', import.meta.url)) })
    await tab.addInitScript({ path: fileURLToPath(new URL('./live-observe.js', import.meta.url)) })
    await tab.goto(url!)
    stage = 'login'
    await tab.getByLabel('Ключ доступа').fill(token)
    await click('Войти')
    await tab.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
    stage = 'prepare'
    await click('Начать')
    await tab.locator('textarea:enabled').waitFor()
    if (hotel) {
      await tab.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
      await click('Отправить')
      await tab.getByRole('heading', { name: 'Результат попытки' }).waitFor()
      await click('Дальше')
      await tab.locator('textarea:enabled').waitFor()
    }
    assert(enrollment)
    verifyBinding(enrollment)
    tab.setDefaultTimeout(45000)
    if (phase) {
      await click('Подсказка')
      await tab.waitForTimeout(500)
      stage = 'listen'
      const offset = { before: -1, early: 20, middle: hotel ? 850 : 650, late: hotel ? 1450 : 1110 }[phase]!
      await tab.evaluate((o) => window.configureStimulus(o), { pcm: mic!.raw.toString('base64'), offset })
      await tab.evaluate(() => window.armTrace('interrupt'))
      await click('Говорить')
      await tab.waitForFunction(() => window.liveTrace.marks.listen)
      await tab.waitForTimeout(500)
      stage = 'speak'
      await click('Озвучить')
      stage = 'interrupt'
      await tab.waitForFunction(() => window.liveTrace.marks.final || window.liveTrace.denied, undefined, {
        timeout: 20000,
      })
      await tab.waitForTimeout(500)
    } else {
      const personal = kind === 'personal'
      stage = 'message'
      await click(personal ? 'Лично' : 'В роли')
      const field = tab.getByLabel(personal ? 'Личное сообщение' : 'Реплика в роли')
      await field.waitFor()
      if (version === 'candidate') {
        const toggle = tab.getByTestId('auto-speak')
        if ((await toggle.getAttribute('aria-pressed')) !== 'true') await toggle.click()
        await tab.locator('[data-testid=auto-speak][aria-pressed=true]').waitFor()
      }
      await tab.waitForTimeout(2500)
      await field.fill(probe.question)
      await tab.evaluate(([k, expected]) => window.armTrace(k, expected), [kind, probe.pattern])
      const posted = tab.waitForResponse((r) => r.url().endsWith('/messages'))
      await click('Отправить')
      const response = await posted
      if (!response.ok()) httpFailure = response.status()
      assert(response.ok())
      stage = 'reply'
      const { messageId } = await response.json()
      await tab.locator('#reply-' + messageId).waitFor()
      if (version === 'base') await click('Озвучить')
      stage = 'output'
      await tab.waitForFunction(
        () => window.liveTrace.complete || window.liveTrace.interrupted || window.liveTrace.denied,
        undefined,
        { timeout: 20000 },
      )
    }
    outcome = 'ok'
  } catch (e) {
    outcome = e instanceof Error && e.name === 'TimeoutError' ? 'timeout' : 'error'
  } finally {
    const t: (Trace & { memory?: string }) | undefined = await page
      ?.evaluate(() => window.liveTrace)
      .catch(() => undefined)
    const marks = t?.marks ?? {}
    if (t?.denied) outcome = 'denied'
    else if (t?.mismatch) outcome = 'error'
    else if (t && mic) {
      const hit = locate(t, mic.wav)
      correlation = hit.score
      if (hit.speechStart !== undefined) marks.interruptStart = hit.speechStart
      if (
        outcome === 'ok' &&
        (!marks.detected ||
          !marks.interruptStart ||
          !t.interrupted ||
          (phase === 'before'
            ? !!marks.firstScheduled
            : !marks.sound ||
              !marks.stopped ||
              marks.interruptStart < marks.sound ||
              marks.stopped < marks.interruptStart))
      )
        outcome = 'lost'
    } else if (t?.interrupted) outcome = 'cancelled'
    else if (outcome === 'ok' && (!t?.complete || !marks.content || !marks.submit || t.memory !== 'ready'))
      outcome = 'lost'
    else if (outcome === 'timeout' && marks.reply && !marks.sound) outcome = 'text'
    console.log(
      JSON.stringify({
        version,
        kind,
        phase,
        engine,
        stage,
        run,
        mode: 'review',
        scenario: hotel ? 'hotel' : 'cafe',
        outcome,
        marks,
        signedStopDeltaMs: marks.stopped && marks.detected ? marks.stopped - marks.detected : undefined,
        gaps: t?.gaps ?? [],
        memory: t?.memory,
        correlation,
        httpFailure,
      }),
    )
    await browser?.close()
    rmSync(dir, { recursive: true, force: true })
  }
}
for (let i = first; i < first + count; i++) await measure(i)
