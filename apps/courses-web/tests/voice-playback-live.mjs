// Real local playback and stop receipts. Device notification and TTS failure
// are injected in the browser; neither test claims a physical device change.
import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'
import assert from 'node:assert/strict'

const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
const id = process.env.LAB_VOICE_INTENT_ID
assert(id && /^[0-9a-f-]{36}$/.test(id), 'Set the public intent ID')
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const browser = await chromium.launch({ channel: 'chrome', args: ['--autoplay-policy=no-user-gesture-required'] })
const requests = [], played = [], calls = [], stops = [], interrupted = []
async function until(fn) {
  for (let i = 0; i < 180; i++) {
    if (await fn()) return
    await new Promise(resolve => setTimeout(resolve, 500))
  }
  throw Error('Ожидание голосовой квитанции завершилось по времени')
}
async function pageFor(fail = false) {
  const context = await browser.newContext()
  const page = await context.newPage()
  if (fail) await page.routeWebSocket('**/course.v2', socket => {
    const server = socket.connectToServer()
    socket.onMessage(message => {
      if (typeof message === 'string') {
        const frame = JSON.parse(message)
        if (frame.type === 'course.v2.speak') {
          socket.send(JSON.stringify({ type: 'course.v2.error', requestId: frame.requestId, code: 'tts' }))
          return
        }
      }
      server.send(message)
    })
    server.onMessage(message => socket.send(message))
  })
  page.on('websocket', socket => {
   socket.on('framesent', event => {
    if (typeof event.payload !== 'string') return
    const frame = JSON.parse(event.payload)
    if (frame.type === 'course.v2.open') calls.push(frame.callId)
    if (frame.type === 'course.v2.speak') requests.push(frame.requestId)
    if (frame.type === 'course.v2.stop') stops.push(frame.requestId)
    if (frame.type === 'course.v2.played' && frame.playedSamples > 0) played.push(frame.requestId)
   })
   socket.on('framereceived', event => {
    if (typeof event.payload !== 'string') return
    const frame = JSON.parse(event.payload)
    if (frame.type === 'course.v2.interrupted') interrupted.push(frame.requestId)
   })
  })
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: 'Проверка голосового замысла', exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&course=mobile-appsec&intent=' + id)
  await page.getByText('Голос и озвучивание').click()
  await page.getByRole('button', { name: /^Озвучить фрагмент 1 ·/ }).waitFor()
  return { page, context }
}
try {
  const { page, context } = await pageFor()
  const speak = page.getByRole('button', { name: /^Озвучить фрагмент 1 ·/ })
  await speak.click()
  await until(() => requests.length && played.includes(requests[0]))
  await page.getByRole('button', { name: 'Остановить озвучивание' }).waitFor({ state: 'hidden', timeout: 180000 })
  await speak.click()
  await until(() => requests.length >= 2 && played.includes(requests[1]))
  await page.getByRole('button', { name: 'Остановить озвучивание' }).click()
  await until(() => stops.includes(requests[1]) && interrupted.includes(requests[1]))
  await speak.click()
  await until(() => requests.length >= 3 && played.includes(requests[2]))
  await page.evaluate(() => navigator.mediaDevices.dispatchEvent(new Event('devicechange')))
  await page.getByText(/Аудиоустройство изменилось/).waitFor()
  await until(() => stops.includes(requests[2]) && interrupted.includes(requests[2]))
  const before = calls.length
  await speak.click()
  await until(() => calls.length > before)
  await page.getByRole('button', { name: 'Остановить озвучивание' }).click()
  await context.close()
  const failure = await pageFor(true)
  await failure.page.getByRole('button', { name: /^Озвучить фрагмент 1 ·/ }).click()
  await failure.page.getByText(/Соединение потеряно/).waitFor()
  await failure.context.close()
  // A read-only query verifies the server saw actual output for the completed
  // and stopped requests. No transcript or credential is printed.
  async function readAudit() {
    return JSON.parse(execFileSync('.venv/bin/python', ['-c', `
import json,sys,psycopg
from scripts.learning_lab.database import ROOT,docker
s=json.loads((ROOT/'demo/private.json').read_text()); p=docker('port','learning-pg-'+s['id'][:16],'5432/tcp').split(':')[-1]
with psycopg.connect(host='127.0.0.1',port=p,dbname='companion_courses',user='companion_courses',password=s['companion_courses']) as db:
 db.execute('SET TRANSACTION READ ONLY')
 print(json.dumps(db.execute('SELECT request_id,terminal,segment,played,span_end,termination FROM learning_mastery_voice_outputs WHERE request_id=ANY(%s)',(json.loads(sys.argv[1]),)).fetchall()))
`, JSON.stringify(requests.slice(0, 3))], { encoding: 'utf8' }))
  }
  let audit
  await until(async () => {
    audit = await readAudit()
    return audit.length === 3 && audit.every(row => row[1])
  })
  const rows = requests.slice(0, 3).map(id => audit.find(row => row[0] === id))
  assert(rows.every(row => row && (row[2] > 0 || row[3] > 0 || row[4] > 0)))
  assert.equal(rows[0][5], 'complete')
  assert.equal(rows[1][5], 'interrupted')
  assert(['interrupted', 'revoked'].includes(rows[2][5]))
  console.log('Реальное воспроизведение и остановка подтверждены журналом. Уведомление устройства и отказ TTS проверены в браузере.')
} finally { await browser.close() }
