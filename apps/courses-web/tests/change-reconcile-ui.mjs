// Real Web comparison with controlled HTTP. No model or demo writes.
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
  let reconciled = false
  const writes = []
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (req.method() === 'POST') {
      writes.push({ path, body: req.postDataJSON(), version: req.headers()['if-match'] })
      assert(path.endsWith('/changes/old/decision'))
      assert.deepEqual(req.postDataJSON(), { decision: 'reconcile', digest: 'old-digest' })
      reconciled = true
      return route.fulfill({ json: { state: 'confirmed', resourceId: 'new', version: 3 } })
    }
    let data
    if (path.endsWith('/progress')) data = { courses: [{ enrollmentId: 'enrollment', version: 2 }] }
    else if (path.endsWith('/changes')) {
      const base = { policy: 'fixed', outcomesChanged: false, reason: 'Причина',
        before: [], after: [], preserved: [], remaining: [] }
      data = { changes: reconciled
        ? [{ ...base, id: 'old', version: 1, digest: 'old-digest', status: 'rejected', needsReconciliation: false },
          { ...base, id: 'new', version: 3, digest: 'new-digest', status: 'proposed', needsReconciliation: false }]
        : [{ ...base, id: 'old', version: 1, digest: 'old-digest', status: 'proposed', needsReconciliation: true }] }
    } else throw Error('Unexpected request: ' + path)
    await route.fulfill({ json: data })
  })
  await page.goto('http://127.0.0.1:' + server.httpServer.address().port + '/tests/change-reconcile-fixture.html')
  await page.getByText('Изменить личную программу').click()
  await page.getByRole('button', { name: 'Подготовить актуальное сравнение' }).waitFor()
  assert.equal(await page.getByRole('button', { name: 'Согласиться с изменением' }).count(), 0)
  await page.getByRole('button', { name: 'Подготовить актуальное сравнение' }).click()
  await page.getByRole('button', { name: 'Согласиться с изменением' }).waitFor()
  assert.equal(writes.length, 1)
  assert.equal(writes[0].version, '"1"')
  console.log('Устаревшее предложение сверено. Новое решение требует отдельного согласия.')
} finally { await browser?.close(); await server.close() }
