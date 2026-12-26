// One read-only provider reconciliation after a proven rejected submission.
// The HTTP command is durable but does not call the model or submit work.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync, existsSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'
assert.equal(process.env.LAB_ASSESSMENT_RECOVER_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
const previous = JSON.parse(readFileSync(join(dir, id + '-submission.json'), 'utf8'))
const missing = process.env.LAB_RECONCILE_MISSING === '1'
const verify = process.env.LAB_RECOVERY_VERIFY === '1'
const marker = join(dir, id + (missing ? '-restore-presentation.json' : '-reconcile-after-rejection.json'))
assert(verify ? existsSync(marker) : !existsSync(marker), 'Сверка уже запрошена. Проверьте результат без повторной операции.')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  async function get(path) {
    for (let n = 0; n < 60; n++) {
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
  if (verify) {
    const expected = JSON.parse(readFileSync(marker, 'utf8'))
    const after = await get('/mastery')
    assert.equal(after.questionId, expected.questionId)
    assert.equal(after.generation, expected.generation)
    assert.equal(after.draft?.revision, expected.revision)
    assert.equal(after.draft.origins['criterion:stop']?.source, 'edited_transcript')
    assert(['ready', 'waiting_input'].includes(after.status))
    const p = after.presentations.find(p => p.id === process.env.LAB_PRESENTATION_ID)
    assert(p && p.status === 'shown' && p.shownParts.includes('ruler'))
    const baseline = JSON.parse(readFileSync(join(dir, id + '.json'), 'utf8')).forward
    assert.deepEqual(await submissions(), baseline.submissions)
    assert.deepEqual(writes, [])
    await page.getByRole('button', { name: 'Отправить', exact: true }).waitFor()
    console.log('Показ восстановлен без новой операции', { version: after.version,
      draftRevision: after.draft.revision, presentation: p.id })
    process.exitCode = 0
  } else {
  const before = await get('/mastery')
  assert.equal(before.lastAction?.status, 'rejected')
  assert.equal(before.lastAction?.reason, 'not_started')
  assert.equal(before.generation, previous.generation)
  assert.equal(before.questionId, previous.questionId)
  assert.equal(before.draft?.revision, previous.draftRevision + 1)
  assert.equal(before.draft.origins['criterion:stop']?.source, 'edited_transcript')
  if (missing) {
    assert(['ready', 'waiting_input'].includes(before.status))
    assert.equal(before.presentations?.length || 0, 0)
    assert.equal(process.env.LAB_PRESENTATION_ID, '8e792bb3-126d-48fe-9231-85cb5cd313e1')
  }
  const history = await submissions()
  const button = page.getByRole('button', { name: 'Сверить журнал занятия' })
  await button.waitFor()
  writeFileSync(marker, JSON.stringify({ questionId: before.questionId, revision: before.draft.revision,
    generation: before.generation }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/recover'))
  await button.click()
  assert.equal((await response).status(), 200)
  let after
  for (let n = 0; n < 60; n++) {
    after = await get('/mastery')
    if (['ready', 'waiting_input'].includes(after.status)) break
    await page.waitForTimeout(1000)
  }
  assert(['ready', 'waiting_input'].includes(after.status), 'Журнал не сверён')
  assert.equal(after.questionId, before.questionId)
  assert.equal(after.generation, before.generation)
  assert.deepEqual(after.draft, before.draft)
  if (missing) {
    const p = after.presentations.find(p => p.id === process.env.LAB_PRESENTATION_ID)
    assert(p && p.status === 'shown' && p.shownParts.includes('ruler'),
      'Прежний показ не восстановлен. Повторная сверка запрещена.')
  } else assert.deepEqual(after.presentations, before.presentations)
  assert.deepEqual(await submissions(), history)
  assert.equal(writes.length, 1)
  assert(writes[0].endsWith('/mastery/recover'))
  await page.getByRole('button', { name: 'Отправить', exact: true }).waitFor()
  console.log('Журнал сверён', { version: after.version, status: after.status,
    draftRevision: after.draft.revision, questionPreserved: true, submissionsUnchanged: true })
  }
} finally { await browser.close() }
