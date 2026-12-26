/** AT-08: timed two-lesson run with one learner, one browser and real delivery receipts. */
import assert from 'node:assert/strict'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright'
import type { DTO } from '@persea/courses-contracts'
import { learner, microphone, verifyBinding } from './live-fixtures.ts'
import { bindTts } from './tts-operator.ts'
import { locate } from './live-timing.ts'

const env = process.env
assert(env.COURSES_TTS_ISOLATED === '1' && env.COURSES_MV_TEST === '1')
assert(env.COURSES_ENGINE === 'deeptutor' && env.COURSES_ORIGIN === 'http://127.0.0.1:18850')
const db = new URL(env.COURSES_DSN!)
assert(db.hostname === '127.0.0.1' && db.port === '19549')
assert(env.PILOT_SLOT_1 && env.PILOT_SLOT_2 && env.PILOT_SLOT_1 !== env.PILOT_SLOT_2)
assert(/^[LGXF]$/.test(env.PILOT_VOICE ?? ''))
const token = learner()
const dir = mkdtempSync(join(tmpdir(), 'persea-lesson-'))
const browser = await chromium.launch({
  channel: 'chrome', ignoreDefaultArgs: ['--mute-audio'],
  args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
})
let stage = 'fixture'
try {
  const inputs = [false, true].map(hotel => {
    const sub = mkdtempSync(join(dir, 'mic-'))
    return microphone(sub, hotel)
  })
  const context = await browser.newContext({permissions:['microphone']})
  const results = []
  let session: string | undefined
  let start = 0
  for (const [i,mic] of inputs.entries()) {
    stage = 'open'
    const page = await context.newPage()
    page.setDefaultTimeout(90000)
    const binding = await bindTts(page,i+1)
    await page.addInitScript({path:fileURLToPath(new URL('./live-observe.js', import.meta.url))})
    let latest: DTO['Progress'] | undefined
    let enrollment: string | undefined
    page.on('response', async r => {
      if (!r.ok()) return
      const path = new URL(r.url()).pathname
      if (path.endsWith('/progress')) latest = await r.json().catch(() => undefined)
      const match = path.match(/\/enrollments\/([^/]+)$/)
      if (match) enrollment = match[1]
    })
    const click = (name:string) => page.getByRole('button',{name,exact:true}).click()
    await page.goto(env.COURSES_ORIGIN)
    if (i === 0) {
      await page.getByLabel('Ключ доступа').fill(token)
      await click('Войти')
    }
    await page.locator('.course').filter({hasText:'Редакция 1'}).first().click()
    stage = 'begin'
    if (!i) start = performance.now()
    await click(i ? 'Дальше' : 'Начать')
    await page.locator('textarea:enabled').waitFor()
    assert(enrollment)
    session ??= enrollment
    assert.equal(enrollment,session)
    verifyBinding(enrollment)
    await click('Материал')
    await page.waitForTimeout(2000)
    await click('Скрыть')
    const mode = page.getByRole('button',{name:'С проверкой',exact:true})
    if ((await mode.getAttribute('aria-pressed')) !== 'true') await mode.click()
    const toggle = page.getByTestId('auto-speak')
    if ((await toggle.getAttribute('aria-pressed')) !== 'true') await toggle.click()
    await page.locator('[data-testid=auto-speak][aria-pressed=true]').waitFor()
    stage = 'answer'
    await page.evaluate(raw => {
      const pcm = new Int16Array(Uint8Array.from(atob(raw),c => c.charCodeAt(0)).buffer)
      navigator.mediaDevices.getUserMedia = async constraints => {
        if (!constraints?.audio || constraints.video) throw Error('Audio only')
        const ctx = new AudioContext({sampleRate:48000})
        await ctx.resume()
        const track = ctx.createMediaStreamDestination()
        const clip = ctx.createBuffer(1,pcm.length,48000)
        const data = clip.getChannelData(0)
        pcm.forEach((v,n) => {data[n]=v/32768})
        const source = ctx.createBufferSource()
        source.buffer = clip
        source.connect(track)
        source.start(ctx.currentTime+1.1)
        return track.stream
      }
      window.armTrace()
    },mic.raw.toString('base64'))
    await click('Говорить')
    await page.waitForFunction(() => window.liveTrace.marks.review)
    await page.waitForTimeout(1000)
    await click('Отправить')
    stage = 'feedback'
    await page.waitForFunction(() => window.liveTrace.complete || window.liveTrace.denied || window.liveTrace.interrupted)
    const trace = await page.evaluate(() => window.liveTrace)
    const hit = locate(trace,mic.wav)
    assert(trace.complete && !trace.mismatch && !trace.denied && !trace.interrupted && binding?.())
    assert(hit.speechStart !== undefined && hit.speechEnd !== undefined && trace.marks.content)
    assert.equal(latest?.attempts.length,i+1)
    const result = latest.attempts.at(-1)
    assert.equal(result?.state,'confirmed')
    assert.deepEqual(result?.result?.credit.slice().sort(),i?['polite-request','quantity']:['polite-request'])
    results.push({studentMs:hit.speechEnd-hit.speechStart,teacherMs:trace.marks.end-trace.marks.sound,
      c2:trace.marks.content-trace.marks.verdict,elapsedMs:performance.now()-start})
    await page.close()
  }
  console.log(JSON.stringify({profile:env.PILOT_VOICE,results}))
} catch {
  console.error('Lesson failed at',stage)
  process.exitCode = 1
} finally {
  await browser.close()
  rmSync(dir,{recursive:true,force:true})
}
