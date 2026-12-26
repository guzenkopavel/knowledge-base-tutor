// Browser checks of the fixed, synthetic F1 and A-17 presentations.
// The in-memory adapter exercises UI behavior without invoking a model.
import { createServer } from 'vite'
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const server = await createServer({
  root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true },
})
let browser
try {
  await server.listen()
  const address = server.httpServer.address()
  assert(address && typeof address !== 'string')
  const origin = 'http://127.0.0.1:' + address.port
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(origin + '/tests/lesson-space-fixture.html?kind=ruler')
  await page.getByLabel('Скорость').selectOption('0.5')
  await page.getByRole('button', { name: 'Воспроизвести' }).click()
  await page.getByRole('button', { name: 'Пауза' }).click()
  const clock = page.getByLabel(/^Время модели/)
  await clock.fill('3')
  await clock.dispatchEvent('pointerup')
  await page.getByText('Время модели · 3 с').waitFor()
  await page.getByRole('button', { name: 'Предыдущий кадр' }).click()
  await page.getByText('Время модели · 2 с').waitFor()
  await page.getByRole('button', { name: 'Следующий кадр' }).click()
  await page.getByText('Время модели · 4 с').waitFor()
  await page.getByLabel('Без автоматического движения').check()
  assert(await page.getByRole('button', { name: 'Воспроизвести' }).isDisabled())

  await page.goto(origin + '/tests/lesson-space-fixture.html?kind=graph')
  await page.getByLabel('Начало, с').fill('4')
  await page.getByLabel('Конец, с').fill('6')
  await page.getByRole('button', { name: 'Отметить интервал' }).click()
  await page.getByText('Моя отметка · 4–6 с · Координата').waitFor()
  const coordinate = await page.locator('polyline').getAttribute('points')
  await page.getByRole('button', { name: 'Пройденный путь' }).click()
  await page.getByText('Моя отметка · 4–6 с · Пройденный путь').waitFor()
  assert.notEqual(await page.locator('polyline').getAttribute('points'), coordinate)
  assert.match(await page.getByTestId('selection').innerText(), /"start":4,"end":6/)
  await page.getByRole('button', { name: 'Спросить об отметке' }).click()
  await page.getByRole('button', { name: 'Добавить отметку в работу' }).click()
  assert(!((await page.getByTestId('events').innerText()).includes('submit')))
  await page.getByLabel('Объяснение').fill('Моё объяснение')
  await page.getByRole('button', { name: 'Сохранить работу' }).click()
  await page.getByRole('button', { name: 'Сдать сохранённую работу' }).click()
  assert.match(await page.getByTestId('events').innerText(), /select,view,help,save,submit/)

  await page.goto(origin + '/tests/lesson-space-fixture.html?kind=text')
  await page.getByRole('button', { name: /Борис открывает/ }).click()
  await page.getByText(/Моя отметка · Борис открывает/).waitFor()
  await page.getByRole('button', { name: 'Спросить об отметке' }).click()
  assert.equal(await page.getByTestId('events').innerText(), 'select,help')
  assert.deepEqual(errors, [])
  console.log('Учебное поле F1, два графика и строки А-17 проверены в Chrome.')
} finally {
  await browser?.close()
  await server.close()
}
