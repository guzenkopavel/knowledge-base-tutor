// Explicit, single-action stages on an existing synthetic training enrollment.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

assert.equal(process.env.LAB_REVIEW_LIVE, '1', 'Use an agreed local-model slot')
const id = process.env.LAB_ENROLLMENT_ID
const stage = process.env.LAB_REVIEW_STAGE
const profile = process.env.LAB_ASSESSMENT_PROFILE || 'Повторная проверка разбора Ф6'
assert(id && /^[0-9a-f-]{36}$/.test(id))
assert(['request', 'answer', 'close', 'resume', 'read'].includes(stage))
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({ viewport: { width: 1200, height: 900 } })
const page = await context.newPage()
page.setDefaultTimeout(120000)
const writes = []
page.on('request', req => {
  const url = new URL(req.url())
  assert.equal(url.origin, origin)
  if (req.method() === 'POST' && /\/mastery\/(turn|meeting\/(close|resume))$/.test(url.pathname))
    writes.push(url.pathname)
})
async function state() {
  for (let n = 0; n < 12; n++) {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
    if (r.status() === 200) return r.json()
    assert([409, 503].includes(r.status()))
    await page.waitForTimeout(1000)
  }
  throw Error('Чтение требует сверки')
}
try {
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  let view = await state()
  const before = { version: view.version, questionId: view.questionId, generation: view.generation }
  if (stage === 'request') {
    assert(!view.questionId)
    const p = view.presentations.find(p => p.status === 'shown' && p.canRequestExampleTask)
    assert(p, 'No shown training example')
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/turn'))
    await page.getByRole('button', { name: 'Задание по примеру с полем для ответа' }).click()
    assert.equal((await response).status(), 200)
    for (let n = 0; n < 100; n++) {
      view = await state()
      if (view.status !== 'pending' && view.version > before.version) break
      await page.waitForTimeout(2500)
    }
  } else if (stage === 'answer') {
    assert(view.questionId && view.status !== 'pending')
    assert(process.env.LAB_REVIEW_ANSWER?.trim(), 'Supply the answer after reading the question')
    await page.getByLabel('Ваш ответ', { exact: true }).fill(process.env.LAB_REVIEW_ANSWER)
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/turn'))
    await page.getByRole('button', { name: 'Отправить', exact: true }).click()
    assert.equal((await response).status(), 200)
    for (let n = 0; n < 100; n++) {
      view = await state()
      if (view.status !== 'pending' && view.version > before.version) break
      await page.waitForTimeout(2500)
    }
  } else if (stage === 'close' || stage === 'resume') {
    await page.getByRole('button', { name: stage === 'close' ? 'Закрыть встречу' : 'Возобновить встречу' }).click()
    await page.waitForTimeout(1500)
    view = await state()
  }
  assert(writes.length <= (stage === 'read' ? 0 : 1), 'Unexpected additional write')
  console.log(JSON.stringify({ stage, before, version: view.version, status: view.status,
    questionId: view.questionId, criteria: view.assessmentCriteria?.length || 0,
    lastAction: view.lastAction, presentations: view.presentations?.map(p => [p.id, p.status]),
    prompt: view.prompt, parts: view.parts?.map(p => p.prompt), writes: writes.length }))
} finally { await context.close(); await browser.close() }
