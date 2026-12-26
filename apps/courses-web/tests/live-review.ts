// Isolated HTTP + real course.v2 voice. Replace one GET with a delayed
// response captured before the submission. No microphone hardware is opened.
import assert from 'node:assert/strict'
import { chromium } from 'playwright'
import { learner, verifyBinding } from './live-fixtures.ts'

const url = process.env.COURSES_ORIGIN
assert(url === 'http://127.0.0.1:18850' && process.env.COURSES_MV_TEST === '1')
const db = new URL(process.env.COURSES_DSN!)
assert(db.hostname === '127.0.0.1' && (['19369', '18849'].includes(db.port) || (process.env.COURSES_TTS_ISOLATED==='1' && db.port==='19549')))
assert(process.env.COURSES_ENGINE === 'reference')
declare global {
  interface Window { micOpens: number; stopped: number; audibleFrames: number }
}
const browser = await chromium.launch({ channel: 'chrome', args: ['--use-fake-device-for-media-stream'] })
try {
  for (const slow of ['progress', 'enrollment']) {
    const page = await browser.newPage()
    page.setDefaultTimeout(45000)
    await page.addInitScript(() => {
      window.micOpens = window.stopped = window.audibleFrames = 0
      navigator.mediaDevices.getUserMedia = async () => {
        window.micOpens++
        return new AudioContext().createMediaStreamDestination().stream
      }
      const start = AudioBufferSourceNode.prototype.start
      AudioBufferSourceNode.prototype.start = function (...args) {
        start.apply(this, args)
        window.audibleFrames++
      }
      const stop = AudioBufferSourceNode.prototype.stop
      AudioBufferSourceNode.prototype.stop = function (...args) {
        stop.apply(this, args)
        window.stopped++
      }
    })
    let root = '', feedback = 0, issued = 0, requests = 0
    const operations = new Set<string>()
    page.on('response', (r) => {
      const path = new URL(r.url()).pathname
      if (/\/enrollments\/[^/]+$/.test(path)) root = r.url()
      if (path.endsWith('/submissions')) issued++
      if (path.endsWith('/feedback-deliveries')) {
        feedback++
        operations.add(r.request().postDataJSON().operationId)
      }
    })
    const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
    await page.goto(url)
    await page.getByLabel('Ключ доступа').fill(learner())
    await click('Войти')
    await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
    await click('Начать')
    await page.locator('textarea:enabled').waitFor()
    assert(root)
    verifyBinding(root.split('/').at(-1)!)
    const toggle = page.getByTestId('auto-speak')
    if ((await toggle.getAttribute('aria-pressed')) !== 'true') await toggle.click()
    const target = root + (slow === 'progress' ? '/progress' : '')
    const before = await page.request.get(target, { headers: { 'X-Course-Protocol': 'course.v2' } })
    assert(before.ok())
    let sent = false
    await page.route(target, async route => {
      requests++
      if (sent) return route.continue()
      sent = true
      // Hold this side of the pair until the worker has confirmed.
      for (let i = 0; i < 300; i++) {
        const r = await page.request.get(root)
        if ((await r.json()).feedback) break
        await page.waitForTimeout(50)
      }
      await route.fulfill({ response: before })
    })
    const answer = 'Could I get a cup of tea, please?'
    await page.getByLabel('Ваш ответ').fill(answer)
    await click('Отправить')
    await page.getByTestId('teacher-feedback').waitFor()
    const accepted = page.getByTestId('accepted-answer')
    assert((await accepted.innerText()).includes('текст'))
    assert.equal(await accepted.locator('strong').innerText(), answer)
    await page.waitForFunction(() => window.audibleFrames > 0)
    assert(requests >= 2 && issued === 1 && feedback === 1 && operations.size === 1)
    assert.equal(await page.evaluate(() => window.micOpens), 0)
    const interrupt = page.getByTestId('interrupt-feedback')
    assert((await interrupt.innerText()).includes('Перебить'))
    await interrupt.click()
    await page.getByRole('button', { name: 'Выключить микрофон' }).waitFor()
    assert.equal(await page.evaluate(() => window.micOpens), 1)
    assert((await page.evaluate(() => window.stopped)) > 0)
    await click('Выключить микрофон')
    await page.getByLabel('Реплика в роли').waitFor()
    assert.equal(issued, 1)
    console.log('PASS delayed', slow, 'single verdict, explicit microphone interruption')
    await page.close()
  }
} finally {
  await browser.close()
}
