// Real Chrome media APIs and Courses voice grants, using Chrome's synthetic
// microphone. No speech or learner answer is submitted.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

assert.equal(process.env.LAB_VOICE_DEVICE_LIVE, '1')
const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const enrollment = process.env.LAB_ENROLLMENT_ID || '546d463e-92a9-4f7a-a05f-4d626aa85376'
const browser = await chromium.launch({ channel: 'chrome', args: ['--use-fake-device-for-media-stream'] })
const context = await browser.newContext({ permissions: ['microphone'] })
const page = await context.newPage()
page.setDefaultTimeout(25000)
try {
  await page.addInitScript(() => {
    sessionStorage.setItem('labWho', 'pilot-channel')
    const original = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    window.deviceChecks = []
    navigator.mediaDevices.getUserMedia = async constraints => {
      const stream = await original(constraints)
      window.deviceChecks.push({
        requested: !!constraints.audio?.deviceId,
        actual: stream.getAudioTracks()[0]?.getSettings().deviceId,
      })
      return stream
    }
  })
  const login = await context.request.post(origin + '/lab/login/pilot-channel', { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  await page.goto(origin + '/?learning=1&enrollment=' + enrollment)
  await page.getByText('Голос и озвучивание').first().click()
  await page.getByRole('button', { name: 'Включить микрофон' }).first().click()
  console.log('Запрошен браузерный микрофон.')
  const select = page.getByLabel('Микрофон', { exact: true }).first()
  await select.waitFor()
  const choice = await select.locator('option').evaluateAll(options => options.map(o => o.value).find(Boolean))
  assert(choice, 'Chrome did not expose an input device after permission')
  await select.selectOption(choice)
  await page.getByText(/Микрофон выбран/).waitFor()
  assert(await page.getByRole('button', { name: 'Включить микрофон' }).first().isEnabled())
  await page.getByRole('button', { name: 'Включить микрофон' }).first().click()
  await page.getByRole('button', { name: 'Выключить микрофон' }).first().waitFor()
  const checks = await page.evaluate(() => window.deviceChecks)
  assert.equal(checks.length, 2)
  assert.equal(checks[1].requested, true)
  assert.equal(checks[1].actual, choice)
  await page.getByRole('button', { name: 'Выключить микрофон' }).first().click()
  console.log('Chrome открыл выбранное устройство после явного повторного подключения. Использован синтетический микрофон.')
} finally { await context.close(); await browser.close() }
