// Exercise the real transfer controls against a controlled HTTP projection.
// PostgreSQL transfer and permissions are verified separately.
import { createServer } from 'vite'
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const server = await createServer({ root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true, hmr: false, watch: null } })
let browser
try {
  await server.listen()
  const port = server.httpServer.address().port
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage()
  let index = { canTransfer: false, version: 1, transfers: [] }, lose = true
  const writes = []
  await page.route('**/v2/courses/enrollments/fixture/mastery/transfers**', async route => {
    const req = route.request()
    if (req.method() === 'GET') return route.fulfill({ json: index })
    const body = req.postDataJSON()
    writes.push(body)
    if (body.target) {
      index.transfers.unshift({ id: 'transfer-' + writes.length, requestKey: req.headers()['idempotency-key'],
        revision: 1, source: body.target === 'portable' ? 'deeptutor' : 'portable',
        target: body.target, generation: 1, status: 'prepared', checksum: 'digest',
        report: { verified: true, delta: false } })
      if (lose) { lose = false; return route.abort('failed') }
    } else {
      index.transfers[0].status = body.action === 'commit' ? 'switched' : 'cancelled'
      index.transfers[0].revision++
    }
    return route.fulfill({ json: { state: 'confirmed' } })
  })
  const url = 'http://127.0.0.1:' + port + '/tests/mastery-transfer-fixture.html'
  await page.goto(url)
  assert.equal(await page.getByText('Перенос исполнителя занятия').count(), 0)
  index.canTransfer = true
  await page.reload()
  await page.getByText('Перенос исполнителя занятия').click()
  await page.getByRole('button', { name: 'Подготовить перенос к локальному исполнителю' }).click()
  await page.getByText('Исход действия требует сверки. Повторная отправка заблокирована.').waitFor()
  await page.reload()
  await page.getByText('Перенос исполнителя занятия').click()
  await page.getByRole('button', { name: 'Проверить состояние переноса' }).click()
  await page.getByRole('button', { name: 'Подтвердить переключение' }).click()
  await page.getByText(/Переключено/).waitFor()
  assert.deepEqual(writes, [{ target: 'portable', rollbackOf: null }, { action: 'commit' }])
  await page.getByRole('button', { name: 'Подготовить возврат к DeepTutor' }).click()
  await page.getByRole('button', { name: 'Отменить перенос' }).click()
  await page.getByText(/Отменено/).waitFor()
  await page.getByRole('button', { name: 'Подготовить возврат к DeepTutor' }).click()
  await page.getByRole('button', { name: 'Подтвердить переключение' }).click()
  assert.deepEqual(writes.slice(2), [
    { target: 'deeptutor', rollbackOf: 'transfer-1' }, { action: 'cancel' },
    { target: 'deeptutor', rollbackOf: 'transfer-1' }, { action: 'commit' },
  ])
  // A lost prepare response is reconciled by its key without a second POST.
  console.log('Перенос: запрет без права, сверка потерянного ответа и подтверждение проверены')
} finally { await browser?.close(); await server.close() }
