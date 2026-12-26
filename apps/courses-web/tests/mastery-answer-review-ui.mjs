// No live writes. A received answer without a confirmed grade is read-only.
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
  let recoveries = 0, turns = 0, canRestart = true
  const recoveryBodies = []
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    let data
    if (path.includes('/operations/'))
      data = { key: path.split('/').at(-1), operationId: 'read', version: 4, state: 'confirmed', resourceId: 'fixture', revision: null, actions: [] }
    else if (path.endsWith('/mastery/meeting'))
      data = { id: 'meeting', status: 'open', revision: 4, generation: 1 }
    else if (path.endsWith('/mastery/recover')) {
      assert.equal(req.method(), 'POST')
      assert.equal(req.headers()['if-match'], '"4"')
      recoveries++
      recoveryBodies.push(req.postDataJSON())
      data = { key: 'key', operationId: 'read', version: 4, state: 'confirmed', resourceId: 'fixture', revision: null, actions: [] }
    } else if (path.endsWith('/mastery/turn')) {
      turns++
      throw Error('Unexpected resubmission')
    } else if (path.endsWith('/mastery')) data = {
      generation: 1, version: 4, status: 'requires_review', actionId: 'action', questionId: 'question',
      lastAction: { kind: 'turn', purpose: 'answer', status: 'review', reason: null },
      canRestartRejectedAnswer: canRestart,
      parts: [], messages: [], delivery: [], assessmentCriteria: [{ id: 'distance', title: 'Путь' }],
      draft: { revision: 3, text: '', answers: {}, criterionAnswers: { distance: '10 м' }, transfers: [] },
    }
    else throw Error('Unexpected request: ' + path)
    await route.fulfill({ json: data })
  })
  await page.goto('http://127.0.0.1:' + address.port + '/tests/mastery-recovery-fixture.html')
  await page.getByText('Ответ получен, оценка пока не подтверждена. Повторная сдача заблокирована.').waitFor()
  assert.equal(await page.getByRole('button', { name: 'Отправить', exact: true }).count(), 0)
  await page.getByText('Полученная работа · версия 3').click()
  await page.getByText('Путь · 10 м').waitFor()
  await page.getByRole('button', { name: 'Сверить результат' }).click()
  await page.getByText('Сверяем состояние преподавателя.').waitFor()
  assert.equal(recoveries, 1)
  assert.equal(turns, 0)
  const restart = page.getByRole('button', { name: 'Открыть новое занятие с сохранением черновика' })
  await restart.click()
  await page.getByText('Запрошено новое занятие с сохранением черновика.').waitFor()
  assert.deepEqual(recoveryBodies, [{ generation: 1, restart: false }, { generation: 1, restart: true }])
  assert.equal(turns, 0)
  canRestart = false
  await page.reload()
  await page.getByText('Ответ получен, оценка пока не подтверждена. Повторная сдача заблокирована.').waitFor()
  assert.equal(await page.getByRole('button', { name: 'Открыть новое занятие с сохранением черновика' }).count(), 0)
  assert.equal(recoveries, 2)
  assert.equal(turns, 0)
  console.log('Полученная работа и одна сверка проверены без повторной сдачи.')
} finally { await browser?.close(); await server.close() }
