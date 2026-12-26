// Recover one reviewed paused transfer. Inspect and verify are read-only.
// A resume attempt is recorded before the click, so a lost ACK never causes
// another POST. The original checkpoint is written before transfer preparation.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
const stage = process.env.LAB_RECOVERY_STAGE || 'inspect'
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
assert(['inspect', 'resume', 'verify'].includes(stage))
const checkpoint = process.env.LAB_TRANSFER_CHECKPOINT ||
  join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '.json')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext()
try {
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push({ path: new URL(r.url()).pathname, body: r.postDataJSON() })
  })
  async function get(path) {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + path)
    assert.equal(r.status(), 200)
    return r.json()
  }
  async function submissions() {
    const index = await get('/meetings')
    const rows = []
    for (const meeting of index.meetingIds) {
      const review = await get('/meetings/' + meeting + '/review')
      for (const s of review.submissions) rows.push([meeting, s.submissionId, s.attemptId, s.workRevision])
    }
    return rows.sort((a, b) => JSON.stringify(a).localeCompare(JSON.stringify(b)))
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  const index = await get('/mastery/transfers')
  assert(index.canTransfer)
  const transferId = process.env.LAB_TRANSFER_ID
  const t = transferId ? index.transfers.find(x => x.id === transferId) : index.transfers[0]
  assert(t, 'Перенос не найден')
  if (stage === 'inspect') {
    assert.deepEqual(writes, [])
    console.log('Перенос', JSON.stringify(t))
  } else {
    assert(transferId && process.env.LAB_TRANSFER_REVISION && process.env.LAB_TRANSFER_KEY,
      'Укажите проверенные ID, версию и ключ переноса')
    const saved = JSON.parse(readFileSync(checkpoint, 'utf8'))
    const baseline = saved.forward
    assert(baseline && baseline.questionId && baseline.draftRevision > 0)
    assert.equal(t.id, transferId)
    assert.equal(t.requestKey, process.env.LAB_TRANSFER_KEY)
    assert.equal(t.source, 'deeptutor')
    assert.equal(t.target, 'portable')
    assert.equal(t.generation, baseline.generation + 1)
    if (stage === 'resume') {
      assert(!saved.recovery, 'Попытка уже зафиксирована. Используйте только verify.')
      assert.equal(t.revision, Number(process.env.LAB_TRANSFER_REVISION))
      assert.equal(t.status, 'paused')
      assert.equal(t.checksum, null)
      assert.equal(t.report.verified, false)
      const frozen = await get('/mastery')
      assert.equal(frozen.status, 'frozen')
      assert.equal(frozen.generation, baseline.generation)
      assert.deepEqual(await submissions(), baseline.submissions)
      await page.getByText('Перенос исполнителя занятия').click()
      const button = page.getByRole('button', { name: 'Повторить сверку и переключить' })
      await button.waitFor()
      saved.recovery = { id: t.id, revision: t.revision, requestKey: t.requestKey, attempted: true }
      writeFileSync(checkpoint, JSON.stringify(saved), { mode: 0o600 })
      const response = page.waitForResponse(r => r.request().method() === 'POST' &&
        new URL(r.url()).pathname.endsWith('/mastery/transfers/' + t.id + '/move'))
      await button.click()
      const receipt = await response
      assert.equal(receipt.status(), 200)
      assert.equal(writes.length, 1)
      assert.deepEqual(writes[0].body, { action: 'commit' })
    } else {
      assert(saved.recovery?.attempted && saved.recovery.id === t.id)
    }
    const after = (await get('/mastery/transfers')).transfers.find(x => x.id === t.id)
    assert(after && after.status === 'switched' && after.report.verified && after.checksum,
      'Переключение не подтверждено. Повторная отправка запрещена.')
    const view = await get('/mastery')
    assert.equal(view.generation, t.generation)
    assert.equal(view.questionId, baseline.questionId)
    assert.equal(view.draft?.revision, baseline.draftRevision)
    assert.deepEqual(await submissions(), baseline.submissions)
    if (stage === 'verify') assert.deepEqual(writes, [])
    console.log('Переключение проверено', { id: after.id, generation: view.generation,
      checksum: after.checksum, draftRevision: view.draft.revision })
  }
} finally { await context.close(); await browser.close() }
