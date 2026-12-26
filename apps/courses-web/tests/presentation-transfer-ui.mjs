// A different visible panel is insufficient to authorize a selected transfer.
import { execFileSync } from 'node:child_process'
import { createServer } from 'vite'
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const publicView = JSON.parse(execFileSync('.venv/bin/python', ['apps/courses-web/tests/assembly-fixtures.py'],
  { env: { ...process.env, PYTHONPATH: '.' }, encoding: 'utf8' }))['physics.ruler@1/F1@1']
const server = await createServer({ root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true, hmr: false, watch: null } })
let browser
try {
  await server.listen()
  const address = server.httpServer.address()
  assert(address && typeof address !== 'string')
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage({ viewport: { width: 1000, height: 800 } })
  let release, observed = false
  const gate = new Promise(resolve => { release = resolve })
  const writes = []
  const receipt = { key: 'key', operationId: 'op', version: 1, state: 'confirmed', resourceId: 'fixture', actions: [] }
  const presentation = { id: 'presentation', version: 'v1', revision: 3, nextSequence: 1, actionId: 'action',
    status: 'shown', shownParts: ['ruler'], requiredParts: ['ruler'], address: { interval: [2, 4] }, public: publicView,
    control: { parts: ['ruler'], address: { interval: [2, 4] }, selection: { interval: [2, 4] }, controller: 'learner',
      open: true, offerControl: true, teacherMarks: [], comparison: [], position: 2, playing: false,
      startedAt: null, motion: false, deviceVersion: 1, serverTime: 0, rate: 1 } }
  await page.addInitScript(() => {
    new MutationObserver(() => {
      if (!document.head || document.querySelector('#hide-selected')) return
      const style = document.createElement('style'); style.id = 'hide-selected'
      style.textContent = '[data-selected-interval]{opacity:0}'
      document.head.append(style)
    }).observe(document, { childList: true, subtree: true })
  })
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (path.endsWith('/mastery/meeting')) return route.fulfill({ json: { id: 'meeting', status: 'open', revision: 1, generation: 1 } })
    if (path.endsWith('/mastery')) return route.fulfill({ json: { generation: 1, version: 1, status: 'ready',
      actionId: 'action', questionId: 'question', prompt: '', parts: [], options: [], delivery: [], messages: [],
      presentations: [presentation], assessmentCriteria: [{ id: 'stop', title: 'Границы остановки' }] } })
    if (path.endsWith('/mastery/presentation/observe') || path.endsWith('/mastery/presentations/observe')) {
      const body = req.postDataJSON()
      if (body.receipt.selection) { observed = true; await gate }
      return route.fulfill({ json: receipt })
    }
    if (path.endsWith('/mastery/draft')) { writes.push(req.postDataJSON()); return route.fulfill({ json: receipt }) }
    throw Error('Unexpected request: ' + path)
  })
  await page.goto('http://127.0.0.1:' + address.port + '/tests/mastery-recovery-fixture.html')
  const add = page.getByRole('button', { name: 'Добавить выбранное в черновик' })
  await add.waitFor()
  assert(await add.isDisabled(), 'Hidden selection must not be transferable')
  await page.locator('[data-visible-part="ruler"]').scrollIntoViewIfNeeded()
  await page.waitForTimeout(300)
  assert(!observed && await add.isDisabled(), 'A visible ruler alone cannot confirm the selection')
  await page.evaluate(() => {
    document.querySelector('#hide-selected').textContent = ''
    // Stop the fixture observer from reapplying the style after removal.
  })
  await page.locator('[data-visible-part="selection:ruler"]').scrollIntoViewIfNeeded()
  await page.waitForFunction(() => !!document.querySelector('[data-visible-part="selection:ruler"]'))
  for (let n = 0; n < 100 && !observed; n++) await page.waitForTimeout(50)
  assert(observed, 'Visible selection should request its own receipt')
  assert(await add.isDisabled(), 'Transfer must wait for the selection receipt')
  release()
  await add.waitFor({ state: 'visible' })
  await page.waitForFunction(() => [...document.querySelectorAll('button')].some(b =>
    b.textContent === 'Добавить выбранное в черновик' && !b.disabled))
  await add.click()
  for (let n = 0; n < 100 && !writes.length; n++) await page.waitForTimeout(50)
  assert.equal(writes.length, 1)
  assert.equal(writes[0].transfer.presentationId, 'presentation')
  console.log('Chrome проверил запрет переноса без отдельной квитанции выбора.')
} finally { await browser?.close(); await server.close() }
