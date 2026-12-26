// Explicit, one-action-at-a-time continuation of a synthetic AppSec enrollment.
// No inference is retried. See appsec-continuation.md for the operator contract.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { mkdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_APPSEC_CONTINUE, '1')
const id = process.env.LAB_ENROLLMENT_ID
const profile = process.env.LAB_ASSESSMENT_PROFILE
const stage = process.env.LAB_STAGE
const stages = ['status', 'show', 'show-help', 'help', 'diagnostic', 'example', 'draft', 'submit',
  'practice', 'decline', 'close', 'resume', 'report', 'resolve', 'correction', 'review',
  'appeal', 'confirm-review', 'reconcile',
  'progress', 'plan', 'homework', 'repeat', 'records']
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && stages.includes(stage))
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext({ viewport: { width: 1400, height: 1000 } })
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    const url = new URL(r.url())
    assert.equal(url.origin, origin)
    if (r.method() === 'POST' && url.pathname.startsWith('/v2/courses/') && !url.pathname.endsWith('/observe'))
      writes.push(url.pathname)
  })
  async function get(path) {
    const r = await context.request.get(origin + '/v2/courses' + path, { timeout: 120000 })
    assert.equal(r.status(), 200, 'Чтение недоступно: ' + path)
    return r.json()
  }
  const root = '/enrollments/' + id
  const read = () => get(root + '/mastery')
  const reviewer = stage === 'resolve'
  await page.goto(origin + '/?learning=1')
  if (['pilot-f9-ac03', 'pilot-f6-f1-ac02'].includes(process.env.LAB_ACTOR) && !reviewer) {
    const login = await context.request.post(origin + '/lab/login/' + process.env.LAB_ACTOR, { headers: { Origin: origin } })
    assert.equal(login.status(), 200)
    await page.evaluate(actor => sessionStorage.setItem('labWho', actor), process.env.LAB_ACTOR)
    await page.reload()
  } else {
    await page.getByText(reviewer ? 'Проверяющий' : 'Проверка замысла', { exact: true }).click()
    await page.getByRole('button', { name: profile, exact: true }).click()
  }
  if (!reviewer) {
    await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
    await page.goto(origin + '/?learning=1&enrollment=' + id)
    await page.locator('article.lc-mastery').waitFor()
  } else await page.getByRole('heading', { name: 'Оспоренные фрагменты' }).waitFor()
  const before = reviewer ? null : await read()
  function summary(v) {
    return { version: v.version, generation: v.generation, status: v.status,
      actionId: v.actionId, questionId: v.questionId, lastAction: v.lastAction,
      canAskHelp: v.canAskHelp, canStartDiagnostic: v.canStartDiagnostic,
      trainingConsent: v.trainingConsent?.status, draftRevision: v.draft?.revision || 0,
      criteria: v.assessmentCriteria?.map(c => ({ id: c.id, title: c.title, unit: c.unit })),
      messages: v.messages.filter(m => m.role === 'teacher').map(m => ({ id: m.id })),
      presentations: v.presentations?.map(p => ({ id: p.id, revision: p.revision,
        mode: p.public.mode, source: p.public.source.id, status: p.status,
        requiredParts: p.requiredParts, shownParts: p.shownParts, canRequestExampleTask: p.canRequestExampleTask })) }
  }
  function fence(scope) {
    // The marker precedes the click. An unknown acknowledgement never permits a repeat.
    const key = [id, stage, scope].join('-').replace(/[^a-zA-Z0-9_-]/g, '_')
    const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
    mkdirSync(dir, { recursive: true, mode: 0o700 })
    writeFileSync(join(dir, key + '.json'), JSON.stringify({ id, stage, scope }), { mode: 0o600, flag: 'wx' })
  }
  function expectVersion() {
    assert.equal(String(before.version), process.env.LAB_VERSION, 'Версия изменилась')
    assert.equal(String(before.generation), process.env.LAB_GENERATION, 'Поколение изменилось')
  }
  async function post(button, suffix, purpose) {
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith(suffix))
    await button.click()
    const r = await response
    assert.equal(r.status(), 200, 'Запрос отклонён. Повтор автоматически не выполняется.')
    if (purpose) assert.equal(r.request().postDataJSON()?.purpose, purpose)
    return r
  }
  async function waitTurn(purpose) {
    for (let n = 0; n < 120; n++) {
      // The projection can briefly conflict while a worker commits its receipt.
      // Only retry this GET. The submitted turn is never sent again.
      const response = await context.request.get(origin + '/v2/courses' + root + '/mastery', { timeout: 120000 })
      if (response.status() === 409) {
        await page.waitForTimeout(3000)
        continue
      }
      assert.equal(response.status(), 200, 'Не удалось прочитать результат действия.')
      const v = await response.json()
      if (v.lastAction?.purpose === purpose && ['confirmed', 'rejected', 'review'].includes(v.lastAction.status)
          && (v.version > before.version || v.lastAction.status !== before.lastAction?.status ||
            (purpose === 'help' && v.messages.length > before.messages.length))) return v
      await page.waitForTimeout(3000)
    }
    throw Error('Исход не подтверждён. Повторная отправка запрещена.')
  }
  if (stage === 'status') console.log(JSON.stringify({ ...summary(before),
    ...(process.env.LAB_SHOW_TEXT === '1' ? { prompt: before.prompt, parts: before.parts,
      messages: before.messages.filter(m => m.role === 'teacher').map(m => ({ id: m.id, text: m.text })) } : {}) }))
  else if (['progress', 'plan', 'records', 'homework', 'repeat', 'appeal', 'confirm-review'].includes(stage)) {
    const section = stage === 'homework' || stage === 'repeat' ? 'План'
      : stage === 'progress' ? 'Прогресс' : stage === 'plan' ? 'План' : 'Работы'
    await page.getByRole('button', { name: section, exact: true }).click()
    if (section === 'План') {
      const plan = await get('/plan')
      const items = plan.items.filter(x => x.enrollmentIds.includes(id))
      console.log(JSON.stringify({ stage, items: items.map(x => ({ id: x.id, title: x.title,
        state: x.state, nativeReviewAt: x.nativeReviewAt, deadlineAt: x.deadlineAt,
        decisionExpiresAt: x.decisionExpiresAt })) }))
      if (stage === 'homework' || stage === 'repeat') {
        assert(items.length, 'Нет доступных заданий или повторений для зачисления')
        const item = items.find(x => x.id === process.env.LAB_PLAN_ITEM_ID)
        assert(item, 'Укажите конкретный LAB_PLAN_ITEM_ID из текущего плана')
        if (stage === 'repeat') assert(item.state === 'review' && item.step !== 'homework', 'Это не повторение')
        else assert(item.step === 'homework' && ['assigned', 'draft', 'correction', 'waiting'].includes(item.state),
          'Это не домашняя работа')
        const card = page.locator('article').filter({ has: page.getByRole('heading', { name: item.title, exact: true }) })
        await card.getByRole('button', { name: /^Открыть курс/ }).first().click()
        await page.locator('article.lc-mastery').waitFor()
        console.log('Открыта существующая работа', JSON.stringify(summary(await read())))
      }
    } else if (stage === 'appeal' || stage === 'confirm-review') {
      const records = await get('/records')
      const item = records.items.find(x => x.enrollmentId === id && x.submissionId === process.env.LAB_SUBMISSION_ID)
      assert(item && !records.reviewer && String(item.version) === process.env.LAB_VERSION)
      const decision = item.decisions.find(d => d.criterionId === process.env.LAB_CRITERION_ID &&
        String(d.revision) === process.env.LAB_DECISION_REVISION)
      assert(decision)
      const article = page.locator('article').filter({ has: page.getByRole('heading', {
        name: item.variant + ' · версия ' + item.workRevision, exact: true }) }).nth(
          records.items.filter(x => x.variant === item.variant && x.workRevision === item.workRevision).findIndex(x => x.submissionId === item.submissionId))
      const block = article.locator('.lc-feedback').nth(item.decisions.indexOf(decision))
      if (stage === 'appeal') {
        assert(decision.status === 'current' && !decision.recommendation && process.env.LAB_REASON)
        await block.getByText('Оспорить вывод', { exact: true }).click()
        await block.getByPlaceholder('Основание').fill(process.env.LAB_REASON)
      } else assert(decision.recommendation)
      fence(item.submissionId + '-' + decision.criterionId + '-' + decision.revision)
      await post(block.getByRole('button', { name: stage === 'appeal' ? 'Отправить' : 'Подтвердить пересмотр', exact: true }),
        root + (stage === 'appeal' ? '/appeals' : '/confirm-review'))
    } else {
      await page.getByRole('heading', { name: stage === 'progress' ? 'Чему я научился' : 'Мои работы' }).waitFor()
      console.log(JSON.stringify({ stage, visible: true }))
    }
    if (!['appeal', 'confirm-review'].includes(stage)) assert.deepEqual(writes, [])
  } else if (stage === 'review') {
    await page.getByRole('button', { name: 'Возобновить встречу' }).waitFor()
    const meeting = await get(root + '/mastery/meeting')
    assert.equal(meeting.status, 'closed')
    const review = await get(root + '/meetings/' + meeting.id + '/review')
    await page.getByRole('region', { name: 'Разбор встречи' }).waitFor()
    console.log(JSON.stringify({ meeting: meeting.id, status: review.status,
      submissions: review.submissions.map(s => ({ id: s.submissionId, status: s.status,
        ...(process.env.LAB_SHOW_REASONS === '1' ? { nativeVerdict: s.nativeVerdict } : {}),
        criteria: s.criteria.map(c => ({ id: c.criterionId, status: c.status,
          ...(process.env.LAB_SHOW_REASONS === '1' ? { level: c.level, reason: c.reason } : {}) })) })) }))
  } else if (stage === 'resolve') {
    const reportId = process.env.LAB_REPORT_ID
    assert(reportId && /^[0-9a-f-]{36}$/.test(reportId))
    const reports = await get('/explanation-reviews')
    const report = reports.reports.find(r => r.id === reportId && r.status === 'pending')
    assert(report && String(report.revision) === process.env.LAB_VERSION)
    const index = reports.reports.findIndex(r => r.id === reportId)
    // The queue may also contain reports for other enrollments. Locate the exact reason.
    const article = page.getByRole('region', { name: 'Жалобы на объяснения' }).locator('article').nth(index)
    await article.getByText(report.reason, { exact: true }).waitFor()
    assert(process.env.LAB_CORRECTION && process.env.LAB_REASON)
    await article.getByLabel('Решение').selectOption('correct')
    await article.getByLabel('Исправленный текст').fill(process.env.LAB_CORRECTION)
    await article.getByLabel('Основание решения').fill(process.env.LAB_REASON)
    fence(reportId + '-' + report.revision)
    await post(article.getByRole('button', { name: 'Сохранить решение' }), '/explanation-reviews/' + reportId + '/resolve')
  } else {
    expectVersion()
    if (stage === 'show') {
      const p = before.presentations?.find(x => x.id === process.env.LAB_PRESENTATION_ID)
      assert(p && String(p.revision) === process.env.LAB_PRESENTATION_REVISION && p.status !== 'shown')
      const index = before.presentations.indexOf(p)
      const surface = page.getByRole('region', { name: 'Показ преподавателя' }).nth(index)
      for (const part of p.requiredParts) {
        const current = (await read()).presentations.find(x => x.id === p.id)
        if (current?.shownParts.includes(part)) continue
        await surface.locator('[data-visible-part=' + JSON.stringify(part) + ']').first().scrollIntoViewIfNeeded()
        let seen = false
        for (let n = 0; n < 60; n++) {
          const current = (await read()).presentations.find(x => x.id === p.id)
          if (current?.shownParts.includes(part)) { seen = true; break }
          await page.waitForTimeout(1000)
        }
        assert(seen, 'Нет подтверждения показа части ' + part)
      }
      console.log(JSON.stringify(summary(await read())))
    } else if (stage === 'show-help') {
      const target = process.env.LAB_MESSAGE_ID
      const message = before.messages.filter(m => m.role === 'teacher').at(-1)
      assert(message && message.id === target && message.actionId === before.actionId)
      const chunks = page.locator('.lc-prompt').last().locator('.lc-visible-tutor [data-from]')
      assert(await chunks.count(), 'Нет отображаемой подсказки')
      for (const chunk of await chunks.all()) {
        const from = Number(await chunk.getAttribute('data-from'))
        const to = Number(await chunk.getAttribute('data-to'))
        await chunk.scrollIntoViewIfNeeded()
        let seen = false
        for (let n = 0; n < 60; n++) {
          const current = await read()
          if (current.delivery?.some(d => d.fragmentId === target && d.kind === 'shown'
              && d.from === from && d.to === to)) { seen = true; break }
          await page.waitForTimeout(1000)
        }
        assert(seen, 'Нет квитанции показа фрагмента подсказки')
      }
      console.log('Показ подсказки подтверждён квитанциями.')
    } else if (stage === 'help') {
      assert(before.canAskHelp && process.env.LAB_TEXT, 'Помощь недоступна или нет текста')
      await page.getByText('Задать вопрос преподавателю', { exact: true }).click()
      await page.getByLabel('Ваш вопрос').fill(process.env.LAB_TEXT)
      fence(before.generation + '-' + before.version)
      await post(page.getByRole('button', { name: 'Спросить преподавателя' }), '/mastery/turn', 'help')
      console.log(JSON.stringify(summary(await waitTurn('help'))))
    } else if (stage === 'diagnostic' || stage === 'example') {
      assert(!before.questionId)
      let button
      if (stage === 'diagnostic') {
        assert(before.canStartDiagnostic)
        await page.getByLabel('Тема диагностики (необязательно)').fill(process.env.LAB_TEXT || '')
        button = page.getByRole('button', { name: 'Начать диагностику' })
      } else {
        const p = before.presentations?.find(p => p.id === process.env.LAB_PRESENTATION_ID)
        assert(p && String(p.revision) === process.env.LAB_PRESENTATION_REVISION && p.canRequestExampleTask)
        assert.equal(before.presentations.filter(p => p.canRequestExampleTask).length, 1,
          'Несколько примеров. Используйте интерфейс для явного выбора.')
        button = page.getByRole('button', { name: 'Задание по примеру с полем для ответа' })
      }
      fence(before.generation + '-' + before.version)
      await post(button, '/mastery/turn', stage === 'diagnostic' ? 'diagnostic' : 'example_task')
      console.log(JSON.stringify(summary(await waitTurn(stage === 'diagnostic' ? 'diagnostic' : 'example_task'))))
    } else if (stage === 'draft' || stage === 'submit') {
      assert(before.questionId && before.actionId && before.presentations?.every(p => p.status === 'shown'))
      assert.equal(before.questionId, process.env.LAB_QUESTION_ID)
      if (stage === 'draft') {
        const values = JSON.parse(process.env.LAB_ANSWERS || '{}')
        const criteria = before.assessmentCriteria || []
        if (criteria.length > 1) {
          const preserve = new Set((process.env.LAB_PRESERVE_CRITERIA || '').split(',').filter(Boolean))
          assert([...preserve].every(k => criteria.some(c => c.id === k) && before.draft?.origins?.['criterion:' + k]))
          assert(criteria.every(c => preserve.has(c.id) || typeof values[c.id] === 'string' && values[c.id].trim()))
          for (const c of criteria) if (!preserve.has(c.id))
            await page.getByRole('textbox', { name: c.title, exact: true }).fill(values[c.id])
        } else if (before.parts.length) {
          for (const p of before.parts) {
            const value = values[p.id]
            assert(typeof value === 'string' && value.trim())
            if (p.allowFreeText) await page.getByLabel(p.prompt, { exact: true }).fill(value)
            else await page.getByLabel(value, { exact: true }).check()
          }
        } else {
          assert(typeof values.answer === 'string' && values.answer.trim())
          await page.getByLabel('Ваш ответ').fill(values.answer)
        }
        fence(before.generation + '-' + before.questionId + '-' + (before.draft?.revision || 0))
        await post(page.getByRole('button', { name: 'Сохранить черновик' }), '/mastery/draft')
        await page.reload()
        const saved = await read()
        assert.equal(saved.questionId, before.questionId)
        assert(saved.draft?.revision > (before.draft?.revision || 0))
        for (const k of (process.env.LAB_PRESERVE_CRITERIA || '').split(',').filter(Boolean))
          assert.deepEqual(saved.draft.origins['criterion:' + k], before.draft.origins['criterion:' + k])
        console.log(JSON.stringify(summary(saved)))
      } else {
        assert.equal(String(before.draft?.revision), process.env.LAB_DRAFT_REVISION)
        assert(before.draft?.revision > 0)
        fence(before.generation + '-' + before.questionId)
        await post(page.getByRole('button', { name: 'Отправить', exact: true }), '/mastery/turn', 'answer')
        console.log(JSON.stringify(summary(await waitTurn('answer'))))
      }
    } else if (stage === 'reconcile') {
      assert.equal(before.status, 'requires_review')
      assert.equal(before.lastAction?.purpose, 'answer')
      assert.equal(before.lastAction?.status, 'review')
      assert.equal(process.env.LAB_RECONCILE_REVISION, 'native-transition-1')
      fence(before.generation + '-' + before.questionId + '-' + before.version + '-native-transition-1')
      await post(page.getByRole('button', { name: 'Сверить результат', exact: true }), '/mastery/recover')
      console.log('Сверка запрошена без повторной сдачи.')
    } else if (stage === 'practice' || stage === 'decline') {
      assert(before.trainingConsent && ['available', 'declined'].includes(before.trainingConsent.status))
      fence(before.generation + '-' + before.trainingConsent.actionId + '-' + stage)
      await post(page.getByRole('button', { name: stage === 'practice' ? 'Согласиться на практику' : 'Пока отказаться' }),
        '/mastery/training-consent')
      console.log(JSON.stringify(summary(await read())))
    } else if (stage === 'close' || stage === 'resume') {
      const meeting = await get(root + '/mastery/meeting')
      assert.equal(meeting.status, stage === 'close' ? 'open' : 'closed')
      fence(meeting.id + '-' + meeting.revision)
      await post(page.getByRole('button', { name: stage === 'close' ? 'Закрыть встречу' : 'Возобновить встречу' }),
        '/mastery/meeting/' + stage)
      console.log(JSON.stringify(await get(root + '/mastery/meeting')))
    } else if (stage === 'correction') {
      const reports = await get(root + '/explanation-reports')
      const report = reports.reports.find(r => r.id === process.env.LAB_REPORT_ID)
      assert(report && report.status === 'correct' && report.correction, 'Исправление ещё не подтверждено')
      await page.getByText('Сообщить об ошибке объяснения', { exact: true }).click()
      await page.getByText(/Исправление для вас/).waitFor()
      console.log(JSON.stringify({ reportId: report.id, status: report.status, revision: report.revision }))
    } else if (stage === 'report') {
      const target = process.env.LAB_MESSAGE_ID
      const category = process.env.LAB_CATEGORY || 'fact'
      assert(before.messages.some(m => m.id === target && m.role === 'teacher'))
      assert(['fact', 'delivery', 'recognition', 'insufficient', 'other'].includes(category))
      assert(process.env.LAB_REASON)
      const feedback = page.locator('details').filter({ has: page.getByText('Сообщить об ошибке объяснения', { exact: true }) })
      await feedback.getByText('Сообщить об ошибке объяснения', { exact: true }).click()
      await feedback.getByLabel('Объяснение', { exact: true }).selectOption(target)
      await feedback.locator('select').nth(1).selectOption(category)
      await feedback.locator('textarea').fill(process.env.LAB_REASON)
      fence(target)
      await post(page.getByRole('button', { name: 'Отправить жалобу' }), root + '/explanation-reports')
      console.log(JSON.stringify({ reports: (await get(root + '/explanation-reports')).reports
        .map(r => ({ id: r.id, status: r.status })) }))
    }
  }
  if (!['status', 'show', 'show-help', 'progress', 'plan', 'homework', 'repeat', 'records', 'review', 'correction'].includes(stage))
    assert.equal(writes.length, 1, 'Неожиданное число записей')
} finally { await browser.close() }
