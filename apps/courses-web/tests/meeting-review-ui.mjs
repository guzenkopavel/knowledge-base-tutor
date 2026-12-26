// Browser regression for one multi-criterion work and the separate meeting review.
// All API responses are local fixtures. No model is called.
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
  const criteria = Array.from({ length: 6 }, (_, i) => ({ id: 'criterion-' + i, title: 'Критерий ' + (i + 1) }))
  let draft = null, closed = false, submitted = false, denyReview = false, writes = 0
  let retries = 0, reconciled = false, retryKey = ''
  const receipt = () => ({ key: 'key', operationId: 'operation', version: 1, state: 'confirmed',
    resourceId: 'fixture', revision: null, actions: [] })
  await page.route('**/v2/courses/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    let data
    if (path.endsWith('/mastery/meeting')) data = {
      id: 'meeting', status: closed ? 'closed' : 'open', revision: 1, generation: 1,
    }
    else if (path.endsWith('/mastery/meeting/close')) {
      writes++; closed = true; data = receipt()
    } else if (path.endsWith('/meetings')) data = { meetingIds: closed ? ['meeting'] : [] }
    else if (path.endsWith('/meetings/meeting/review/retry')) {
      retries++
      assert.equal(req.postDataJSON().submissionId, 'submission')
      assert.equal(req.headers()['if-match'], '"7"')
      retryKey = req.headers()['idempotency-key']
      if (retries === 1) { await route.abort('failed'); return }
      reconciled = true
      data = { ...receipt(), key: retryKey, resourceId: 'submission' }
    } else if (path.endsWith('/operations/' + retryKey) && retryKey) {
      reconciled = true; data = { ...receipt(), key: retryKey, resourceId: 'submission' }
    } else if (path.endsWith('/meetings/meeting/review')) {
      if (denyReview) { await route.fulfill({ status: 403, json: { code: 'forbidden' } }); return }
      data = { meetingId: 'meeting', revision: 7, status: 'review', pending: [], submissions: [{
        submissionId: 'submission', attemptId: 'attempt', workRevision: 1, status: 'review', canRetry: !reconciled,
        nativeVerdict: 'partial',
        criteria: [{ criterionId: 'criterion-0', title: 'Критерий 1', criterionRevision: 1,
          decisionRevision: 1, status: 'needs_fresh', level: 'partial',
          reason: 'Не указана единица', nextStep: 'Новая проба' }],
      }] }
    } else if (path.endsWith('/mastery/draft')) {
      writes++
      const body = req.postDataJSON()
      assert.equal(body.criterionAnswers['criterion-0'], '12 м/с')
      draft = { revision: 1, text: '', answers: {}, criterionAnswers: body.criterionAnswers, transfers: [], origins: {} }
      data = receipt()
    } else if (path.endsWith('/mastery/turn')) {
      writes++
      const body = req.postDataJSON()
      assert.equal(body.purpose, 'answer')
      assert.equal(body.criterionAnswers['criterion-0'], '12 м/с')
      assert.equal(Object.keys(body.criterionAnswers).length, 1)
      submitted = true; data = receipt()
    } else if (path.endsWith('/mastery')) data = {
      generation: 1, version: 1, status: 'ready', actionId: submitted ? null : 'action',
      questionId: submitted ? null : 'question', prompt: '', parts: [], options: [], delivery: [],
      draft, messages: [], assessmentCriteria: submitted ? [] : criteria,
    }
    else throw Error('Unexpected request: ' + path)
    await route.fulfill({ json: data })
  })
  await page.goto('http://127.0.0.1:' + address.port + '/tests/mastery-recovery-fixture.html')
  await page.getByLabel('Критерий 1', { exact: true }).fill('12 м/с')
  assert.equal(await page.getByLabel('Критерий 6', { exact: true }).count(), 1)
  await page.getByRole('button', { name: 'Сохранить черновик' }).click()
  await page.getByText('Черновик сохранён.').waitFor()
  await page.getByRole('button', { name: 'Отправить', exact: true }).click()
  await page.getByRole('button', { name: 'Закрыть встречу' }).click()
  await page.getByText('Не указана единица').waitFor()
  await page.getByText(/Общий вердикт преподавателя · частично/).waitFor()
  await page.getByText(/Критерий 1 · Нужна свежая самостоятельная проба/).waitFor()
  assert.equal(writes, 3)
  await page.getByRole('button', { name: 'Повторить разбор работы' }).click()
  await page.getByText('Исход запроса неизвестен. Сверьте квитанцию.').waitFor()
  await page.reload()
  await page.getByRole('button', { name: 'Сверить квитанцию разбора' }).click()
  await page.getByRole('button', { name: 'Обновить разбор' }).waitFor()
  await page.waitForFunction(() => !document.body.textContent.includes('Повторить разбор работы'))
  assert.equal(retries, 1)
  // A later failure may require a new explicit retry of the same work.
  reconciled = false
  await page.getByRole('button', { name: 'Обновить разбор' }).click()
  await page.getByRole('button', { name: 'Повторить разбор работы' }).click()
  await page.waitForFunction(() => !document.body.textContent.includes('Повторить разбор работы'))
  assert.equal(retries, 2)
  await page.waitForFunction(() => !Object.keys(localStorage).some(k => k.startsWith('meeting-review-retry:')))
  assert.equal(await page.evaluate(() => Object.keys(localStorage).filter(k => k.startsWith('meeting-review-retry:')).length), 0)
  denyReview = true
  await page.getByRole('button', { name: 'Обновить разбор' }).click()
  await page.getByText('Разбор недоступен. Состояние сдачи не изменилось.').waitFor()
  assert.equal(await page.getByText('Не указана единица').count(), 0)
  console.log('Chrome проверил подписанные поля, закрытие и очистку недоступного разбора.')
} finally { await browser?.close(); await server.close() }
