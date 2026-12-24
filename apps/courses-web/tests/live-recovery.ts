/** S2/S5/S6/S7 and L12 on isolated Reference. No device audio, credentials or transcripts in output. */
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import assert from 'node:assert/strict'
import { chromium, type Page } from 'playwright'
import { learner, verifyBinding } from './live-fixtures'
import { reference } from './live-timing'
import type { DTO } from '@persea/courses-contracts'
const origin = process.env.COURSES_ORIGIN
const db = new URL(process.env.COURSES_DSN!)
assert(origin === 'http://127.0.0.1:18850' && process.env.COURSES_MV_TEST === '1')
assert(db.hostname === '127.0.0.1' && db.port === '18849' && process.env.COURSES_ENGINE === 'reference')
const directory = mkdtempSync(join(tmpdir(), 'persea-recovery-'))
function fragment(text: string, voice = 'Samantha') {
  const path = join(directory, 'part.aiff')
  execFileSync('say', ['-v', voice, '-r', '145', '-o', path, text])
  const bytes = execFileSync('ffmpeg', [
    '-loglevel',
    'error',
    '-i',
    path,
    '-f',
    's16le',
    '-ar',
    '48000',
    '-ac',
    '1',
    'pipe:1',
  ])
  const { start, end } = reference(new Int16Array(bytes.buffer, bytes.byteOffset, bytes.length / 2))
  return bytes.subarray(Math.round(start * 48) * 2, (Math.round(end * 48) + 1) * 2)
}
function audit(eid: string, total: number, operation?: string, hidden = 0) {
  execFileSync(
    '.venv/bin/python',
    [
      '-c',
      `
import sys,json
from services.courses.storage import connect
eid,total,op,hidden=json.load(sys.stdin)
with connect() as db:
 rows=db.execute("select op from verdicts where eid=%s",(eid,)).fetchall()
 assert len(rows)==total and (not op or rows.count((op,))==1)
 turns=db.execute("select status,op,transcript_hash from input_turns where eid=%s",(eid,)).fetchall()
 assert [t[1] for t in turns if t[1]]==([op] if op else [])
 assert sum(s=='discarded' and not digest for s,_,digest in turns)>=hidden
`,
    ],
    { input: JSON.stringify([eid, total, operation, hidden]), stdio: 'pipe' },
  )
}
const auto = 'Автоматически',
  review = 'С проверкой',
  tea = 'Could I get a cup of tea, please?'
const button = (page: Page, name: string) => page.getByRole('button', { name, exact: true })
async function mode(page: Page, name: string) {
  await button(page, name).click()
  await page.getByRole('button', { name, pressed: true }).waitFor()
}
async function twin(page: Page) {
  const pending = page.waitForEvent('popup')
  await page.evaluate(() => {
    window.open(location.href, '_blank')
  })
  const tab = await pending
  await tab.getByTestId('auto-speak').waitFor()
  return tab
}
type Fault = 'mic' | 'stt' | 'tts' | 'drop' | 'late' | ''
declare global {
  interface Window {
    recovery: {
      fault: Fault
      dropped: boolean
      disconnect?: () => void
      release?: () => void
      pcm: string
      rate: number
      at: number
    }
  }
}
async function install(page: Page) {
  await page.addInitScript(() => {
    const state: Window['recovery'] = (window.recovery = {
      fault: '',
      dropped: false,
      pcm: '',
      rate: 48000,
      at: 0,
    })
    navigator.mediaDevices.getUserMedia = async () => {
      if (state.fault === 'mic') throw new DOMException('Denied', 'NotAllowedError')
      const ctx = new AudioContext({ sampleRate: 48000 })
      await ctx.resume()
      const stream = ctx.createMediaStreamDestination()
      const data = new Int16Array(Uint8Array.from(atob(state.pcm), (x) => x.charCodeAt(0)).buffer)
      const src = ctx.createBufferSource()
      src.buffer = ctx.createBuffer(1, data.length, state.rate)
      const channel = src.buffer.getChannelData(0)
      for (let i = 0; i < data.length; i++) channel[i] = data[i] / 32768
      src.connect(stream)
      state.at = performance.now() + 950
      src.start(ctx.currentTime + 0.95)
      src.onended = () => setTimeout(() => void ctx.close(), 12000)
      return stream.stream
    }
    window.WebSocket = class extends WebSocket {
      constructor(url: string | URL, protocols?: string | string[]) {
        super(url, protocols)
        this.addEventListener('message', (event) => {
          if (typeof event.data !== 'string') return
          const type = JSON.parse(event.data).type
          if ((state.fault === 'drop' || state.fault === 'late') && type === 'course.v2.final') {
            event.stopImmediatePropagation()
            state.dropped = true
            state.disconnect = () => this.close()
            state.release = () => {
              state.fault = ''
              this.dispatchEvent(new MessageEvent('message', { data: event.data }))
            }
          }
          if (
            (state.fault === 'tts' && type === 'course.v2.speaking') ||
            (state.fault === 'stt' && type === 'course.v2.start')
          ) {
            event.stopImmediatePropagation()
            const data = JSON.stringify({ type: 'course.v2.error', code: state.fault })
            state.dropped = true
            this.dispatchEvent(new MessageEvent('message', { data }))
          }
        })
      }
    }
  })
}
async function check(kind: string) {
  const browser = await chromium.launch({ channel: 'chrome', args: ['--use-fake-device-for-media-stream'] })
  let stage = 'login',
    starts = 0,
    finals = 0,
    accepted = 0,
    frames = 0,
    played = 0,
    hidden = 0,
    ends = 0,
    errors = 0
  const intents: string[] = []
  try {
    const page = await browser.newPage()
    page.setDefaultTimeout(18000)
    await install(page)
    let eid = '',
      op = '',
      text = '',
      latest: DTO['Progress'] | undefined
    const click = (name: string) => button(page, name).click()
    const field = page.getByLabel('Ваш ответ')
    const off = () => page.getByText('Микрофон выключен').waitFor()
    const ready = () => page.locator('textarea:enabled').waitFor()
    const fault = (name: Fault) =>
      page.evaluate((f) => {
        window.recovery.fault = f
        window.recovery.dropped = false
      }, name)
    async function speak(pcm: Buffer, rate = 48000) {
      await page.evaluate((p) => Object.assign(window.recovery, p) && true, {
        pcm: pcm.toString('base64'),
        rate,
      })
      await click('Говорить')
      await page.getByText('Микрофон включён', { exact: true }).waitFor()
    }
    page.on('response', async (r) => {
      const match = new URL(r.url()).pathname.match(/\/enrollments\/([^/]+)$/)
      if (match && r.ok()) eid = match[1]
      if (r.ok() && r.url().endsWith('/progress')) latest = await r.json().catch(() => undefined)
    })
    const chunks: Buffer[] = []
    let rate = 0
    page.on('websocket', (ws) => {
      ws.on('framesent', ({ payload }) => {
        if (
          typeof payload === 'string' &&
          ['course.v1.played', 'course.v2.played'].includes(JSON.parse(payload).type)
        )
          played++
      })
      ws.on('framereceived', ({ payload }) => {
        if (typeof payload !== 'string') return
        const e = JSON.parse(payload)
        if (e.type === 'course.v2.audioEnd') ends++
        if (e.type === 'course.v2.error' || e.type === 'course.v2.interrupted') errors++
        if (e.type === 'course.v2.audio') {
          frames++
          chunks.push(Buffer.from(e.pcm, 'base64'))
          rate = e.sampleRate
        }
        if (e.type === 'course.v2.start') starts++
        if (e.type !== 'course.v2.final') return
        finals++
        intents.push(e.decision.intent || e.decision.status)
        if (!e.text) hidden++
        text = e.text
        if (e.decision.operationId) {
          accepted++
          op = e.decision.operationId
        }
      })
    })
    await page.goto(origin!)
    await page.getByLabel('Ключ доступа').fill(learner())
    await click('Войти')
    await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
    await click('Начать')
    await ready()
    await page.getByTestId('auto-speak').waitFor()
    assert(eid)
    verifyBinding(eid)
    stage = kind
    if (kind === 'S2') {
      await field.fill(tea)
      await click('Отправить')
      await click('Дальше')
      await ready()
      await mode(page, auto)
      const first = fragment('Can I have one')
      await speak(Buffer.concat([first, Buffer.alloc(800 * 96), fragment('Sorry, two towels, please?')]))
      await page.waitForFunction((ms) => performance.now() - window.recovery.at >= ms, first.length / 96 + 60)
      await mode(page, review)
      assert((await page.evaluate(() => performance.now() - window.recovery.at)) < first.length / 96 + 800)
      await off()
      await ready()
      assert.equal(starts, 1)
      assert.equal(finals, 1)
      assert.equal(accepted, 0)
      assert(/\b(one|1)\b.*\b(two|2)\b/i.test(text) && text === (await field.inputValue()))
      audit(eid, 1)
    } else if (kind === 'S6' || kind === 'S7') {
      await mode(page, auto)
      const tab = kind === 'S6' ? await twin(page) : page
      await fault(kind === 'S6' ? 'late' : 'drop')
      await speak(fragment(tea))
      if (kind === 'S6') {
        await page.getByText('Слушаю…', { exact: true }).waitFor()
        await mode(tab, review)
      }
      await page.waitForFunction(() => window.recovery.dropped)
      assert.equal(finals, 1)
      if (kind === 'S6') {
        assert.equal(accepted, 0)
        await tab.getByLabel('Ваш ответ').fill(tea)
        await button(tab, 'Отправить').click()
        await button(tab, 'Дальше').click()
        await tab.locator('textarea:enabled').waitFor()
        await page.evaluate(() => window.recovery.release?.())
        await page.reload()
        await ready()
        assert.equal(await field.inputValue(), '')
        await off()
        audit(eid, 1)
      } else {
        assert(accepted === 1 && op)
        await mode(page, review)
        await page.context().setOffline(true)
        await page.evaluate(() => window.recovery.disconnect?.())
        await page.waitForTimeout(400)
        await page.context().setOffline(false)
        await page.reload()
        await button(page, 'Дальше').waitFor()
        await off()
        await page.waitForLoadState('networkidle')
        assert.equal(latest?.attempts.length, 1)
        assert(latest?.attempts[0].operationId === op)
        audit(eid, 1, op)
      }
    } else if (kind.startsWith('S5')) {
      if (kind.endsWith('auto')) await mode(page, auto)
      if (kind.includes('short')) {
        const repeat = kind.includes('repeat')
        await speak(fragment(repeat ? 'Повтори' : 'Стоп', 'Milena'))
        await off()
        await ready()
        assert.equal(accepted, 0)
        assert.equal(hidden, 0)
        assert.deepEqual(intents, [repeat ? 'repeat' : 'ignore'])
        audit(eid, 0)
      } else if (kind.includes('echo')) {
        // Capture authentic output, then inject its beginning into the microphone on replay.
        await click('Озвучить')
        await button(page, 'Остановить').waitFor()
        await button(page, 'Озвучить').waitFor()
        assert(frames && played && rate)
        await speak(Buffer.concat(chunks), rate)
        await click('Озвучить')
        await off()
        assert.equal(finals, 1)
        assert.equal(hidden, 1)
      } else {
        for (const [utterance, expected] of [
          ['Как сказать полотенце?', 'explain'],
          ['Повтори', 'repeat'],
          ['Повтори условие ещё раз пожалуйста', 'repeat'],
          ['Стоп', 'ignore'],
          [tea, 'ignore'],
        ]) {
          stage = kind + '-' + expected + (utterance === tea ? '-guest' : '')
          await speak(fragment(utterance, utterance === tea ? 'Daniel' : 'Milena'))
          await off()
          await ready()
          assert.equal(accepted, 0)
          if (utterance === tea) assert(!text && !(await field.inputValue()))
          if (await field.inputValue()) await click('Отменить')
        }
        // A short, unverified utterance may be discarded by the speaker guard.
        assert.deepEqual(intents.slice(2), ['repeat', 'ignore', 'ignore'])
        assert.equal(intents[0], 'explain')
        assert(['repeat', 'ignore'].includes(intents[1]))
      }
      assert.equal(accepted, 0)
      audit(eid, 0, undefined, hidden)
    } else if (kind === 'rollback') {
      await mode(page, auto)
      await page.getByTestId('auto-speak').click()
      await field.fill(tea)
      await page.route('**/lesson/live-capabilities', (route) =>
        route.fulfill({ status: 404, json: { code: 'not_found' } }),
      )
      await page.evaluate(() => window.dispatchEvent(new Event('focus')))
      await page.getByTestId('auto-speak').waitFor({ state: 'detached' })
      assert.equal(await field.inputValue(), tea)
      assert.equal(await button(page, auto).getAttribute('aria-pressed'), 'true')
      await off()
      audit(eid, 0)
      await click('Отправить')
      await button(page, 'Дальше').waitFor()
      await click('Дальше')
      await ready()
      const socket = page.waitForEvent('websocket')
      await click('Озвучить')
      assert((await socket).url().endsWith('/course.v1'))
      await button(page, 'Остановить').waitFor()
      await button(page, 'Озвучить').waitFor()
      await off()
      assert(played > 0)
      audit(eid, 1)
    } else if (kind === 'L12') {
      stage = 'mic'
      await fault('mic')
      await click('Говорить')
      await page.getByText(/Проверьте микрофон/).waitFor()
      await off()
      await ready()
      stage = 'stt'
      await fault('stt')
      await speak(fragment(tea))
      await off()
      assert(await page.evaluate(() => window.recovery.dropped))
      await ready()
      stage = 'tts'
      await fault('tts')
      await click('Озвучить')
      await page.waitForFunction(() => window.recovery.dropped)
      await ready()
      assert.equal(played, 0)
      await fault('')
      stage = 'tts-recovery'
      await click('Озвучить')
      await button(page, 'Остановить').waitFor()
      await button(page, 'Озвучить').waitFor()
      assert(played > 0)
      stage = 'message-outage'
      await click('Лично')
      const personal = page.getByLabel('Личное сообщение')
      await personal.fill('Hello')
      await page.route(
        '**/lesson/messages',
        (route) => route.fulfill({ status: 503, json: { code: 'unavailable' } }),
        { times: 1 },
      )
      const failed = page.waitForResponse((r) => r.url().endsWith('/messages') && r.status() === 503)
      await click('Отправить')
      await failed
      await page.reload()
      await ready()
      await page.locator('summary').filter({ hasText: 'Настройки' }).click()
      await Promise.all([
        page.waitForResponse((r) => r.url().endsWith('/settings') && r.ok()),
        page.getByLabel('Использовать память').click(),
      ])
      await page.locator('.preferences input:not(:checked)').waitFor()
      await page.locator('summary').filter({ hasText: 'Настройки' }).click()
      await click('Задание')
      await off()
      await field.fill(tea)
      stage = 'assessment-network'
      await page.route('**/progress', (route) => route.abort('failed'), { times: 1 })
      const pending = page.waitForEvent('requestfailed', (r) => r.url().endsWith('/progress'))
      await click('Отправить')
      await pending
      await page.reload()
      await button(page, 'Дальше').waitFor()
      await off()
      await page.waitForLoadState('networkidle')
      assert.equal(latest?.attempts.length, 1)
      audit(eid, 1)
    } else if (kind === 'L12-revoke') {
      await click('Лично')
      const personal = page.getByLabel('Личное сообщение')
      await personal.fill('Tell me a short story about visiting a new city. Use four sentences in English.')
      const posted = page.waitForResponse((r) => r.url().endsWith('/messages'), { timeout: 65000 })
      await click('Отправить')
      const reply = await posted
      assert(reply.ok() && (await reply.json()).memoryState === 'ready')
      await page.locator('.dialogue p:last-child').waitFor()
      const other = await twin(page)
      await other.locator('summary').filter({ hasText: 'Настройки' }).click()
      const memory = other.getByLabel('Использовать память')
      assert(await memory.isChecked())
      await click('Озвучить')
      await button(page, 'Остановить').waitFor()
      for (let i = 0; i < 125 && !played; i++) await page.waitForTimeout(40)
      assert(played && frames && !ends && !errors)
      await Promise.all([
        other.waitForResponse((r) => r.url().endsWith('/settings') && r.ok()),
        memory.click(),
      ])
      const cutoff = frames
      await page.waitForTimeout(1800)
      assert.equal(frames, cutoff)
      assert(errors > 0 && ends === 0)
      assert(!(await button(page, 'Остановить').isVisible()))
      await page.reload()
      await off()
      audit(eid, 0)
    } else throw Error('unknown case')
    stage = 'pass'
  } catch (e) {
    stage +=
      '-' +
      (e instanceof Error ? e.name : 'failure') +
      '-' +
      (e instanceof Error ? e.stack?.match(/live-recovery.ts:(\d+)/)?.[1] : '')
    process.exitCode = 1
  } finally {
    await browser.close()
    console.log(
      JSON.stringify({
        kind,
        stage,
        starts,
        finals,
        accepted,
        frames,
        played,
        hidden,
        ends,
        errors,
        intents,
      }),
    )
  }
}
try {
  for (const group of (
    process.env.LIVE_RECOVERY ||
    'S2,S6,S7,S5-review,S5-auto,S5-echo-review,S5-echo-auto,L12,L12-revoke,rollback'
  ).split(','))
    await check(group)
} finally {
  rmSync(directory, { recursive: true, force: true })
}
