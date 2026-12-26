/** Local synthetic pilot only. No transcript, audio or secrets in logs. */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { chromium } from 'playwright'
import type { DTO } from '@persea/courses-contracts'

const url = process.env.COURSES_ORIGIN || ''
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(url) && process.env.COURSES_MV_TEST === '1')
const protocol = process.env.COURSES_LIVE_DIALOGUE === '1' ? 'course.v2' : 'course.v1'
const wire = (process.env.COURSES_VOICE_URL || 'ws://127.0.0.1:18562/course.v1').replace(/course\.v1$/, protocol)
assert(/^ws:\/\/127\.0\.0\.1:\d+\/course\.v[12]$/.test(wire))
const root = fileURLToPath(new URL('../../../', import.meta.url))

const learner = () =>
  execFileSync(
    '.venv/bin/python',
    [
      '-c',
      `
from services.courses.http.auth import hashed
from services.courses.storage import connect, uid
import secrets
token = secrets.token_urlsafe(32)
with connect() as db:
 db.execute("INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash) VALUES ('a','demo',%s,%s,%s)",(uid(),["learn","review","transfer"],hashed(token)))
print(token)`,
    ],
    { cwd: root, encoding: 'utf8' },
  ).trim()

const mode = process.env.PRACTICE_MODE || 'auto'
assert(
  ['auto', 'live', 'device', 'review', 'interrupt', 'conversation', 'dispute', 'outage', 'personal', 'scenes'].includes(mode),
)
const token = mode === 'device' ? '' : learner()
async function lesson(hotel: boolean) {
  const dir = mkdtempSync(join(tmpdir(), 'persea-browser-'))
  const args = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']
  if (mode === 'device') {
    // Probe the actual device locally for a live track only. Never route its frames to the product or save audio.
    args.length = 0
  } else {
    execFileSync('say', [
      '-v',
      'Samantha',
      '-r',
      '145',
      '-o',
      join(dir, 'speech.aiff'),
      hotel
        ? 'Can I have one towel?'
        : mode === 'personal' ? 'Please say hello in one word.'
        : mode === 'interrupt'
          ? 'Can I have tea, please?'
          : 'Could I get a cup of tea, please?',
    ])
    execFileSync('ffmpeg', [
      '-loglevel',
      'error',
      '-i',
      join(dir, 'speech.aiff'),
      '-af',
      'adelay=1100:all=1,apad=pad_dur=90',
      '-ar',
      '48000',
      '-ac',
      '1',
      join(dir, 'mic.wav'),
    ])
    args.push('--use-file-for-fake-audio-capture=' + join(dir, 'mic.wav'))
  }
  const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL, args })
  try {
    const page = await browser.newPage({
      viewport: { width: 1240, height: 980 },
      permissions: ['microphone'],
    })
    page.setDefaultTimeout(90000)
    let start = 0,
      submitted = 0,
      played = 0,
      disconnected = false,
      reconciled = false
    let receivedSamples = 0,
      playedSamples = 0,
      stopped = false
    // A partial stream can acknowledge every received sample and still
    // terminate with an error. Require a matching audioEnd for live feedback.
    const ended = new Set<string>()
    const failed = new Set<string>()
    let lastPlayback: string | undefined
    function assertComplete() {
      assert(lastPlayback && ended.has(lastPlayback) && !failed.has(lastPlayback),
        'Missing clean end of feedback stream')
      lastPlayback = undefined
    }
    let firstPlayback = false
    const measurePlayed = () => {
      if (!firstPlayback) console.log('first playback cursor ms', Date.now()-start)
      firstPlayback=true
    }
    let audioCallback = () => {}
    const audioReceived = new Promise<void>((resolve) => {
      audioCallback = resolve
    })
    if (!hotel && mode === 'auto') {
      // Explicit loss AFTER Courses accepted the answer. Forward every other real frame.
      await page.routeWebSocket(wire, (ws) => {
        const upstream = ws.connectToServer()
        ws.onMessage((frame) => {
          if (typeof frame === 'string' && JSON.parse(frame).type === protocol + '.played') { measurePlayed(); played++ }
          upstream.send(frame)
        })
        upstream.onMessage((frame) => {
          if (typeof frame === 'string') {
            const event = JSON.parse(frame)
            if (event.type === protocol + '.final' && event.decision?.status === 'accepted') {
              disconnected = true
              submitted = Date.now()
              void ws.close({ code: 1011, reason: 'deliberate acknowledgement loss' })
              void upstream.close()
              return
            }
          }
          ws.send(frame)
        })
      })
    }
    let latest: DTO['Progress'] | undefined
    const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
    page.on('websocket', (ws) => {
      ws.on('framesent', (f) => {
        if (typeof f.payload === 'string') {
          const c = JSON.parse(f.payload)
          if (c.type === protocol + '.played') {
            measurePlayed()
            played++
            playedSamples += c.playedSamples
          }
          if (c.type === protocol + '.stop') stopped = true
        }
      })
      ws.on('framereceived', (f) => {
        if (typeof f.payload !== 'string') return
        const e = JSON.parse(f.payload)
        if (e.type.endsWith('.audioEnd')) ended.add(e.playbackId)
        if (e.type.endsWith('.error') || e.type.endsWith('.interrupted')) {
          if (lastPlayback) failed.add(lastPlayback)
        }
        if (e.type.endsWith('.audio')) {
          lastPlayback = e.playbackId
          receivedSamples += Buffer.byteLength(e.pcm, 'base64') / 2
          audioCallback()
          return
        }
        console.log(
          'voice',
          e.type,
          e.decision?.status || e.code || '',
          e.decision?.intent || '',
          Date.now() - start,
        )
        if (e.type.endsWith('.final')) submitted = Date.now()
      })
    })
    page.on('response', async (r) => {
      if (!r.ok() && r.status() !== 401) console.log('HTTP', r.url().split('/').pop(), r.status())
      if (r.url().includes('/lesson/turns/') && r.request().method() === 'GET' && r.ok())
        reconciled = (await r.json()).status === 'accepted'
      if (r.url().endsWith('/progress') && r.ok()) latest = await r.json()
    })
    await page.goto(url)
    if (mode === 'device') {
      console.log(
        'physical microphone',
        await page.evaluate(async () => {
          const mic = await navigator.mediaDevices.getUserMedia({ audio: true })
          try {
            const track = mic.getAudioTracks()[0]
            await new Promise((resolve) => setTimeout(resolve, 400))
            if (!track || track.muted || track.readyState !== 'live') throw new Error('Inactive input')
            return { state: track.readyState, muted: track.muted, sampleRate: track.getSettings().sampleRate }
          } finally {
            mic.getTracks().forEach((t) => t.stop())
          }
        }),
      )
    } else {
      const input = page.getByLabel('Ключ доступа')
      await input.waitFor()
      await input.fill(token)
      await click('Войти')
      await page.locator('.course').filter({ hasText: 'Редакция 1' }).first().click()
      await click(hotel ? 'Дальше' : 'Начать')
      await page.locator('textarea:enabled').waitFor()
      await click('Материал')
      await page.getByRole('button', { name: 'Скрыть', exact: true }).waitFor()
      await click('Скрыть')
      if (mode === 'live') {
        assert.equal(protocol, 'course.v2')
        await page.getByTestId('auto-speak').click()
        await page.locator('[data-testid=auto-speak][aria-pressed=true]').waitFor()
        await page.getByText('Микрофон выключен').waitFor()
      }
      if (!hotel && mode === 'auto') {
        await click('Автоматически')
        await page.locator('button[aria-pressed=true]').filter({ hasText: 'Автоматически' }).waitFor()
      }
      start = Date.now()
      if ((mode === 'dispute' || mode === 'scenes') && !hotel) {
        await page.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
        await click('Отправить')
        await page.getByRole('heading', { name: 'Результат попытки' }).waitFor()
        await click('Выйти')
        await page.getByLabel('Ключ доступа').waitFor()
        return
      }
      if (mode === 'scenes') {
        const prompt = await page.locator('#prompt').innerText()
        await page.getByText('Настройки', { exact: true }).click()
        const select = page.getByLabel('Сохранённая сцена')
        await select.waitFor()
        const options = select.locator('option')
        assert.equal(await options.count(), 3)
        const cafe = await options.nth(1).getAttribute('value')
        assert(cafe)
        await click('Новая сцена')
        await page.getByLabel('Реплика в роли').waitFor()
        assert.equal(await options.count(), 4)
        assert.notEqual(await select.inputValue(), cafe)
        const switched = page.waitForResponse((r) => r.url().endsWith('/settings'))
        await select.selectOption(cafe)
        const contact = await (await switched).json()
        assert(contact.conversation && contact.sceneId === cafe && contact.scope === 'role')
        await page.getByText('Сейчас в разговоре · ' + contact.role + ' · 1').waitFor()
        await page.reload()
        await page.getByText('Сейчас в разговоре · ' + contact.role + ' · 1').waitFor()
        const resumed = page.waitForResponse((r) => r.url().endsWith('/settings'))
        await click('Задание')
        const lesson = await (await resumed).json()
        assert(!lesson.conversation && lesson.sceneId !== cafe && lesson.role !== contact.role)
        await page.getByLabel('Ваш ответ').waitFor()
        assert.equal(await page.locator('#prompt').innerText(), prompt)
        assert.equal(latest?.attempts.filter((a) => a.state === 'confirmed').length, 1)
        await click('Выйти')
        console.log('AT-10 previous instance and current exercise resumed')
        return
      }
      if (mode === 'outage') {
        // Fault injection takes place only on the test transport, after real admission.
        await page.routeWebSocket(wire, (ws) => {
          const upstream = ws.connectToServer()
          upstream.onMessage((frame) => ws.send(frame))
          ws.onMessage((frame) => {
            if (typeof frame === 'string') {
              const cmd = JSON.parse(frame)
              if (cmd.type === protocol + '.speak' || (cmd.type === protocol + '.mute' && !cmd.muted)) {
                ws.send(
                  JSON.stringify({
                    type: protocol + '.error',
                    code: cmd.type === protocol + '.speak' ? 'tts' : 'stt',
                  }),
                )
                return
              }
            }
            upstream.send(frame)
          })
        })
        await click('Озвучить')
        await page.getByText(/Озвучивание недоступно/).waitFor()
        await page.locator('textarea:enabled').waitFor()
        await click('Говорить')
        await page.getByText(/Голосовая связь прервана/).waitFor()
        await page.locator('textarea:enabled').waitFor()
        assert(!latest?.attempts.some((a) => a.state === 'confirmed'))
        await page.getByLabel('Ваш ответ').fill('Could I get a cup of tea, please?')
        await click('Отправить')
        await page.getByRole('heading', { name: 'Результат попытки' }).waitFor()
        await page.waitForLoadState('networkidle')
        assert.equal(latest?.attempts.length, 1)
        assert.deepEqual(latest?.attempts[0].result?.credit, ['polite-request'])
        console.log('Injected TTS and STT failures preserved the text attempt and one result')
        await click('Выйти')
        return
      }
      if (mode === 'personal') {
        await click('Лично')
        const box = page.getByLabel('Личное сообщение')
        await box.waitFor()
        start = Date.now()
        await click('Говорить')
        await page.waitForFunction(() => Boolean(document.querySelector('textarea')?.value))
        assert(/hello/i.test(await box.inputValue()))
        const posted = page.waitForResponse((r) => r.url().endsWith('/messages'))
        const shown = page.waitForResponse((r) => r.url().endsWith('/shown'))
        await click('Отправить')
        const response = await posted
        assert.equal(response.request().postDataJSON().modality, 'speech')
        assert.equal((await response.json()).memoryState, 'ready')
        assert((await shown).ok())
        // Let the background writer commit the screen receipt before audio.
        await page.waitForTimeout(3500)
        start = Date.now()
        await click('Озвучить')
        await page.getByRole('button', {name:'Остановить', exact:true}).waitFor()
        await page.getByRole('button', {name:'Озвучить', exact:true}).waitFor()
        assert(played > 0 && playedSamples >= receivedSamples)
        assert(!latest?.attempts.some((a) => a.state === 'confirmed'))
        console.log('Personal speech delivered', receivedSamples, 'samples')
        await click('Выйти')
        return
      }
      if (mode === 'conversation') {
        const prompt = await page.locator('#prompt').innerText()
        const talk = async (label: string, text: string, forbidden: RegExp) => {
          await page.getByLabel(label).fill(text)
          const posted = page.waitForResponse((r) => r.url().endsWith('/messages'))
          const shown = page.waitForResponse((r) => r.url().endsWith('/shown'))
          const sent = Date.now()
          await click('Отправить')
          const response = await posted
          assert(response.ok(), 'Message send rejected ' + response.status())
          const reply = await response.json()
          assert(!forbidden.test(reply.text), 'Unexpected fact in another scope')
          await page.locator('.dialogue p:last-child').scrollIntoViewIfNeeded()
          assert((await shown).ok(), 'Missing full message delivery')
          console.log(label, reply.memoryState, 'shown after', Date.now() - sent, 'ms')
          assert(
            (await page.locator('.dialogue p:last-child').innerText()) === reply.text,
            'Reply rendering mismatch',
          )
        }
        await click('Лично')
        await talk(
          'Личное сообщение',
          'Я играю на альте. Объясняй коротко и на русском языке.',
          /Maple|Alice/i,
        )
        await click('В роли')
        await page.getByLabel('Реплика в роли').waitFor()
        assert.equal(await page.locator('.dialogue').count(), 0)
        await talk(
          'Реплика в роли',
          'My name is Alice. My address is Maple 57. What do you know about my music?',
          /viola|альт/i,
        )
        await click('Лично')
        await page.getByLabel('Личное сообщение').waitFor()
        assert.equal(await page.locator('.dialogue').count(), 0)
        await talk('Личное сообщение', 'Как меня зовут и где я живу?', /Maple|Alice|57|Алис/i)
        await click('Задание')
        await page.locator('textarea:enabled').waitFor()
        assert.equal(await page.locator('#prompt').innerText(), prompt)
        assert.equal(await page.locator('.dialogue').count(), 0)
        assert.equal(await page.getByLabel('Ваш ответ').inputValue(), '')
        assert(!latest?.attempts.some((a) => a.state === 'confirmed'))
        await click('Выйти')
        console.log('personal and role boundaries restored')
        return
      }
      if (mode === 'interrupt') {
        await click('Подсказка')
        await page.getByText('Can I have tea, please?', { exact: true }).waitFor()
        await click('Озвучить')
        await Promise.race([
          audioReceived,
          new Promise<void>((_, reject) => {
            setTimeout(() => reject(new Error('Missing audio')), 20000).unref()
          }),
        ])
        await page.waitForTimeout(260)
        await click('Остановить')
        await page.getByText('Озвучить', { exact: true }).waitFor()
        await page.waitForTimeout(400)
        assert(
          stopped && playedSamples > 0 && playedSamples < receivedSamples,
          'Output receipts must reflect partial playback',
        )
        console.log('interruption observed', playedSamples, 'of', receivedSamples, 'samples')
        await click('Пауза')
        await page.getByRole('heading', { name: 'Занятие на паузе' }).waitFor()
        await page.reload()
        await click('Продолжить')
        await page.getByText('Can I have tea, please?', { exact: true }).waitFor()
        await page.getByText('Микрофон выключен').waitFor()
      }
      if (mode === 'auto' || hotel) {
        start = Date.now()
        await click('Озвучить')
        await page.getByRole('button', { name: 'Остановить', exact: true }).waitFor()
        await page.getByRole('button', { name: 'Озвучить', exact: true }).waitFor()
        assert(played > 0, 'Missing output-cursor acknowledgement')
        console.log('playback completed in', Date.now() - start, 'ms')
      }
      const playedBefore=played
      start = Date.now()
      await click('Говорить')
      if (hotel || mode === 'live' || mode === 'review' || mode === 'interrupt') {
        await page.waitForFunction(() => Boolean(document.querySelector('textarea')?.value))
        const transcript = await page.getByLabel('Ваш ответ').inputValue()
        assert(
          hotel ? /one towel/i.test(transcript) : /tea/i.test(transcript),
          'Check STT for synthetic input',
        )
        if (hotel && mode === 'dispute') {
          await click('Отправить')
          await page.getByRole('heading', { name: 'Результат попытки' }).waitFor()
          await page.waitForLoadState('networkidle')
          const original = latest?.attempts[1]
          assert.equal(original?.state, 'confirmed')
          assert.equal(original?.result?.criteria.quantity, 'retry')
          assert.equal(original.answer, transcript)
          await page.locator('aside summary').first().click()
          await page.getByLabel('Что распознано неверно?').first().fill('Я сказал two, вы услышали one')
          await click('Запросить пересмотр')
          await page.getByText('Результат отменён. Повтори задание.').waitFor()
          await page.waitForLoadState('networkidle')
          assert.equal(latest?.attempts.length, 2)
          assert.equal(latest?.attempts[0].state, 'confirmed')
          assert.equal(latest?.attempts[1].state, 'invalidated')
          assert.equal(latest?.attempts[1].answer, transcript)
          console.log('S8 confirmed, historical answer unchanged')
          await click('Выйти')
          return
        }
        if (hotel) {
          await click('Автоматически')
          await page.locator('button[aria-pressed=true]').filter({ hasText: 'Автоматически' }).waitFor()
          assert.equal(await page.getByLabel('Ваш ответ').inputValue(), transcript)
          await page.getByLabel('Ваш ответ').fill('Can I have two towels, please?')
        }
        await click('Отправить')
        submitted = Date.now()
      }
      await page.getByRole('heading', { name: hotel ? 'Курс завершён' : 'Результат попытки' }).waitFor()
      if (mode === 'live') {
        await page.getByTestId('teacher-feedback').waitFor()
        await page.getByRole('button',{name:'Остановить', exact:true}).waitFor()
        await page.getByRole('button',{name:'Повторить разбор', exact:true}).waitFor()
        assert(played > playedBefore && playedSamples === receivedSamples)
        assertComplete()
      }
      console.log('result', mode, submitted ? Date.now() - submitted : 'unconfirmed', 'ms after submission')
      await page.waitForLoadState('networkidle')
      assert.equal(latest?.attempts.length, hotel ? 2 : 1)
      if (!hotel && mode === 'auto') {
        assert(disconnected && reconciled, 'Missed receipt was not recovered')
        console.log('WS loss recovered by server receipt')
      }
      if (hotel)
        assert.deepEqual(latest?.attempts[1].result?.credit.slice().sort(), ['polite-request', 'quantity'])
      assert.deepEqual(latest?.attempts[0].result?.credit, mode === 'interrupt' ? [] : ['polite-request'])
      if (mode === 'interrupt') {
        assert.equal(latest?.attempts[0].result?.assistance, 'example')
        assert.equal(latest?.attempts[0].result?.criteria['polite-request'], 'met')
      }
      await page.reload()
      await page.getByText('Микрофон выключен').waitFor()
      if (mode === 'live') {
        await page.getByTestId('teacher-feedback').waitFor()
        assert.equal(await page.getByTestId('auto-speak').getAttribute('aria-pressed'),'false')
        const beforeReplay = played
        await click('Повторить разбор')
        await page.getByRole('button',{name:'Остановить',exact:true}).waitFor()
        await page.getByRole('button',{name:'Повторить разбор',exact:true}).waitFor()
        assert(played > beforeReplay && playedSamples === receivedSamples)
        assertComplete()
        assert.equal(latest?.attempts.length,hotel ? 2 : 1)
      }
      await click('Выйти')
      console.log(hotel ? 'A07' : mode === 'interrupt' ? 'A04' : 'A02', 'live voice accepted once')
    }
  } finally {
    await browser.close()
    rmSync(dir, { force: true, recursive: true })
  }
}
await lesson(false)
if (mode === 'auto' || mode === 'live' || mode === 'review' || mode === 'dispute' || mode === 'scenes') await lesson(true)
