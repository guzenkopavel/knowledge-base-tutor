// Local course.v2 playback and dictation. No transcript is submitted to a tutor.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const id = process.env.LAB_VOICE_INTENT_ID
const enrollment = process.env.LAB_VOICE_ENROLLMENT_ID
assert(id || enrollment, 'Set a public intent or enrollment ID of the dedicated test profile')
const profile = process.env.LAB_VOICE_PROFILE || 'Проверка цели'
const course = process.env.LAB_VOICE_COURSE || 'mobile-appsec'
const dir = mkdtempSync(join(tmpdir(), 'persea-course-voice-'))
let browser
try {
  execFileSync('/usr/bin/say', ['-v', 'Milena', '-o', join(dir, 'phrase.aiff'),
    process.env.LAB_VOICE_ENROLLMENT_ID ? 'Please repeat the question.' : 'Хочу заниматься по тридцать минут два раза в неделю.'])
  execFileSync('/usr/bin/afconvert', [join(dir, 'phrase.aiff'), join(dir, 'phrase.wav'),
    '-f', 'WAVE', '-d', 'LEI16@48000'])
  execFileSync('.venv/bin/python', ['-c',
    'import wave,sys; p=sys.argv[1]; w=wave.open(p,"rb"); params=w.getparams(); data=w.readframes(w.getnframes()); w.close(); w=wave.open(p,"wb"); w.setparams(params); w.writeframes(data+b"\\0"*(params.framerate*params.nchannels*params.sampwidth*3)); w.close()',
    join(dir, 'phrase.wav')])
  browser = await chromium.launch({ channel: 'chrome', args: [
    '--use-fake-device-for-media-stream', '--use-file-for-fake-audio-capture=' + join(dir, 'phrase.wav'),
    '--autoplay-policy=no-user-gesture-required',
  ] })
  const context = await browser.newContext({ permissions: ['microphone'] })
  context.setDefaultTimeout(70000)
  const page = await context.newPage()
  const frames = []
  const writes = []
  page.on('websocket', ws => {
    assert(['127.0.0.1', 'localhost'].includes(new URL(ws.url()).hostname))
    assert.equal(new URL(ws.url()).pathname, '/course.v2')
    for (const event of ['framesent', 'framereceived']) ws.on(event, frame => {
      if (typeof frame.payload !== 'string') return
      try { frames.push([event, JSON.parse(frame.payload).type]) } catch { /* audio frame */ }
    })
  })
  page.on('response', r => {
    const path = new URL(r.url()).pathname
    if (path.startsWith('/v2/courses/') && r.request().method() === 'POST')
      writes.push([path.replace(/[0-9a-f-]{36}/g, ':id'), r.status()])
  })
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(enrollment ? origin + '/?learning=1&enrollment=' + encodeURIComponent(enrollment)
    : origin + '/?learning=1&course=' + encodeURIComponent(course) + '&intent=' + encodeURIComponent(id))
  if (enrollment) await page.getByText('Учебный диалог', { exact: true }).waitFor()
  else await page.getByRole('heading', { name: 'Замысел обучения' }).waitFor()
  await page.getByText('Голос и озвучивание').click()
  const speak = page.getByRole('button', { name: /^Озвучить фрагмент 1 ·/ })
  await speak.waitFor()
  await speak.click()
  await page.waitForFunction(() => !!document.querySelector('[aria-label="Голос занятия"]'))
  const until = async fn => {
    for (let n = 0; n < 90; n++) {
      if (fn()) return
      await new Promise(resolve => setTimeout(resolve, 1000))
    }
    throw Error('Voice frame timeout')
  }
  await until(() => frames.some(([e, t]) => e === 'framereceived' && t === 'course.v2.audio'))
  const stop = page.getByRole('button', { name: 'Остановить озвучивание' })
  if (await stop.isVisible()) await stop.click()
  await page.getByRole('button', { name: 'Включить микрофон' }).click()
  try {
    await page.getByRole('button', { name: 'Добавить в форму' }).waitFor()
  } catch (error) {
    const counts = Object.fromEntries([...new Set(frames.map(([direction, type]) => direction + ':' + type))]
      .map(key => [key, frames.filter(([direction, type]) => direction + ':' + type === key).length]))
    console.error('Голосовой статус:', await page.getByRole('region', { name: 'Голос занятия' }).getByRole('status').innerText(),
      'Типы кадров:', counts)
    throw error
  }
  const transcript = await page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue()
  assert(transcript.trim(), 'A server-owned transcript is required')
  await page.getByRole('button', { name: 'Добавить в форму' }).click()
  if (enrollment) {
    const values = await page.locator('textarea').evaluateAll(nodes => nodes.map(n => n.value))
    assert(values.includes(transcript), 'Confirmed transcript must be in a local form')
  } else assert.equal(await page.getByLabel('Ответ или уточнение').inputValue(), transcript)
  assert(!writes.some(([path]) => path.endsWith('/turns') || path.endsWith('/turn')), 'Dictation must not submit a turn')
  assert(frames.some(([, t]) => t === 'course.v2.played'))
  assert(frames.some(([, t]) => t === 'course.v2.final'))
  console.log('course.v2: озвучивание, курсор и серверный черновик проверены. Отправки ответа не было.')
  await context.close()
} finally {
  await browser?.close()
  rmSync(dir, { recursive: true, force: true })
}
