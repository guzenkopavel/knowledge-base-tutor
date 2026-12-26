// Observe one local playback. No learner turn or model call is submitted.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const id = process.env.LAB_ENROLLMENT_ID
const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert(/^[0-9a-f-]{36}$/.test(id || ''))
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const browser = await chromium.launch({ channel: 'chrome', args: ['--autoplay-policy=no-user-gesture-required'] })
const context = await browser.newContext()
const page = await context.newPage()
const frames = []
page.on('websocket', socket => {
  for (const direction of ['framesent', 'framereceived']) socket.on(direction, event => {
    if (typeof event.payload !== 'string') return
    try {
      const f = JSON.parse(event.payload)
      frames.push({ direction, type: f.type, code: f.code, segment: f.segment, samples: f.playedSamples })
    } catch { /* No audio or text is logged. */ }
  })
})
try {
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: 'Проверка смены канала', exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.getByText('Голос и озвучивание').click()
  await page.getByRole('button', { name: /^Озвучить фрагмент 1 ·/ }).click()
  await page.waitForTimeout(15000)
  console.log('Статус', await page.getByRole('region', { name: 'Голос занятия' }).getByRole('status').innerText())
  const counts = Object.fromEntries([...new Set(frames.map(f => f.direction + ':' + f.type))]
    .map(key => [key, frames.filter(f => f.direction + ':' + f.type === key).length]))
  console.log('Кадры без содержимого', counts, 'Коды ошибок', frames.filter(f => f.code).map(f => f.code))
  const stop = page.getByRole('button', { name: 'Остановить озвучивание' })
  if (await stop.isVisible()) await stop.click({ timeout: 3000 }).catch(() => {})
} finally { await context.close(); await browser.close() }
