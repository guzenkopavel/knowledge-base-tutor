// Real intent workspace, controlled HTTP responses. Backend block authorization
// and retry behavior have separate PostgreSQL/HTTP tests.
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
  let corrected = false
  const writes = []
  await page.route('**/v2/courses/**', async route => {
    const r = route.request(), path = new URL(r.url()).pathname
    if (r.method() === 'POST') {
      writes.push({ path, body: r.postDataJSON(), version: r.headers()['if-match'] })
      assert(path.endsWith('/previews/preview/retry'))
      corrected = true
      return route.abort('failed') // committed but acknowledgement lost
    }
    let data
    if (path.endsWith('/operations/' + [...writes].length)) throw Error('Unexpected operation')
    if (path.includes('/operations/')) data = { state: 'confirmed' }
    else if (path.endsWith('/intents/intent/selection')) data = { status: 'none' }
    else if (path.endsWith('/intents/intent/previews/preview')) data = {
      id: 'preview', version: 1, draftVersion: corrected ? 2 : 1, digest: 'digest',
      status: corrected ? 'ready' : 'incomplete', title: 'AppSec', minutes: 60,
      windows: [], reading: ['ru'], listening: ['ru'], goals: [], gaps: [], comparison: [],
      readiness: { blocks: [
        { id: 'text', title: 'Текст', status: 'ready', required: true },
        { id: 'authorship', title: 'Проверка авторства', status: corrected ? 'ready' : 'failed',
          required: true, retryable: !corrected, reason: '' },
        { id: 'audio', title: 'Аудио', status: 'incomplete', required: false, retryable: false, reason: '' },
      ] },
    }
    else if (path.endsWith('/intents/intent')) data = { id: 'intent', version: 1, status: 'ready',
      request: { origin: { kind: 'template' }, weeklyMinutes: 60, sessionsPerWeek: 2, windows: [] },
      messages: [], previews: [] }
    else throw Error('Unexpected request: ' + path)
    await route.fulfill({ json: data })
  })
  await page.goto('http://127.0.0.1:' + server.httpServer.address().port +
    '/tests/intent-readiness-fixture.html?intent=intent&intentPreview=preview')
  await page.getByRole('button', { name: 'Подтвердить параметры' }).click()
  const start = page.getByRole('button', { name: 'Согласиться и начать эту программу' })
  assert(await start.isDisabled())
  await page.getByRole('button', { name: 'Повторить этот блок' }).click()
  await page.getByRole('button', { name: 'Проверить запрос' }).waitFor()
  await page.reload()
  await page.getByRole('button', { name: 'Проверить запрос' }).click()
  await page.getByText('Запрос блока подтверждён.').waitFor()
  await page.getByRole('button', { name: 'Подтвердить параметры' }).click()
  assert(await start.isEnabled())
  assert.equal(writes.length, 1)
  assert.deepEqual(writes[0].body, { blockId: 'authorship' })
  assert.equal(writes[0].version, '"1"')
  console.log('AC-57: обязательный блок, потеря ответа, reload и сверка без повторной записи')
} finally { await browser?.close(); await server.close() }
