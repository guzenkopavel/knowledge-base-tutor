// Ask one clarification about the current F1 card. No answer is submitted.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_CLARIFY_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-clarification.json')
assert(!existsSync(marker), 'Уточнение уже запрошено. Проверьте журнал без повтора.')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push({ path: new URL(r.url()).pathname, purpose: r.postDataJSON()?.purpose })
  })
  async function get(path) {
    for (let n = 0; n < 180; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + path)
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(1000)
    }
    throw Error('Чтение требует сверки')
  }
  async function submissions() {
    const rows = []
    for (const m of (await get('/meetings')).meetingIds)
      for (const s of (await get('/meetings/' + m + '/review')).submissions)
        rows.push([m, s.submissionId, s.attemptId, s.workRevision])
    return rows.sort((a,b) => JSON.stringify(a).localeCompare(JSON.stringify(b)))
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await get('/mastery')
  assert(before.questionId && ['ready', 'waiting_input'].includes(before.status))
  assert(before.prompt.includes('Какой путь прошло тело за время остановки'))
  assert(!before.trainingConsent, 'Нужно отдельно согласовать смену режима')
  const history = await submissions()
  await page.getByText('Задать вопрос преподавателю').click()
  await page.getByLabel('Ваш вопрос', { exact: true }).fill(
    'В задании вопрос о пути за время остановки. Уточните, пожалуйста, за какой промежуток нужно назвать путь, без решения и подсказки')
  writeFileSync(marker, JSON.stringify({ questionId: before.questionId, generation: before.generation,
    version: before.version, history }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Спросить преподавателя' }).click()
  const r = await response
  assert.equal(r.request().postDataJSON().purpose, 'help')
  if (r.status() !== 200) {
    console.log('Уточнение отклонено HTTP', r.status())
    throw Error('Уточнение не принято. Повтор запрещён.')
  }
  let after
  for (let n = 0; n < 180; n++) {
    after = await get('/mastery')
    if (after.lastAction?.kind === 'help' && ['confirmed', 'rejected', 'review'].includes(after.lastAction.status)) break
    await page.waitForTimeout(1000)
  }
  assert.equal(after.questionId, before.questionId)
  assert.equal(after.generation, before.generation)
  assert.deepEqual(after.draft, before.draft)
  assert.deepEqual(await submissions(), history)
  assert.equal(writes.filter(w => w.path.endsWith('/mastery/turn')).length, 1)
  assert.equal(writes.filter(w => w.purpose === 'answer').length, 0)
  console.log('Уточнение', { lastAction: after.lastAction, questionPreserved: true,
    submissionsUnchanged: true, messages: after.messages?.slice(-2) })
} finally { await browser.close() }
