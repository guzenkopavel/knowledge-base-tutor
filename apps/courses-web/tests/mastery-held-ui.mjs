// A dependent question and voice controls must wait for the actual graph.
import { createServer } from 'vite'
import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'
import assert from 'node:assert/strict'

const sources = JSON.parse(execFileSync('.venv/bin/python', ['apps/courses-web/tests/assembly-fixtures.py'],
  { env: { ...process.env, PYTHONPATH: '.' }, encoding: 'utf8' }))
const server = await createServer({ root: 'apps/courses-web', configFile: false,
  server: { host: '127.0.0.1', port: 0, strictPort: true, hmr: false, watch: null } })
let browser
try {
  await server.listen()
  const address = server.httpServer.address()
  assert(address && typeof address !== 'string')
  browser = await chromium.launch({ channel: 'chrome' })
  const page = await browser.newPage({ viewport: { width: 1280, height: 1000 } })
  await page.addInitScript(() => {
    document.addEventListener('DOMContentLoaded', () => {
      const style = document.createElement('style')
      style.id = 'hold-distance'
      style.textContent = '[data-visible-part="distance"] { visibility: hidden !important }'
      document.head.append(style)
    })
  })
  const shown = new Set()
  let denied = false
  const source = sources['physics.compare@1/G9@1']
  const presentation = { id: 'presentation', version: 'v1', revision: 1, actionId: 'action',
    status: 'queued', shownParts: [], nextSequence: 0, requiredParts: ['position', 'distance'],
    address: { time: 5 }, public: source, control: { parts: ['position', 'distance'],
      address: { time: 5 }, controller: 'teacher', open: true, offerControl: false,
      teacherMarks: [], selection: null, comparison: [], position: 5, playing: false,
      startedAt: null, motion: false, deviceVersion: 1, rate: 1, serverTime: 0 } }
  const view = { generation: 1, version: 1, status: 'ready', actionId: 'action',
    questionId: 'question', prompt: 'Закрытый вопрос', parts: [{ id: 'part', prompt: 'Закрытая часть',
      options: [], allowFreeText: true }], options: [], delivery: [],
    messages: [{ id: 'old', role: 'teacher', actionId: 'old-action', text: 'Прежняя беседа' },
      { id: 'message', role: 'teacher', actionId: 'action', text: 'Закрытая реплика' }],
    speeches: [{ deliveryId: 'speech', contentRev: 'v1', text: 'Закрытая озвучка' }],
    presentations: [presentation] }
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    let data
    if (path.endsWith('/mastery/meeting'))
      data = { id: 'meeting', status: 'open', revision: 1, generation: 1 }
    else if (path.endsWith('/mastery/presentations/observe')) {
      const body = req.postDataJSON()
      for (const part of body.receipt.parts) shown.add(part)
      presentation.shownParts = [...shown]
      presentation.nextSequence++
      if (shown.has('position') && shown.has('distance')) presentation.status = 'shown'
      data = { key: 'key', state: 'confirmed', version: 1, resourceId: 'fixture' }
    } else if (path.endsWith('/mastery/observe'))
      data = { key: 'key', state: 'confirmed', version: 1, resourceId: 'fixture' }
    else if (path.endsWith('/mastery')) {
      if (denied) { await route.fulfill({ status: 403, json: { code: 'action_denied' } }); return }
      data = view
    }
    else throw Error('Unexpected request: ' + path)
    await route.fulfill({ json: data })
  })
  await page.goto('http://127.0.0.1:' + address.port + '/tests/mastery-recovery-fixture.html')
  await page.getByRole('region', { name: 'Представление преподавателя' }).waitFor()
  for (const text of ['Закрытый вопрос', 'Закрытая часть', 'Закрытая реплика'])
    assert.equal(await page.getByText(text, { exact: true }).count(), 0)
  await page.getByText('Прежняя беседа', { exact: true }).waitFor()
  const voice = page.locator('label').filter({ hasText: 'Диктовать' }).locator('select')
  assert.equal(await voice.count(), 0)
  assert.equal(await page.getByRole('button', { name: 'Сохранить черновик' }).count(), 0)
  for (const part of ['position', 'distance']) {
    if (part === 'distance') await page.evaluate(() => document.getElementById('hold-distance')?.remove())
    await page.locator('[data-visible-part="' + part + '"]').scrollIntoViewIfNeeded()
    for (let n = 0; n < 80 && !shown.has(part); n++) await page.waitForTimeout(100)
    assert(shown.has(part), 'Missing visible receipt for ' + part)
    if (part === 'position') assert.equal(await page.getByText('Закрытый вопрос', { exact: true }).count(), 0)
  }
  await page.getByText('Закрытый вопрос', { exact: true }).waitFor()
  await page.locator('form').getByText('Закрытая часть', { exact: true }).waitFor()
  await voice.waitFor()
  const answer = page.getByRole('textbox', { name: 'Закрытая часть', exact: true })
  await answer.fill('Локальная работа')
  const refresh = () => page.getByRole('button', { name: 'Проверить статус занятия' }).click()
  const original = { questionId: view.questionId, prompt: view.prompt, parts: view.parts }
  Object.assign(view, { questionDeferred: true, questionId: null, prompt: '', parts: [] })
  Object.assign(presentation, { status: 'queued', shownParts: [] })
  await refresh()
  await page.getByText(/Задание появится после подтверждения показа/).waitFor()
  assert.equal(await answer.count(), 0)
  Object.assign(view, original, { questionDeferred: false })
  Object.assign(presentation, { status: 'shown', shownParts: ['position', 'distance'] })
  await refresh()
  await answer.waitFor()
  assert.equal(await answer.inputValue(), 'Локальная работа')
  denied = true
  await refresh()
  await page.getByText(/Доступ к занятию изменился/).waitFor()
  assert.equal(await answer.count(), 0)
  denied = false
  await refresh()
  await answer.waitFor()
  assert.equal(await answer.inputValue(), '')
  // An optional training presentation does not hide an existing conversation
  // or the learner's draft.
  Object.assign(view, { questionId: null, questionDeferred: false, prompt: 'Учебная реплика',
    parts: [], draft: { revision: 1, text: 'Черновик ученика', answers: {} } })
  Object.assign(presentation, { status: 'queued', shownParts: [], nextSequence: 0 })
  shown.clear()
  await page.reload()
  await page.getByText('Учебная реплика', { exact: true }).waitFor()
  await page.getByText('Прежняя беседа', { exact: true }).waitFor()
  assert.equal(await page.getByLabel('Ваш ответ').inputValue(), 'Черновик ученика')
  console.log('Chrome подтвердил блокировку вопроса до показа обеих частей и последующее открытие.')
} finally { await browser?.close(); await server.close() }
