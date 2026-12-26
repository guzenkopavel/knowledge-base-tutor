// Numeric hints explain the issued form without supplying values or requiring
// a complete answer. Uses the actual MasterySession with controlled HTTP.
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
  const writes = []
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (req.method() === 'POST') {
      writes.push(req.postDataJSON())
      return route.fulfill({ json: { state: 'confirmed', key: 'key', operationId: 'op', version: 1 } })
    }
    if (path.endsWith('/mastery/meeting')) return route.fulfill({ json: {
      id: 'meeting', status: 'open', revision: 1, generation: 1 } })
    if (path.endsWith('/mastery')) return route.fulfill({ json: {
      generation: 1, version: 1, status: 'ready', actionId: 'action', questionId: 'question',
      prompt: '', parts: [], options: [], delivery: [], messages: [], draft: null,
      assessmentCriteria: [{ id: 'stop', title: 'Интервал', unit: null },
        { id: 'distance', title: 'Путь', unit: null }, { id: 'mean-speed', title: 'Скорость', unit: 'м/с' }],
    } })
    throw Error('Unexpected request: ' + path)
  })
  await page.goto('http://127.0.0.1:' + server.httpServer.address().port + '/tests/mastery-recovery-fixture.html')
  await page.getByText('Укажите начало и конец интервала и единицу времени.').waitFor()
  await page.getByText('Введите числовое значение и единицу измерения.').waitFor()
  await page.getByText('Введите значение в единицах поля.').waitFor()
  const interval = page.getByRole('textbox', { name: 'Интервал' })
  assert.equal(await interval.inputValue(), '')
  assert.equal(await page.getByRole('textbox', { name: 'Скорость' }).inputValue(), '')
  await interval.fill('Не уверен')
  const submit = page.getByRole('button', { name: 'Отправить', exact: true })
  assert(await submit.isEnabled(), 'Неполный ответ можно отправить')
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await submit.click()
  await response
  assert.equal(writes.length, 1)
  assert.deepEqual(writes[0].criterionAnswers, { stop: 'Не уверен' })
  console.log('Формат интервала, единицы и неполный ответ проверены в Chrome.')
} finally { await browser?.close(); await server.close() }
