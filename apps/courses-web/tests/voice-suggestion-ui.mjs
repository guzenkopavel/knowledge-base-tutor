import { createServer } from 'vite'
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
const server = await createServer({ root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true, hmr: false, watch: null } })
let browser
try {
  await server.listen()
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage()
  const url = 'http://127.0.0.1:' + server.httpServer.address().port + '/tests/voice-suggestion-fixture.html'
  async function open(part) {
    await page.goto(url + '?part=' + encodeURIComponent(part))
    await page.getByText('Голос и озвучивание').click()
    await page.getByRole('button', { name: 'Вернуть расшифровку' }).click()
    await page.getByLabel('Проверьте расшифровку', { exact: false }).waitFor()
  }
  await open('criterion:distance')
  assert.equal(await page.getByRole('button', { name: 'Использовать предложенное оформление' }).count(), 0)
  await open('criterion:stop')
  assert.equal(await page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue(), 'С одной до двух секунд')
  await page.getByRole('button', { name: 'Использовать предложенное оформление' }).click()
  await page.getByRole('button', { name: 'Добавить в форму' }).click()
  assert.deepEqual(JSON.parse(await page.locator('output').innerText()), {
    text: 'От 1 до 2 с', original: 'С одной до двух секунд', edited: true,
  })
  console.log('Предложение применено явно к своей части, исходная расшифровка сохранена')
} finally { await browser?.close(); await server.close() }
