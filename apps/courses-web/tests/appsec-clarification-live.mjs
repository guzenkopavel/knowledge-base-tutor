// One explicit action per invocation. A marker prevents repeating an unknown POST.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { mkdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const { LAB_STAGE: stage = 'status', LAB_ENROLLMENT_ID: enrollment,
  LAB_SUBMISSION_ID: submission, LAB_CRITERION_ID: criterion,
  LAB_ASSESSMENT_PROFILE: profile, LAB_REASON: reason,
  LAB_CLARIFICATION: clarification } = process.env
assert(enrollment && submission && profile && ['status', 'appeal', 'review', 'confirm'].includes(stage))
if (stage !== 'status') assert.equal(process.env.LAB_CLARIFICATION_WRITE, '1')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  if (stage === 'review') {
    assert.equal((await context.request.post(origin + '/lab/login/teacher', { headers: { Origin: origin } })).status(), 200)
    await page.goto(origin + '/?learning=1')
    await page.evaluate(() => sessionStorage.setItem('labWho', 'teacher'))
    await page.reload()
    await page.getByRole('button', { name: 'Работы' }).click()
    await page.getByRole('heading', { name: 'Оспоренные фрагменты' }).waitFor()
  } else {
    await page.goto(origin + '/?learning=1')
    await page.getByText('Проверка замысла', { exact: true }).click()
    await page.getByRole('button', { name: profile, exact: true }).click()
    await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
    await page.getByRole('button', { name: 'Работы' }).click()
    await page.getByRole('heading', { name: 'Мои работы' }).waitFor()
  }
  const response = await context.request.get(origin + '/v2/courses/records')
  assert.equal(response.status(), 200)
  const records = await response.json()
  const item = records.items.find(x => x.enrollmentId === enrollment && x.submissionId === submission)
  assert(item)
  const decision = item.decisions.find(x => x.criterionId === criterion)
  if (stage === 'status') {
    console.log(JSON.stringify({ version: item.version, decisions: item.decisions.map(d => ({
      criterion: d.criterionId, revision: d.revision, status: d.status, level: d.level,
      canClarify: d.canClarify, clarified: !!d.clarification, proposed: !!d.recommendation })) }))
  } else {
    assert(criterion && decision && String(item.version) === process.env.LAB_VERSION
      && String(decision.revision) === process.env.LAB_DECISION_REVISION)
    const index = records.items.filter(x => x.variant === item.variant && x.workRevision === item.workRevision)
      .findIndex(x => x.submissionId === submission)
    const article = page.locator('article').filter({ has: page.getByRole('heading', {
      name: item.variant + ' · версия ' + item.workRevision, exact: true }) }).nth(index)
    const block = article.locator('.lc-feedback').nth(item.decisions.indexOf(decision))
    let button, suffix
    if (stage === 'appeal') {
      assert(decision.status === 'current' && decision.canClarify && reason && clarification)
      await block.getByText('Оспорить вывод', { exact: true }).click()
      await block.getByPlaceholder('Основание').fill(reason)
      await block.getByLabel('Моё уточнение').fill(clarification)
      await block.getByRole('checkbox', { name: 'Подтверждаю, что это моё уточнение для пересмотра' }).check()
      button = block.getByRole('button', { name: 'Отправить', exact: true }); suffix = '/appeals'
    } else if (stage === 'review') {
      assert(records.reviewer && decision.status === 'disputed' && decision.clarification && !decision.recommendation && reason)
      assert(['complete', 'partial', 'incorrect', 'unobserved'].includes(process.env.LAB_LEVEL))
      await block.getByText('Предложить решение', { exact: true }).click()
      await block.getByLabel('Предложение').selectOption(process.env.LAB_LEVEL)
      await block.getByPlaceholder('Основание').fill(reason)
      button = block.getByRole('button', { name: 'Отправить', exact: true }); suffix = '/reviews'
    } else {
      assert(decision.status === 'disputed' && decision.clarification && decision.recommendation)
      button = block.getByRole('button', { name: 'Подтвердить пересмотр', exact: true }); suffix = '/confirm-review'
    }
    const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    writeFileSync(join(dir, ['clarification', submission, criterion, stage].join('-') + '.json'),
      JSON.stringify({ submission, criterion, stage }), { flag: 'wx', mode: 0o600 })
    const result = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith(suffix))
    await button.click()
    assert.equal((await result).status(), 200, 'Повтор не выполняется автоматически')
    console.log(JSON.stringify({ stage, accepted: true }))
  }
} finally { await browser.close() }
