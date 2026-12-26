// Chrome regression for two editors of the same work revision. Uses a
// disposable HTTP fixture and never calls the teacher.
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
  const pages = await Promise.all([browser.newPage(), browser.newPage()])
  let draft = { revision: 1, text: 'Первый вариант', answers: {}, transfers: [], origins: {} }
  const writes = []
  let holdNextRead = false, releaseRead, signalRead
  const held = new Promise(resolve => { signalRead = resolve })
  const released = new Promise(resolve => { releaseRead = resolve })
  const receipt = () => ({ key: 'key', operationId: 'op', version: 1, state: 'confirmed',
    resourceId: 'fixture', revision: draft.revision, actions: [] })
  for (const page of pages) {
    await page.route('**/v2/courses/**', async route => {
      const req = route.request(), path = new URL(req.url()).pathname
      let data
      if (path.endsWith('/mastery/meeting'))
        data = { id: 'meeting', status: 'open', revision: 1, generation: 1 }
      else if (path.endsWith('/mastery/draft')) {
        const body = req.postDataJSON()
        assert.equal(body.baseRevision, draft.revision)
        writes.push(body)
        draft = { ...draft, revision: draft.revision + 1, text: body.text, answers: body.answers }
        data = receipt()
      } else if (path.endsWith('/mastery/turn')) {
        writes.push(req.postDataJSON()); data = receipt()
      } else if (path.endsWith('/mastery')) {
        data = {
          generation: 1, version: 1, status: 'ready', actionId: 'action', questionId: 'question',
          prompt: '', parts: [], options: [], delivery: [], draft: structuredClone(draft), messages: [],
        }
        if (page === pages[0] && holdNextRead) {
          holdNextRead = false; signalRead(); await released
        }
      }
      else throw Error('Unexpected request: ' + path)
      await route.fulfill({ json: data })
    })
    await page.goto('http://127.0.0.1:' + address.port + '/tests/mastery-recovery-fixture.html')
    await page.getByLabel('Ваш ответ').waitFor()
  }
  const [a, b] = pages
  const refresh = page => page.getByRole('button', { name: 'Проверить статус занятия' }).click()
  await b.getByLabel('Ваш ответ').fill('Вариант второго окна')
  await b.getByRole('button', { name: 'Сохранить черновик' }).click()
  await b.getByText('Черновик сохранён.').waitFor()
  await refresh(a)
  await a.waitForFunction(() => document.querySelector('textarea')?.value === 'Вариант второго окна')
  await a.getByLabel('Ваш ответ').fill('Несохранённый вариант')
  await b.getByLabel('Ваш ответ').fill('Новая версия второго окна')
  await b.getByRole('button', { name: 'Сохранить черновик' }).click()
  await b.getByText('Черновик сохранён.').waitFor()
  await refresh(a)
  await a.getByText('Черновик изменён в другом окне').waitFor()
  assert.equal(await a.getByLabel('Ваш ответ').inputValue(), 'Несохранённый вариант')
  assert(await a.getByRole('button', { name: 'Отправить', exact: true }).isDisabled())
  await a.getByRole('button', { name: 'Загрузить сохранённый вариант' }).click()
  assert.equal(await a.getByLabel('Ваш ответ').inputValue(), 'Новая версия второго окна')
  await a.getByLabel('Ваш ответ').fill('')
  assert(await a.getByRole('button', { name: 'Отправить', exact: true }).isDisabled())
  // An older GET finishes after a save and its fresh read. It must never
  // restore the old revision or overwrite the locally edited form.
  holdNextRead = true
  await refresh(a)
  await held
  await a.getByLabel('Ваш ответ').fill('Быстрый черновик')
  await a.getByRole('button', { name: 'Сохранить черновик' }).click()
  await a.getByText('Черновик сохранён.').waitFor()
  releaseRead()
  await a.waitForTimeout(100)
  assert.equal(await a.getByLabel('Ваш ответ').inputValue(), 'Быстрый черновик')
  await a.getByLabel('Ваш ответ').fill('Итоговый ответ')
  const submitted = a.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await a.getByRole('button', { name: 'Отправить', exact: true }).click()
  assert.equal((await submitted).status(), 200)
  assert.equal(writes.length, 4)
  assert.equal(writes[3].text, 'Итоговый ответ')
  assert.equal(writes[3].baseRevision, 4)
  assert.equal(writes[3].useDraft, false)
  console.log('Chrome проверил синхронизацию, конфликт и явную отправку без старого текста.')
} finally { await browser?.close(); await server.close() }
