// Closed-meeting teacher change, including lost acknowledgement. No live writes.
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
  let status = 'open', revision = 1, teacher = 'first', key = '', changes = 0, resumes = 0
  const receipt = () => ({ key, operationId: 'operation', version: revision, state: 'confirmed',
    resourceId: 'meeting', revision, actions: [] })
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    let data
    if (path.endsWith('/mastery/meeting/change-teacher')) {
      changes++
      assert.equal(status, 'closed')
      assert.equal(req.headers()['if-match'], '"' + revision + '"')
      assert.equal(req.postDataJSON().meetingId, 'meeting')
      assert.equal(req.postDataJSON().teacherId, 'second')
      key = req.headers()['idempotency-key']; teacher = 'second'; revision++
      await route.abort('failed'); return
    } else if (path.endsWith('/operations/' + key) && key) data = receipt()
    else if (path.endsWith('/mastery/meeting/resume')) {
      resumes++; assert.equal(teacher, 'second'); status = 'open'; revision++; data = receipt()
    } else if (path.endsWith('/mastery/meeting/close')) {
      status = 'closed'; revision++; data = receipt()
    } else if (path.endsWith('/mastery/meeting')) data = { id: 'meeting', status, revision, generation: 1 }
    else if (path.endsWith('/progress')) data = { courses: [{ enrollmentId: 'fixture', teacherId: teacher }] }
    else if (path.endsWith('/meetings')) data = { meetingIds: ['meeting'] }
    else if (path.endsWith('/meetings/meeting/review')) data = { meetingId: 'meeting', revision,
      status: 'complete', pending: [], submissions: [] }
    else if (path.endsWith('/mastery')) data = { generation: 1, version: 1, status: 'ready',
      actionId: null, questionId: null, prompt: '', parts: [], options: [], delivery: [], messages: [] }
    else throw Error('Unexpected request: ' + path)
    await route.fulfill({ json: data })
  })
  await page.goto('http://127.0.0.1:' + server.httpServer.address().port + '/tests/mastery-recovery-fixture.html?teachers=1')
  assert.equal(await page.getByLabel('Новый преподаватель').count(), 0)
  await page.getByRole('button', { name: 'Закрыть встречу' }).click()
  await page.getByLabel('Новый преподаватель').selectOption('second')
  assert.equal(await page.getByRole('option', { name: 'Первый' }).count(), 0)
  await page.getByRole('button', { name: 'Сменить преподавателя' }).click()
  await page.waitForFunction(() => document.body.innerText.includes('Проверить встречу') ||
    document.body.innerText.includes('Текущий преподаватель · Второй'))
  const check = page.getByRole('button', { name: 'Проверить встречу' })
  if (await check.isVisible()) await check.click()
  await page.getByText('Текущий преподаватель · Второй').waitFor()
  await page.getByRole('button', { name: 'Возобновить встречу' }).click()
  await page.getByRole('button', { name: 'Закрыть встречу' }).waitFor()
  assert.equal(changes, 1); assert.equal(resumes, 1)
  console.log('Chrome: смена преподавателя, сверка квитанции и возобновление проверены.')
} finally { await browser?.close(); await server.close() }
