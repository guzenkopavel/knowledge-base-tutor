/** Synthetic diagnostic and warm C4/C5/C6 series. Only log anonymized marks. */
import {bindTts} from './tts-operator.ts'
import {latencyEndpoint, latencyTrace} from './live-latency.ts'
import { strict as assert } from 'node:assert'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { mkdtempSync, rmSync, readFileSync, lstatSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright'
import { learner, verifyBinding, microphone, verifyLatencyFixture } from './live-fixtures.ts'
import { matrixCampaign } from './matrix-fixture.ts'
import { dialogueProbe } from './live-content.ts'
import { interruptMetrics, locate, type Trace } from './live-timing.ts'

const {
  LIVE_VERSION: version,
  LIVE_KIND: kind,
  LIVE_PHASE: phase,
  COURSES_ENGINE: engine,
  COURSES_ORIGIN: url,
} = process.env
const endpoint = latencyEndpoint()
const matrix = matrixCampaign()
const latency = process.env.LATENCY_START
if (latency) assert((endpoint || version === 'candidate') && (latency === 'first' || latency === 'continuation'))
const button=process.env.PILOT_BUTTON==='1'
if (button) assert(kind === 'interrupt' && process.env.COURSES_TTS_ISOLATED === '1' &&
  (version === 'candidate' || (version === 'base' && endpoint?.arm === 'A')))
const port = version === 'base' ? 18750 : 18850
assert(version === 'base' || version === 'candidate')
assert(kind === 'personal' || kind === 'role' || kind === 'interrupt')
assert(kind === 'interrupt' ? ['early', 'middle', 'late', 'before'].includes(phase || '') : !phase)
assert(engine === 'reference' || engine === 'deeptutor')
assert(process.env.COURSES_MV_TEST === '1' && url === (endpoint?.origin ?? 'http://127.0.0.1:' + port))
const dbPort = process.env.LIVE_REVIEW_DB === '1' ? (version === 'base' ? 19359 : 19369) : port - 1
const db=new URL(process.env.COURSES_DSN || '')
assert(endpoint || db.hostname==='127.0.0.1' && (db.port===String(dbPort) ||
  (version==='candidate' && process.env.COURSES_TTS_ISOLATED==='1' && db.port==='19549')))
declare global {
  interface Window {
    expectCourseInput: (scope: 'personal' | 'role') => void
    latencyAudio: () => { origin: number | null; sound: number | null; segments: {start: number; rate: number; pcm: string}[] } | undefined
    configureStimulus: (options: { pcm: string; offset: number }) => Promise<void>
  }
}
const first = Number(process.env.LIVE_FIRST || 1),
  count = Number(process.env.LIVE_COUNT || 1)
assert(Number.isInteger(first) && first >= 1 && Number.isInteger(count) && count >= 1 && first + count <= (kind === 'interrupt' ? 37 : 73))

async function measure(run: number) {
  const hotel = run % 2 === 0
  const diagnostic = process.env.COURSES_LATENCY_DIAG === '1'
  const compare = process.env.COURSES_TTS_COMPARE === '1'
  if (diagnostic && (process.env.COURSES_DIAGNOSTIC_APPROVED !== '1' ||
      (kind !== 'personal' && !(compare && kind === 'role')) || run !== 1))
    throw Error('Invalid diagnostic stimulus')
  const probe = dialogueProbe(kind === "personal", kind === "personal" ? diagnostic || hotel : hotel)
  const dir = mkdtempSync(join(tmpdir(), 'live-dialogue-'))
  let correlation: number | undefined, httpFailure: number | undefined
  let enrollment: string | undefined,
    stage = 'init',
    outcome = 'error'
  let trace: ReturnType<typeof latencyTrace> | undefined
  let binding: Awaited<ReturnType<typeof bindTts>>
  let browser, page
  let mic: ReturnType<typeof microphone> | undefined
  try {
    let token: string
    if (diagnostic || matrix) {
      verifyLatencyFixture()
      const path = join(process.env.COURSES_TTS_DIRECTORY!, 'credentials', process.env.PILOT_NEW_SUBJECT! + '.token')
      const info = lstatSync(path)
      if (info.isSymbolicLink() || !info.isFile() || (info.mode & 0o077) || info.uid !== process.getuid?.()) throw Error('Unsafe diagnostic token')
      token = readFileSync(path, 'utf8').trim()
    } else token = learner(kind === "personal" ? probe.setup : [])
    const args = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']
    if (phase && !button) {
      mic = microphone(dir, hotel, 0, 'Wait, please, I need a moment.')
    }
    browser = await chromium.launch({ channel: 'chrome', args, ignoreDefaultArgs: ['--mute-audio'] })
    const tab = (page = await browser.newPage({ permissions: ['microphone'] }))
    trace = latencyTrace(tab)
    binding = await bindTts(tab,run,undefined,trace?.voice)
    tab.on('response', (r) => {
      const match = new URL(r.url()).pathname.match(/\/enrollments\/([^/]+)$/)
      if (match && r.ok()) enrollment = match[1]
    })
    const click = (name: string) => tab.getByRole('button', { name, exact: true }).click()
    tab.setDefaultTimeout(300000)
    if (phase && !button)
      await tab.addInitScript({ path: fileURLToPath(new URL('./live-stimulus.js', import.meta.url)) })
    if (endpoint && !phase)
      await tab.addInitScript({ path: fileURLToPath(new URL('./live-audio.js', import.meta.url)) })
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
    if (button) {
      stage='button'
      const toggle=tab.getByTestId('auto-speak')
      if(await toggle.getAttribute('aria-pressed')!=='true')await toggle.click()
      await tab.getByLabel('Ваш ответ').fill(hotel?'Can I have two towels, please?':'Could I get a cup of tea, please?')
      await tab.evaluate(()=>window.armTrace('interrupt'))
      await click('Отправить')
      await tab.waitForFunction(()=>window.liveTrace.marks.sound)
      const target=tab.getByTestId('interrupt-feedback')
      await target.evaluate(el=>el.addEventListener('click',()=>{
        const m=window.liveTrace.marks
        m.detected=m.interruptStart=performance.now()
      },{capture:true,once:true}))
      // Only the last packet is a reliable cue for the tail across voices.
      // The sound must still be playing when the button is actually clicked.
      if (phase === 'late') {
        await tab.waitForFunction(() => window.liveTrace.marks.audioEnd, undefined, { polling: 5 })
      } else if (phase === 'middle') {
        await tab.waitForFunction(() => window.liveTrace.marks.midPart, undefined, { polling: 5, timeout: 20000 })
      } else {
        await tab.waitForTimeout(30)
      }
      await target.filter({hasText:'Перебить'}).click({timeout:1000})
      await tab.getByRole('button',{name:'Выключить микрофон'}).waitFor()
      await click('Выключить микрофон')
      await tab.waitForFunction(() => {
        const m = window.liveTrace.marks
        return m.stopped || m.outputClose
      }, undefined, {timeout: 900}).catch(() => {})
    } else if (phase) {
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
      if (latency) await tab.evaluate((scope) => window.expectCourseInput(scope as 'personal' | 'role'), personal ? 'personal' : 'role')
      await click(personal ? 'Лично' : 'В роли')
      const field = tab.getByLabel(personal ? 'Личное сообщение' : 'Реплика в роли')
      await field.waitFor()
      if (latency) await tab.waitForFunction(() => window.liveTrace.marks.inputReady !== undefined)
      if (version === 'candidate' || endpoint) {
        const toggle = tab.getByTestId('auto-speak')
        if ((await toggle.getAttribute('aria-pressed')) !== 'true') await toggle.click()
        await tab.locator('[data-testid=auto-speak][aria-pressed=true]').waitFor()
      }
      if (!latency) await tab.waitForTimeout(2500) // historical TTS protocol only
      else {
        if (latency === 'continuation') {
          // A dynamic preceding turn on the same connection. Keep its cost
          // and cursor separate from the measured question.
          await field.fill('Please say just the English word hello.')
          await tab.evaluate(() => window.armTrace('preceding', '^hello[.!]?$'))
          await click('Отправить')
          await tab.waitForFunction(() => window.liveTrace.complete, undefined, { timeout: 20000 })
          await tab.evaluate(() => {
            const t = window.liveTrace as Trace & { substantive?: boolean }
            if (t.mismatch || !t.substantive) throw Error('Invalid preceding turn')
          })
        }
      }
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
      if (version === 'base' && !endpoint) await click('Озвучить')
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
    const t: (Trace & { memory?: string; substantive?: boolean; sameSocket?: boolean }) | undefined = await page
      ?.evaluate(() => window.liveTrace)
      .catch(() => undefined)
    const marks = t?.marks ?? {}
    let stopMetrics: ReturnType<typeof interruptMetrics> | undefined
    let acoustic = 'unknown'
    let acousticReview: string | undefined
    if (endpoint && !phase && outcome === 'ok' && page) {
      const audio = await page.evaluate(() => window.latencyAudio?.()).catch(() => undefined)
      const word = probe.word
      if (audio && t?.complete && !t.mismatch && t.substantive && marks.end) try {
        const python = fileURLToPath(new URL('../../../services/voice-input/.venv/bin/python', import.meta.url))
        const verifier = fileURLToPath(new URL('../../../scripts/course-pilot/latency_audio.py', import.meta.url))
        const result = JSON.parse(execFileSync(python, [verifier, word],
          { input: JSON.stringify(audio), encoding: 'utf8', timeout: 120000,
            env: { ...process.env, HF_HUB_OFFLINE: '1', TRANSFORMERS_OFFLINE: '1' },
            stdio: ['pipe','pipe','pipe'], maxBuffer: 1024*1024 }))
        if (typeof result.review === 'string' && /^[a-f0-9]{32}$/.test(result.review))
          acousticReview = result.review
        if (typeof result.content === 'number' && marks.sound && result.content >= marks.sound &&
            result.content < marks.end) {
          marks.content = result.content
          acoustic = 'verified'
        }
      } catch { /* Missing local ASR leaves the interval unproved. */ }
      if (acoustic !== 'verified') delete marks.content
    }
    if (t?.denied) outcome = 'denied'
    else if (t?.mismatch) outcome = 'error'
    else if (t && (button || mic)) {
      if (mic) {
      const hit = locate(t, mic.wav)
      correlation = hit.score
      if (hit.speechStart !== undefined) marks.interruptStart = hit.speechStart
      }
      stopMetrics = interruptMetrics(t, button ? 'button' : phase === 'before' ? 'before' : 'voice')
      if (outcome === 'ok' && !stopMetrics.valid) outcome = 'lost'
    } else if (t?.interrupted) outcome = 'cancelled'
    else if (outcome === 'ok' && latency === 'continuation' &&
      (t?.sameSocket !== true || marks.openChat === undefined || marks.inputReady === undefined ||
       marks.previousReady === undefined || marks.previousEnd === undefined ||
       marks.previousReady > marks.previousEnd || marks.inputReady > marks.previousEnd ||
       marks.openChat > marks.inputReady || marks.previousEnd > marks.submit)) outcome = 'lost'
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
        scenario: diagnostic ? (kind === 'personal' ? 'cafe-guitar' : 'cafe-role') : hotel ? 'hotel' : 'cafe',
        outcome,
        marks,
        ...(latency ? {start: latency, fullCursor: !!t?.complete && !t.mismatch, acoustic,
          acousticReview, trace: { ...trace?.(), sameSocket: t?.sameSocket }} : {}),
        binding: binding?.(),
        signedStopDeltaMs: stopMetrics?.valid && 'signedStopDeltaMs' in stopMetrics
          ? stopMetrics.signedStopDeltaMs : undefined,
        gaps: t?.gaps ?? [],
        memory: t?.memory,
        ...((process.env.PILOT_VOICE || endpoint)?{semanticMatch:Boolean((t as {substantive?:boolean})?.substantive)}:{}),
        correlation,
        httpFailure,
      }),
    )
    await browser?.close()
    rmSync(dir, { recursive: true, force: true })
  }
}
for (let i = first; i < first + count; i++) await measure(i)
