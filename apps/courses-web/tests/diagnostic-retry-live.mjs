// Explicitly retry a diagnostic after a verified unchanged outcome.
// The opt-in and expected version must be supplied for a new agreed run.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_ASSESSMENT_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
assert(process.env.LAB_EXPECT_VERSION, 'Provide the reviewed mastery version')
const origin = 'http://127.0.0.1:19550'
const previousCommand = process.env.LAB_PREVIOUS_REJECTED_COMMAND
if (previousCommand) assert.match(previousCommand, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
  id + '-diagnostic-retry-v' + process.env.LAB_EXPECT_VERSION +
  (previousCommand ? '-' + previousCommand : '') + '.json')
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext()
try {
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const turns = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
      turns.push(r.postDataJSON()?.purpose)
  })
  const state = async () => {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto(origin + '/?learning=1')
  if (['pilot-f9-ac03', 'pilot-f6-f1-ac02', 'pilot-f6-f1-ac03', 'pilot-transfer-f6'].includes(process.env.LAB_ACTOR)) {
    const login = await context.request.post(origin + '/lab/login/' + process.env.LAB_ACTOR, { headers: { Origin: origin } })
    assert.equal(login.status(), 200)
    await page.evaluate(actor => sessionStorage.setItem('labWho', actor), process.env.LAB_ACTOR)
    await page.reload()
  } else {
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: profile, exact: true }).click()
  }
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await state()
  assert(before.canStartDiagnostic && !before.questionId && !before.presentations?.length)
  assert.equal(String(before.version), process.env.LAB_EXPECT_VERSION)
  if (process.env.LAB_DIAGNOSTIC_INITIAL === '1') {
    assert.equal(before.lastAction, null, 'Начальная диагностика уже запрашивалась')
  } else if (process.env.LAB_DIAGNOSTIC_AFTER_ANSWER === '1') {
    assert.equal(before.lastAction?.purpose, 'answer')
    assert.equal(before.lastAction?.status, 'confirmed')
  } else {
    assert.equal(before.lastAction?.purpose, 'diagnostic')
    assert(
      (before.lastAction?.status === 'rejected' && before.lastAction?.reason === 'native_failed_unchanged') ||
      before.lastAction?.status === 'confirmed',
      'Previous diagnostic must be terminal and reviewed',
    )
  }
  if (process.env.LAB_DIAGNOSTIC_PREFERENCE) {
    await page.getByLabel('Тема диагностики (необязательно)').fill(process.env.LAB_DIAGNOSTIC_PREFERENCE)
  }
  writeFileSync(marker, JSON.stringify({ version: before.version, generation: before.generation }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Начать диагностику' }).click()
  assert.equal((await response).status(), 200)
  assert.deepEqual(turns, ['diagnostic'])
  console.log('Один диагностический запрос принят. Ожидаем результат без повторной отправки.')
  let view
  for (let n = 0; n < 100; n++) {
    view = await state()
    if (view.questionId || ['rejected', 'review', 'confirmed'].includes(view.lastAction?.status)) break
    await page.waitForTimeout(3000)
  }
  console.log('Диагностика', JSON.stringify({ version: view.version, status: view.status,
    question: !!view.questionId, criteria: view.assessmentCriteria?.length || 0,
    presentations: view.presentations?.map(p => ({ id: p.id, status: p.status })),
    lastAction: view.lastAction }))
  assert.deepEqual(turns, ['diagnostic'])
  assert((view.questionId && view.assessmentCriteria?.length) ||
    (view.lastAction?.status === 'confirmed' && view.presentations?.some(p => p.status === 'queued')),
  'Оценочная карточка или показ не выданы')
} finally { await context.close(); await browser.close() }
