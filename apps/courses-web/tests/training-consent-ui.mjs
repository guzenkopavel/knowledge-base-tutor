// UI-only consent check. The real policy and persistence are tested by Courses.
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
  for (const decision of ['accept', 'decline']) {
    const page = await browser.newPage()
    let status = 'available', writes = 0
    await page.route('**/v2/courses/**', async route => {
      const req = route.request(), path = new URL(req.url()).pathname
      let data
      if (path.endsWith('/mastery/meeting')) data = { id: 'meeting', status: 'open', revision: 7, generation: 2 }
      else if (path.endsWith('/mastery/training-consent')) {
        writes++
        assert.equal(req.method(), 'POST')
        assert.equal(req.headers()['if-match'], '"7"')
        assert.deepEqual(req.postDataJSON(), { generation: 2, actionId: 'action', decision })
        status = decision === 'accept' ? 'accepted' : 'declined'
        data = { key: 'consent', operationId: 'op', version: 7, state: 'confirmed', resourceId: 'fixture' }
      } else if (path.endsWith('/mastery')) data = {
        generation: 2, version: 7, status: 'ready', actionId: 'action', questionId: null,
        prompt: '', parts: [], options: [], delivery: [], messages: [],
        canAskHelp: status === 'accepted',
        trainingConsent: { status, actionId: 'action', generation: 2, version: 7 },
      }
      else throw Error('Unexpected request: ' + path)
      await route.fulfill({ json: data })
    })
    await page.goto('http://127.0.0.1:' + address.port + '/tests/mastery-recovery-fixture.html')
    const section = page.getByRole('region', { name: 'Выбор практики' })
    await section.waitFor()
    await section.getByText(/потеряет статус самостоятельной/).waitFor()
    await page.getByText('Задать вопрос преподавателю').click()
    await page.getByText(/Вопрос недоступен во время самостоятельной работы/).waitFor()
    assert.equal(await page.getByRole('button', { name: 'Спросить преподавателя' }).count(), 0)
    assert.equal(writes, 0)
    await section.getByRole('button', { name: decision === 'accept' ? 'Согласиться на практику' : 'Пока отказаться' }).click()
    await section.waitFor({ state: 'hidden' })
    assert.equal(writes, 1)
    if (decision === 'accept') {
      await page.getByRole('button', { name: 'Спросить преподавателя' }).waitFor()
    } else {
      assert.equal(await page.getByRole('button', { name: 'Спросить преподавателя' }).count(), 0)
    }
    const reread = page.waitForResponse(r => new URL(r.url()).pathname.endsWith('/mastery'))
    await page.reload()
    await reread
    await page.getByRole('heading', { name: 'Проверка встречи' }).waitFor()
    await section.waitFor({ state: 'hidden' })
    assert.equal(writes, 1)
    await page.close()
  }
  console.log('Согласие и отказ отправлены отдельно, повторный вход не отправляет выбор.')
} finally { await browser?.close(); await server.close() }
