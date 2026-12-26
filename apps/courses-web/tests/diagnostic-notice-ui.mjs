// Same-version diagnostic notice and explicit text-answer actions in Chrome.
import { createServer } from 'vite'
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const server = await createServer({ root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true, hmr: false, watch: null } })
let browser
try {
  await server.listen()
  const address = server.httpServer.address()
  assert(address && typeof address !== 'string')
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage()
  let notice = null
  const turns = []
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (path.endsWith('/mastery/meeting')) return route.fulfill({ json: {
      id: 'meeting', status: 'open', revision: 1, generation: 1 } })
    if (path.endsWith('/mastery/turn')) {
      const body = req.postDataJSON(); turns.push(body.purpose)
      if (body.purpose === 'diagnostic') notice = 'Нет доступной свежей пробы.'
      return route.fulfill({ json: { key: 'k', operationId: 'op', version: 1,
        state: 'confirmed', resourceId: 'fixture', actions: [] } })
    }
    if (path.endsWith('/mastery')) return route.fulfill({ json: {
      generation: 1, version: 1, status: 'ready', actionId: 'action', questionId: null,
      canStartDiagnostic: true, canAnswerText: true, diagnosticNotice: notice,
      lastAction: notice ? { kind: 'turn', purpose: 'diagnostic', status: 'rejected', reason: 'native_failed_unchanged' } : null,
      prompt: 'Почему положение не меняется?', parts: [], options: [], delivery: [], messages: [], draft: null,
    } })
    throw Error('Unexpected request ' + path)
  })
  await page.goto('http://127.0.0.1:' + address.port + '/tests/mastery-recovery-fixture.html')
  await page.getByLabel('Тема диагностики (необязательно)').fill('Хочу новую задачу о полном пути.')
  await page.getByRole('button', { name: 'Начать диагностику' }).click()
  await page.getByText('Нет доступной свежей пробы.').waitFor()
  await page.reload()
  await page.getByText('Не удалось начать диагностику.').waitFor()
  assert.equal(await page.getByLabel('Тема диагностики (необязательно)').inputValue(), 'Хочу новую задачу о полном пути.')
  assert.deepEqual(turns, ['diagnostic'], 'Reload must not send a new diagnostic')
  await page.getByLabel('Текст для преподавателя').fill('Координата постоянна.')
  await page.getByRole('button', { name: 'Отправить предметный ответ' }).click()
  await page.waitForFunction(() => document.querySelector('textarea')?.value === '')
  await page.getByLabel('Текст для преподавателя').fill('Можно продолжить?')
  await page.getByRole('button', { name: 'Отправить сообщение' }).click()
  await page.waitForFunction(() => document.querySelector('textarea')?.value === '')
  assert.deepEqual(turns, ['diagnostic', 'text_answer', 'message'])
  console.log('Chrome проверил уведомление при той же версии и раздельные действия.')
} finally { await browser?.close(); await server.close() }
