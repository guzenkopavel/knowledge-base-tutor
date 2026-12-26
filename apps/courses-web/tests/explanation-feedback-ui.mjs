// Synthetic HTTP fixture for the separate explanation complaint and correction UI.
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
  let report
  const writes = []
  const receipt = () => ({ key: 'fixture', operationId: 'op', version: 1,
    state: 'confirmed', resourceId: 'report', actions: [] })
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (req.method() === 'POST') {
      const body = req.postDataJSON()
      writes.push({ path, body })
      if (path.endsWith('/enrollment/explanation-reports')) {
        assert.equal(body.messageId, 'message')
        report = { id: 'report', messageId: 'message', category: body.category,
          reason: body.reason, status: 'pending', revision: 1, correction: null, resolutionReason: null }
      } else if (path.endsWith('/explanation-reviews/report/resolve')) {
        report = { ...report, status: 'correct', revision: 2,
          correction: body.correction, resolutionReason: body.reason }
      } else throw Error('Unexpected write ' + path)
      return route.fulfill({ json: receipt() })
    }
    if (path.endsWith('/enrollment/explanation-reports'))
      return route.fulfill({ json: { version: 1, targets: report?.status === 'correct' ? [] :
        [{ id: 'message', text: 'Исходное объяснение' }], reports: report ? [report] : [] } })
    if (path.endsWith('/explanation-reviews'))
      return route.fulfill({ json: { reports: report ? [{ ...report, enrollmentId: 'enrollment',
        correction: null, resolutionReason: null }] : [] } })
    throw Error('Unexpected read ' + path)
  })
  await page.goto('http://127.0.0.1:' + address.port + '/tests/explanation-feedback-fixture.html')
  await page.getByText('Сообщить об ошибке объяснения').click()
  await page.getByLabel('Объяснение', { exact: true }).selectOption('message')
  await page.getByLabel('Что произошло').fill('Ошибка в единицах')
  await page.getByRole('button', { name: 'Отправить жалобу' }).click()
  await page.getByText('Ожидает разбора').first().waitFor()
  await page.getByRole('button', { name: 'Обновить жалобы' }).click()
  await page.getByLabel('Исправленный текст').fill('Верные единицы')
  await page.getByLabel('Основание решения').fill('Исправлена единица')
  await page.getByRole('button', { name: 'Сохранить решение' }).click()
  await page.getByText('Исправление для вас · Верные единицы').waitFor()
  assert.equal(writes.length, 2)
  assert(!writes.some(w => /reviews|submissions/.test(w.path) && !w.path.includes('explanation-reviews')))
  console.log('Жалоба, отдельное решение и показ исправления проверены в Chrome.')
} finally { await browser?.close(); await server.close() }
