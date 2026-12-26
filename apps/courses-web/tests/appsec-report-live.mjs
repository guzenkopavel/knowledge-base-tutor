// Explicitly scoped AppSec report observation, draft and one-shot submission.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_APPSEC_REPORT_LIVE, '1')
const stage = process.env.LAB_REPORT_STAGE
assert(['show', 'draft', 'submit', 'status'].includes(stage))
const id = '26211ca2-02f5-4a07-903a-d2e2c767bba1'
const presentation = 'e86a879f'
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext({ viewport: { width: 1400, height: 1000 } })
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    assert.equal(new URL(r.url()).origin, origin)
    if (r.method() === 'POST' && new URL(r.url()).pathname.includes('/mastery/'))
      writes.push(new URL(r.url()).pathname.split('/').at(-1))
  })
  async function state() {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: 'Проверка голосового маршрута А-17', exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const initial = await state()
  if (stage === 'status') {
    let current = initial
    for (let n = 0; n < 120; n++) {
      if (current.lastAction?.purpose === 'answer' && ['confirmed', 'rejected', 'review'].includes(current.lastAction.status)) break
      await page.waitForTimeout(3000)
      current = await state()
    }
    console.log('Статус', { version: current.version, status: current.status, lastAction: current.lastAction,
      questionId: current.questionId, criteria: current.assessmentCriteria?.map(c => c.id) })
    assert(current.lastAction?.purpose === 'answer' && ['confirmed', 'rejected', 'review'].includes(current.lastAction.status),
      'Исход пока неизвестен. Повторная сдача запрещена.')
  } else {
  console.log('Метаданные', { version: initial.version, status: initial.status, questionId: initial.questionId,
    presentations: initial.presentations?.map(x => ({ id: x.id, source: x.public.source.id, mode: x.public.mode, status: x.status })) })
  const p = initial.presentations?.find(x => x.id.startsWith(presentation))
  assert(p && p.public.mode === 'assessment' && p.public.source.id === 'learning-demo:report')
  assert(initial.status === 'ready' || initial.status === 'waiting_input')
  if (stage === 'show') {
    for (const part of p.requiredParts) {
      await page.locator('[data-visible-part="' + part + '"]').first().scrollIntoViewIfNeeded()
      let seen = false
      for (let n = 0; n < 60; n++) {
        const current = (await state()).presentations.find(x => x.id === p.id)
        if (current?.shownParts.includes(part)) { seen = true; break }
        await page.waitForTimeout(1000)
      }
      assert(seen, 'Нет квитанции части ' + part)
    }
    const final = await state()
    console.log('Показ отчёта', { presentationId: p.id, questionId: final.questionId,
      status: final.presentations.find(x => x.id === p.id)?.status,
      criteria: final.assessmentCriteria?.map(c => ({ id: c.id, title: c.title })), prompt: final.prompt })
    assert(writes.every(w => ['observe', 'presentation-observe'].includes(w)))
  } else {
    assert(p.status === 'shown' && initial.questionId && initial.assessmentCriteria?.length)
    if (stage === 'draft') {
      assert(!initial.draft?.revision)
      const answers = JSON.parse(process.env.LAB_CRITERION_ANSWERS || '{}')
      assert(initial.assessmentCriteria.every(c => typeof answers[c.id] === 'string' && answers[c.id].trim()))
      for (const c of initial.assessmentCriteria)
        await page.getByRole('textbox', { name: c.title }).last().fill(answers[c.id])
      const response = page.waitForResponse(r => r.request().method() === 'POST' &&
        new URL(r.url()).pathname.endsWith('/mastery/draft'))
      await page.getByRole('button', { name: 'Сохранить черновик' }).click()
      assert.equal((await response).status(), 200)
      await page.getByText('Черновик сохранён.').waitFor()
      await page.reload()
      const saved = await state()
      assert.equal(saved.questionId, initial.questionId)
      assert(saved.draft?.revision > 0)
      assert.deepEqual(writes, ['draft'])
      console.log('Черновик восстановлен', { questionId: saved.questionId, revision: saved.draft.revision })
    } else {
      assert.equal(String(initial.draft?.revision), process.env.LAB_DRAFT_REVISION)
      const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-report-submission.json')
      assert(!existsSync(marker), 'Сдача уже запрошена')
      writeFileSync(marker, JSON.stringify({ questionId: initial.questionId, presentationId: p.id,
        generation: initial.generation, draftRevision: initial.draft.revision }), { mode: 0o600, flag: 'wx' })
      const response = page.waitForResponse(r => r.request().method() === 'POST' &&
        new URL(r.url()).pathname.endsWith('/mastery/turn'))
      await page.getByRole('button', { name: 'Отправить', exact: true }).click()
      const r = await response
      assert.equal(r.status(), 200)
      assert.equal(r.request().postDataJSON().purpose, 'answer')
      assert.deepEqual(writes, ['turn'])
      console.log('Одна сдача принята', (await r.json()).state)
    }
  }
  }
} finally { await browser.close() }
