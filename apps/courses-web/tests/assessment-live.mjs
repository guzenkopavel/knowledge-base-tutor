// One explicit diagnostic request in a fresh synthetic profile. Never submits work.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

assert.equal(process.env.LAB_ASSESSMENT_LIVE, '1', 'Use an agreed local-model slot')
const origin = 'http://127.0.0.1:19550'
const previousId = process.env.LAB_PREVIOUS_ENROLLMENT_ID
const previousProfile = process.env.LAB_PREVIOUS_PROFILE
const profile = process.env.LAB_ASSESSMENT_PROFILE || 'Проверка разбора Ф6'
if (previousId) {
  assert(/^[0-9a-f-]{36}$/.test(previousId))
  assert(previousProfile, 'Specify the previous enrollment owner profile')
}
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({ viewport: { width: 1200, height: 900 } })
const page = await context.newPage()
page.setDefaultTimeout(120000)
const turns = []
page.on('request', request => {
  assert.equal(new URL(request.url()).origin, origin)
  if (request.method() === 'POST' && new URL(request.url()).pathname.endsWith('/mastery/turn'))
    turns.push(request.postDataJSON()?.purpose)
})
async function state(id) {
  for (let attempt = 0; attempt < 10; attempt++) {
    const response = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
    if (response.status() === 200) return response.json()
    assert([409, 503].includes(response.status()), 'Unexpected read status ' + response.status())
    await page.waitForTimeout(1000)
  }
  throw Error('Чтение занятия требует сверки. Повторный запрос не отправлен.')
}
try {
  await page.goto(origin + '/?learning=1')
  if (previousId) {
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: previousProfile, exact: true }).click()
    await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
    await page.goto(origin + '/?learning=1&enrollment=' + previousId)
    await page.locator('article.lc-mastery').waitFor()
    const old = await state(previousId)
    console.log('Холодное чтение прежней записи', JSON.stringify({ version: old.version,
      status: old.status, presentations: old.presentations?.length || 0,
      draftRevision: old.draft?.revision, transfers: old.draft?.transfers?.length || 0 }))
    assert.equal(turns.length, 0)
    await page.getByRole('button', { name: /сменить/ }).click()
  }
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  const catalog = await (await context.request.get(origin + '/v2/courses/catalog')).json()
  assert.equal(catalog.enrollments.length, 0, 'Use a fresh profile')
  await page.locator('.lc-grid article').filter({ hasText: '6-го класса' })
    .getByRole('button', { name: 'Начать курс' }).click()
  await page.locator('article.lc-mastery').waitFor()
  const id = new URL(page.url()).searchParams.get('enrollment')
  assert(id)
  console.log('Публичный ID нового зачисления', id)
  let initial = await state(id)
  for (let n = 0; n < 60 && !initial.canStartDiagnostic && !initial.questionId &&
      !initial.presentations?.length && initial.status === 'pending'; n++) {
    await page.waitForTimeout(2000)
    initial = await state(id)
  }
  if (initial.questionId || initial.presentations?.length) {
    console.log('Преподаватель уже выдал действие. Новый запрос не отправлен.')
    assert.deepEqual(turns, [])
    process.exitCode = 0
  } else {
    const diagnostic = page.getByRole('button', { name: 'Начать диагностику' })
    await diagnostic.waitFor()
    assert(initial.canStartDiagnostic)
    const accepted = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/turn'))
    await diagnostic.click()
    const response = await accepted
    assert.equal(response.status(), 200)
    const receipt = await response.json()
    assert(['queued', 'confirmed'].includes(receipt.state), 'Diagnostic receipt requires review')
    assert.deepEqual(turns, ['diagnostic'])
  }
  let view
  for (let i = 0; i < 100; i++) {
    view = await state(id)
    if (['unknown', 'rejected', 'requires_review'].includes(view.status) ||
        ['rejected', 'review'].includes(view.lastAction?.status) || view.questionId || view.presentations?.length ||
        (view.status !== 'pending' && view.version > initial.version)) break
    if (!turns.length) break
    await page.waitForTimeout(3000)
  }
  console.log('Диагностика', JSON.stringify({ version: view.version, status: view.status,
    question: !!view.questionId, criteria: view.assessmentCriteria?.length || 0,
    canAnswerText: !!view.canAnswerText, diagnosticNotice: view.diagnosticNotice, prompt: view.prompt,
    presentations: view.presentations?.map(p => ({ id: p.id, status: p.status, parts: p.shownParts })),
    lastAction: view.lastAction }))
  assert(turns.length <= 1)
  assert(!['unknown', 'rejected', 'requires_review'].includes(view.status), 'Diagnostic requires review')
  assert(!['rejected', 'review'].includes(view.lastAction?.status), 'Diagnostic was not completed')
  assert(view.questionId && view.assessmentCriteria?.length,
    'No bound assessment card was delivered. Text or presentation alone is insufficient. ' +
    (view.diagnosticNotice || ''))
  console.log('Ответ не отправлялся. Оставлено для проверки.')
} finally { await context.close(); await browser.close() }
