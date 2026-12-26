// One explicit transfer operation per invocation. No lesson turn is submitted.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'
assert.equal(process.env.LAB_TRANSFER_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
const stage = process.env.LAB_TRANSFER_STAGE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
assert(['prepare', 'commit', 'rollback-prepare', 'rollback-commit', 'cancel'].includes(stage))
const origin = 'http://127.0.0.1:19550'
const checkpoint = process.env.LAB_TRANSFER_CHECKPOINT ||
  join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '.json')
const direction = stage.startsWith('rollback') ? 'rollback' : 'forward'
function readCheckpoint() {
  assert(existsSync(checkpoint), 'Нет контрольной записи до подготовки')
  return JSON.parse(readFileSync(checkpoint, 'utf8'))
}
function saveCheckpoint(value) {
  mkdirSync(dirname(checkpoint), { recursive: true, mode: 0o700 })
  writeFileSync(checkpoint, JSON.stringify(value), { mode: 0o600 })
}
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext()
try {
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  const get = async suffix => {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery' + suffix)
    assert.equal(r.status(), 200)
    return r.json()
  }
  const history = async () => {
    const base = origin + '/v2/courses/enrollments/' + id + '/meetings'
    const index = await context.request.get(base)
    assert.equal(index.status(), 200)
    const { meetingIds } = await index.json()
    const submissions = []
    for (const meeting of meetingIds) {
      const response = await context.request.get(base + '/' + meeting + '/review')
      assert.equal(response.status(), 200)
      const review = await response.json()
      for (const s of review.submissions)
        submissions.push([meeting, s.submissionId, s.attemptId, s.workRevision])
    }
    return submissions.sort((a, b) => JSON.stringify(a).localeCompare(JSON.stringify(b)))
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  const before = await get('')
  assert(before.canTransfer, 'Нет права переноса')
  const list = await get('/transfers')
  assert(list.canTransfer)
  const active = list.transfers.find(t => ['frozen', 'prepared', 'paused'].includes(t.status))
  const prior = list.transfers.find(t => t.status === 'switched')
  const panel = page.getByText('Перенос исполнителя занятия')
  await panel.click()
  let name
  if (stage === 'prepare') {
    assert(!active && !prior && before.questionId && before.draft?.revision > 0)
    name = 'Подготовить перенос к локальному исполнителю'
  } else if (stage === 'rollback-prepare') {
    assert(!active && prior?.target === 'portable')
    name = 'Подготовить возврат к DeepTutor'
  } else {
    assert(active && ['prepared', 'paused'].includes(active.status))
    if (stage === 'commit') assert.equal(active.target, 'portable')
    if (stage === 'rollback-commit') assert.equal(active.target, 'deeptutor')
    if (stage !== 'cancel') {
      assert.equal(active.status, 'prepared', 'Приостановленный перенос требует отдельной диагностики')
      assert(active.checksum, 'Нет контрольной суммы подготовленного снимка')
    }
    name = stage === 'cancel' ? 'Отменить перенос' :
      active.status === 'paused' ? 'Повторить сверку и переключить' : 'Подтвердить переключение'
  }
  let expected
  if (stage === 'prepare' || stage === 'rollback-prepare') {
    const submissions = await history()
    if (stage === 'prepare')
      assert(before.questionId && before.draft?.revision > 0, 'Нет сохранённой работы до подготовки')
    else {
      assert(/^[0-9a-f-]{36}$/.test(process.env.LAB_CLOSED_WORK_ID || ''))
      assert(Number(process.env.LAB_CLOSED_WORK_REVISION) > 0)
      assert(submissions.some(([, submission, , revision]) =>
        submission === process.env.LAB_CLOSED_WORK_ID &&
        revision === Number(process.env.LAB_CLOSED_WORK_REVISION)), 'Закрытая работа отсутствует в истории')
    }
    const saved = existsSync(checkpoint) ? readCheckpoint() : {}
    assert(!saved[direction], 'Контрольная запись этого направления уже существует')
    expected = { generation: before.generation, questionId: before.questionId,
      draftRevision: before.draft?.revision ?? null, submissions }
    if (stage === 'rollback-prepare')
      expected.closedSubmission = { id: process.env.LAB_CLOSED_WORK_ID,
        workRevision: Number(process.env.LAB_CLOSED_WORK_REVISION) }
    saveCheckpoint({ ...saved, [direction]: expected })
  } else if (stage !== 'cancel') {
    const saved = readCheckpoint()
    const key = stage === 'rollback-commit' ? 'rollback' : 'forward'
    expected = saved[key]
    assert(expected && expected.transferId === active.id && expected.checksum === active.checksum,
      'Подготовленный перенос не совпадает с контрольной записью')
  }
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.includes('/mastery/transfers'))
  await page.getByRole('button', { name }).click()
  const result = await response
  assert.equal(result.status(), 200)
  assert.equal(writes.filter(p => p.includes('/mastery/transfers')).length, 1,
    'Ожидалась одна операция переноса')
  assert(!writes.some(p => /\/mastery\/(turn|draft)$/.test(p)), 'Учебная работа не должна отправляться')
  const after = await get('/transfers')
  const latest = after.transfers[0]
  if (stage === 'prepare' || stage === 'rollback-prepare') {
    assert.equal(latest.status, 'prepared')
    assert(latest.checksum, 'Нет контрольной суммы')
    const saved = readCheckpoint()
    saveCheckpoint({ ...saved, [direction]: { ...expected, transferId: latest.id, checksum: latest.checksum } })
  }
  else if (stage === 'cancel') assert.equal(latest.status, 'cancelled')
  else {
    assert.equal(latest.status, 'switched')
    assert(latest.report.verified, 'Снимок не подтверждён после переключения')
    if (stage === 'rollback-commit' && expected.closedSubmission)
      assert(latest.report.delta, 'Изменение после первого переключения не отражено')
    assert.equal(latest.checksum, expected.checksum)
    const view = await get('')
    assert(view.generation > expected.generation)
    assert.equal(view.questionId, expected.questionId)
    assert.equal(view.draft?.revision ?? null, expected.draftRevision)
    assert.deepEqual(await history(), expected.submissions, 'История сдач изменилась при переносе')
  }
  console.log('Перенос', stage, latest.status, 'поколение', latest.generation)
} finally { await context.close(); await browser.close() }
