// Network simulation for UI recovery only. No teacher or demo data is used.
import { createServer } from 'vite'
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const server = await createServer({ root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true } })
let browser
try {
  await server.listen()
  const address = server.httpServer.address()
  assert(address && typeof address !== 'string')
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage()
  let reads = 0, writes = 0, version = 1, generation = 1, closed = false, resumed = false
  const receipt = state => ({ key: 'original', operationId: 'op', version, state, resourceId: 'fixture', revision: null, actions: [] })
  await page.addInitScript(() => sessionStorage.setItem('mastery-request:fixture', 'original'))
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    let data
    if (path.includes('/operations/')) data = receipt(path.endsWith('/original')
      ? (++reads === 1 ? 'unknown' : 'confirmed') : 'confirmed')
    else if (path.endsWith('/meetings/meeting/review')) data = { meetingId: 'meeting', status: 'complete', pending: [], submissions: [] }
    else if (path.endsWith('/mastery/meeting')) data = { id: 'meeting', status: closed ? 'closed' : 'open', revision: version, generation }
    else if (path.endsWith('/mastery/meeting/close') || path.endsWith('/mastery/meeting/resume')) {
      writes++
      assert.equal(req.headers()['if-match'], `"${version}"`)
      closed = path.endsWith('/close'); resumed = !closed; version++
      if (resumed) generation++
      data = receipt('confirmed')
    } else if (path.endsWith('/mastery')) data = {
      generation, version, status: resumed ? 'pending' : 'ready', actionId: resumed ? null : 'action',
      questionId: resumed ? null : 'question', prompt: '', parts: [], options: [], delivery: [], draft: null,
      messages: [{ id: 'history', role: 'teacher', actionId: null, text: 'История занятия' }],
    }
    else throw Error('Unexpected request: ' + path)
    await route.fulfill({ json: data })
  })
  await page.goto('http://127.0.0.1:' + address.port + '/tests/mastery-recovery-fixture.html')
  await page.getByText('История занятия').waitFor()
  await page.getByLabel('Ваш ответ').waitFor({ timeout: 10000 })
  assert(reads >= 2); assert.equal(writes, 0)
  await page.getByRole('button', { name: 'Закрыть встречу' }).click()
  await page.getByRole('button', { name: 'Возобновить встречу' }).waitFor()
  assert.equal(await page.getByLabel('Ваш ответ').count(), 0)
  await page.getByRole('button', { name: 'Возобновить встречу' }).click()
  await page.getByText(/Преподаватель готовит следующий шаг/).waitFor()
  assert.equal(await page.getByLabel('Ваш ответ').count(), 0)
  assert.equal(writes, 2)
  console.log('Сверка unknown и смена встречи проверены в Chrome без повторной отправки.')
} finally { await browser?.close(); await server.close() }
