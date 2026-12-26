// Frozen work remains recoverable after reload. No ordinary lesson writes are
// offered while the transfer is pending.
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
  let frozen = true, canTransfer = true
  const writes = []
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    let data
    if (req.method() !== 'GET') {
      writes.push(path)
      assert(path.endsWith('/mastery/transfers/t/move'))
      assert.deepEqual(req.postDataJSON(), { action: 'cancel' })
      frozen = false
      data = { state: 'confirmed' }
    } else if (path.endsWith('/mastery/transfers')) data = { canTransfer, version: 1,
      transfers: [{ id: 't', requestKey: 'key', revision: 1, source: 'deeptutor', target: 'portable',
        generation: 2, status: 'prepared', checksum: null, report: { verified: true, delta: false } }] }
    else if (path.endsWith('/mastery')) data = { generation: 1, version: 1,
      status: frozen ? 'frozen' : 'ready', canTransfer, actionId: null, questionId: null,
      prompt: '', parts: [], options: [], delivery: [], messages: [] }
    else if (path.endsWith('/mastery/meeting')) data = { id: 'meeting', status: 'open', revision: 1, generation: 1 }
    else throw Error('Unexpected request: ' + path)
    await route.fulfill({ json: data })
  })
  const url = 'http://127.0.0.1:' + server.httpServer.address().port + '/tests/mastery-recovery-fixture.html'
  await page.goto(url)
  await page.getByText(/Запись занятия приостановлена/).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Закрыть встречу' }).count(), 0)
  await page.reload()
  await page.getByText('Перенос исполнителя занятия').click()
  await page.getByRole('button', { name: 'Отменить перенос' }).click()
  await page.getByText(/Запись занятия приостановлена/).waitFor({ state: 'hidden' })
  assert.equal(writes.length, 1)
  canTransfer = false; frozen = true
  await page.reload()
  await page.getByText(/Запись занятия приостановлена/).waitFor()
  assert.equal(await page.getByText('Перенос исполнителя занятия').count(), 0)
  assert.equal(writes.length, 1)
  console.log('Замороженное занятие: восстановление, отмена и отсутствие права проверены')
} finally { await browser?.close(); await server.close() }
