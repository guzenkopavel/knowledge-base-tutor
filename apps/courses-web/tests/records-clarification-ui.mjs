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
  page.setDefaultTimeout(12000)
  let reviewer = false, writes = 0, clarification = null
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (path.endsWith('/records')) {
      await route.fulfill({ json: { reviewer, items: [{ enrollmentId: 'enrollment',
        submissionId: 'submission', version: 1, variant: 'Проверка', workRevision: 1,
        included: false, input: 'text', parts: [], attachments: [], decisions: [{
          criterionId: 'velocity', revision: 1, text: 'Исходная работа', status: 'current',
          level: 'partial', reason: 'Основание решения', assisted: [], collaborative: false,
          clarification, canClarify: true,
        }] }] } })
    } else if (path.endsWith('/appeals')) {
      writes++
      assert.deepEqual(req.postDataJSON(), { submissionId: 'submission', criterionId: 'velocity',
        decisionRevision: 1, reason: 'Причина', clarification: { text: 'Моё объяснение', confirmed: true } })
      clarification = 'Моё объяснение'
      await route.fulfill({ json: { state: 'confirmed' } })
    } else throw Error('Unexpected request: ' + path)
  })
  await page.goto('http://127.0.0.1:' + server.httpServer.address().port + '/tests/records-fixture.html')
  await page.getByText('Оспорить вывод').click()
  await page.getByPlaceholder('Основание').fill('Причина')
  await page.getByLabel('Моё уточнение').fill('Моё объяснение')
  await page.getByRole('button', { name: 'Отправить' }).click()
  assert.equal(writes, 0, 'Unconfirmed clarification must not be sent')
  await page.getByRole('checkbox', { name: /Подтверждаю/ }).check()
  await page.getByRole('button', { name: 'Отправить' }).click()
  await page.getByText('Моё объяснение').waitFor()
  assert.equal(writes, 1)
  reviewer = true
  await page.reload()
  await page.getByText('Моё объяснение').waitFor()
  await page.getByText('Исходная работа').waitFor()
  assert.equal(await page.getByLabel('Моё уточнение').count(), 0)
  console.log('Chrome: подтверждение уточнения и отдельный просмотр проверены.')
} finally { await browser?.close(); await server.close() }
