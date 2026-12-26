// One explicit diagnostic request for a reviewed synthetic enrollment.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_PILOT_DIAGNOSTIC_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_PROFILE
const expected = process.env.LAB_EXPECT_VERSION, preference = process.env.LAB_DIAGNOSTIC_PREFERENCE || ''
const stage = process.env.LAB_DIAGNOSTIC_STAGE || 'initial'
assert(['initial', 'after-intro', 'privacy', 'privacy-consent', 'privacy-retry', 'journey', 'journey-retry'].includes(stage))
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && expected && preference.length <= 1000)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
  id + (stage === 'initial' ? '-diagnostic-once' : '-diagnostic-' + stage) + '.json')
assert(!existsSync(marker), 'Диагностика уже запрашивалась. Повтор запрещён.')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const turns = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
      turns.push(r.postDataJSON()?.purpose)
  })
  async function read() {
    for (let n = 0; n < 60; n++) {
      try {
        const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
        if (r.status() === 200) return r.json()
        assert([409, 503].includes(r.status()))
      } catch (e) { if (!/ECONNREFUSED|Timeout/.test(String(e))) throw e }
      await page.waitForTimeout(2000)
    }
    throw Error('Чтение недоступно')
  }
  await page.goto(origin + '/?learning=1')
  if (['pilot-f6-f1-ac02', 'pilot-f6-f1-recheck', 'pilot-f9-ac03'].includes(process.env.LAB_ACTOR)) {
    const actor = process.env.LAB_ACTOR
    const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
    assert.equal(login.status(), 200)
    await page.evaluate(a => sessionStorage.setItem('labWho', a), actor)
    await page.reload()
  } else {
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: profile, exact: true }).click()
  }
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await read()
  assert.equal(String(before.version), expected)
  assert(before.canStartDiagnostic && !before.questionId)
  if (stage === 'after-intro') {
    assert.equal(before.lastAction?.purpose, 'answer')
    assert.equal(before.lastAction?.status, 'confirmed')
    assert(!before.presentations.length && preference, 'Resume the completed introductory meeting first')
  } else if (stage === 'initial') assert(!before.presentations.length)
  else if (stage === 'journey-retry') {
    assert(before.lastAction?.purpose === 'diagnostic' && before.lastAction.status === 'rejected' &&
      before.lastAction.reason === 'native_failed_unchanged', 'Повтор допустим только после подтверждённого отказа без изменений')
  } else assert(before.lastAction?.status === 'confirmed', 'Сначала сверить предыдущее действие')
  if (stage === 'privacy-consent') {
    assert.equal(before.lastAction?.purpose, 'diagnostic')
    assert(preference, 'Укажите явно подтверждённую тему диагностики')
  }
  if (stage === 'journey' || stage === 'journey-retry') {
    if (stage === 'journey') assert.equal(before.lastAction?.purpose, 'message')
    assert(before.presentations.some(p => p.public.source.id === 'learning-demo:F1-ruler' &&
      p.public.mode === 'training' && p.status === 'shown'), 'Сначала сверить прежний пример F1')
    assert(preference, 'Укажите явную просьбу о новой самостоятельной задаче')
  }
  assert(['ready', 'waiting_input'].includes(before.status))
  assert(!['queued', 'sent', 'unknown', 'review'].includes(before.lastAction?.status))
  if (preference) await page.getByLabel('Тема диагностики (необязательно)').fill(preference)
  writeFileSync(marker, JSON.stringify({ version: before.version, generation: before.generation }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Начать диагностику' }).click()
  const r = await response
  assert.equal(r.status(), 200)
  assert.equal(r.request().postDataJSON()?.text, preference.trim())
  let after
  for (let n = 0; n < 120; n++) {
    after = await read()
    if (after.lastAction?.purpose === 'diagnostic' && ['rejected', 'review'].includes(after.lastAction.status)) break
    if (after.version > before.version && after.lastAction?.purpose === 'diagnostic' && after.lastAction.status === 'confirmed') break
    await page.waitForTimeout(3000)
  }
  assert.deepEqual(turns, ['diagnostic'])
  console.log('Диагностика', { version: after.version, lastAction: after.lastAction,
    questionId: after.questionId, prompt: after.prompt, criteria: after.assessmentCriteria,
    presentations: after.presentations.map(p => ({ source: p.public.source.id, status: p.status })) })
} finally { await browser.close() }
