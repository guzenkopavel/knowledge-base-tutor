// One explicit reviewer proposal for an existing disputed synthetic work.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { mkdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_REVIEWER_WRITE, '1')
const { LAB_ENROLLMENT_ID: enrollment, LAB_SUBMISSION_ID: submission,
  LAB_CRITERION_ID: criterion, LAB_DECISION_REVISION: revision, LAB_VERSION: version,
  LAB_REASON: reason } = process.env
assert(enrollment && submission && criterion && revision && version && reason)
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const login = await context.request.post(origin + '/lab/login/teacher', { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  const recordsResponse = await context.request.get(origin + '/v2/courses/records')
  assert.equal(recordsResponse.status(), 200)
  const records = await recordsResponse.json()
  assert.equal(records.reviewer, true)
  const item = records.items.find(x => x.enrollmentId === enrollment && x.submissionId === submission)
  assert(item && String(item.version) === version)
  const decision = item.decisions.find(d => d.criterionId === criterion && String(d.revision) === revision)
  assert(decision && decision.status === 'disputed' && decision.request && !decision.recommendation)
  const page = await context.newPage()
  await page.goto(origin + '/?learning=1')
  await page.evaluate(() => sessionStorage.setItem('labWho', 'teacher'))
  await page.reload()
  await page.getByRole('button', { name: 'Работы' }).click()
  await page.getByRole('heading', { name: 'Оспоренные фрагменты' }).waitFor()
  const index = records.items.filter(x => x.variant === item.variant && x.workRevision === item.workRevision)
    .findIndex(x => x.submissionId === submission)
  const article = page.locator('article').filter({ has: page.getByRole('heading', {
    name: item.variant + ' · версия ' + item.workRevision, exact: true }) }).nth(index)
  const block = article.locator('.lc-feedback').nth(item.decisions.indexOf(decision))
  await block.getByText('Предложить решение', { exact: true }).click()
  await block.getByLabel('Предложение').selectOption('complete')
  await block.getByPlaceholder('Основание').fill(reason)
  const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
  mkdirSync(dir, { recursive: true, mode: 0o700 })
  writeFileSync(join(dir, ['reviewer', submission, criterion, revision].join('-') + '.json'),
    JSON.stringify({ submission, criterion, revision }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST'
    && new URL(r.url()).pathname.endsWith('/reviews'))
  await block.getByRole('button', { name: 'Отправить' }).click()
  assert.equal((await response).status(), 200, 'Повтор автоматически не выполняется')
  console.log('Предложение проверяющего отправлено. Требуется отдельное подтверждение ученика.')
} finally { await browser.close() }
