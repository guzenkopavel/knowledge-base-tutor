// Staged real Chrome check. No automatic retry of a model call or selection.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_F9_LIVE, '1', 'Explicit live permission required')
const stage = process.env.LAB_F9_STAGE
assert(['create', 'preview', 'retry', 'select', 'verify', 'transfer'].includes(stage))
const actor = process.env.LAB_F9_ACTOR || 'pilot-f9-import-check'
const names = {
  'pilot-f9-import-check': 'Проверка импорта Ф9',
  'pilot-f9-ac03': 'Проверка самостоятельной работы Ф9',
  'pilot-f9-ac03-recheck': 'Проверка средней скорости Ф9',
  'pilot-f6-f1': 'Проверка самостоятельной F1',
  'pilot-f6-f1-recheck': 'Повторная проверка самостоятельной F1',
  'pilot-transfer-f6': 'Проверка переноса Ф6',
}
assert(names[actor], 'Use only an explicitly authorized pilot profile')
const returning = !['pilot-f9-import-check', 'pilot-f9-ac03', 'pilot-f9-ac03-recheck'].includes(actor)
const origin = 'http://127.0.0.1:19550'
const intent = process.env.LAB_F9_INTENT
const preview = process.env.LAB_F9_PREVIEW
const enrollment = process.env.LAB_F9_ENROLLMENT
const uuid = v => typeof v === 'string' && /^[a-f0-9-]{36}$/.test(v)
const returnVerify = stage === 'verify' && process.env.LAB_F9_RETURN_VERIFY === '1'
if (!['create', 'transfer'].includes(stage) && !returnVerify) assert(uuid(intent), 'Set the original intent ID')
if (['create', 'preview', 'retry', 'select', 'transfer'].includes(stage))
  assert.equal(process.env.LAB_F9_SELECT, '1', 'Explicit permission for this write is required')
if (['retry', 'select', 'verify'].includes(stage) && !returnVerify) assert(preview, 'Set the original preview ID')
if (stage === 'verify') {
  assert(uuid(enrollment), 'Set the enrollment ID')
  assert(['F1', 'F2', 'F3', 'F4', 'F5'].includes(process.env.LAB_F9_FAMILY), 'Set expected shown family')
  if (returnVerify) {
    assert(returning && uuid(process.env.LAB_F9_PREVIOUS))
    assert(/^[a-f0-9]{64}$/.test(process.env.LAB_F9_TARGET_EDITION || ''))
  }
}
if (stage === 'select') assert.equal(process.env.LAB_F9_SELECT, '1')
if (stage === 'transfer') {
  assert(returning && uuid(process.env.LAB_F9_PREVIOUS))
  assert(/^[a-f0-9]{64}$/.test(process.env.LAB_F9_TARGET_EDITION || ''))
  assert(['F2', 'F4'].includes(process.env.LAB_F9_TARGET_FAMILY), 'Select a reviewed F9 branch')
  assert.equal(process.env.LAB_F9_SELECT, '1')
}
function claim(operation) {
  const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
  mkdirSync(dir, { recursive: true, mode: 0o700 })
  const file = join(dir, ['f9-import', actor, operation, intent || process.env.LAB_F9_PREVIOUS || 'new'].join('-') + '.json')
  assert(!existsSync(file), 'Operation already attempted. Recover the original result without resubmission.')
  writeFileSync(file, JSON.stringify({ actor, operation, intent, preview,
    target: process.env.LAB_F9_TARGET_EDITION }), { mode: 0o600, flag: 'wx' })
}
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
context.setDefaultTimeout(240000)
const page = await context.newPage()
const writes = []
const errors = []
page.on('pageerror', e => errors.push(e.message))
page.on('request', r => assert.equal(new URL(r.url()).origin, origin))
page.on('response', r => {
  const path = new URL(r.url()).pathname
  if (path.startsWith('/v2/courses/') && r.request().method() === 'POST')
    writes.push([path.replace(/[a-f0-9-]{36}/g, ':id'), r.status()])
})
async function get(path) {
  for (let n = 0; n < 120; n++) {
    const r = await context.request.get(origin + '/v2/courses' + path)
    if (r.status() === 200) return r.json()
    assert([409, 503].includes(r.status()), path + ' returned ' + r.status())
    await new Promise(resolve => setTimeout(resolve, 3000))
  }
  throw Error(path + ' remains unavailable; reconcile the original operation without resubmitting')
}
async function wait(fn, label) {
  for (let i = 0; i < 450; i++) {
    const result = await fn()
    if (result) return result
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  throw Error(label + ' still pending; recover by ID, do not repeat')
}
const link = (id, p) => origin + '/?learning=1&course=physics-9&intent=' +
  encodeURIComponent(id) + (p ? '&intentPreview=' + encodeURIComponent(p) : '')
function checkPreview(p) {
  assert.equal(p.id, preview || p.id)
  const goals = new Map(p.goals.map(g => [g.id, g]))
  for (const id of ['read', 'measure', 'vector', 'average']) assert(goals.has(id), id)
  assert(goals.get('vector').prerequisites.includes('read'), 'Graph reading precedes vector work')
  assert(goals.get('measure').criteria.includes('distance'))
  assert(goals.get('average').criteria.includes('mean-speed'))
  assert(p.reading.includes('ru'))
  return goals
}
try {
  const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  await page.goto(origin + '/?learning=1')
  await page.evaluate(a => sessionStorage.setItem('labWho', a), actor)
  await page.reload()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  const before = await get('/catalog')
  const progress = await get('/progress')
  const f1 = progress.courses.filter(c => c.goals.some(g => g.criteria.some(s =>
    s.history.some(h => h.family === 'F1' && h.accepted && h.status === 'current'))))
  if (returning) {
    if (actor !== 'pilot-transfer-f6') assert(f1.length, 'Returning profile must have verified F1 evidence')
  } else if (stage !== 'verify')
    assert(!progress.courses.length && !before.enrollments.length, 'Clean profile required before selection')
  if (stage === 'create') {
    assert(!before.enrollments.some(e => e.title.includes('Физика для 9-го класса')))
    const card = page.locator('.lc-grid article').filter({ hasText: 'Физика для 9-го класса. Демонстрационный модуль' })
    await card.getByRole('button', { name: 'Подобрать программу' }).click()
    await page.getByLabel('Основа программы').selectOption('import')
    await page.getByLabel('Добавить разрешённую итоговую проверку').check()
    await page.getByLabel('Территория').fill('RU')
    await page.getByLabel('Год обучения').fill('9')
    await page.getByLabel('Предмет', { exact: true }).fill('Физика')
    await page.getByRole('button', { name: 'Найти варианты' }).click()
    await page.getByLabel('Выберите программу').selectOption('ru-basic')
    if (process.env.LAB_F9_CREATE_SCOPE_FIXED === '1') {
      assert.equal(actor, 'pilot-f9-ac03')
      const previous = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
        ['f9-import', actor, 'create-after-reconciliation', 'new.json'].join('-'))
      assert(existsSync(previous), 'Previous attempt must be retained for reconciliation')
      claim('create-after-scope-fix')
    } else if (process.env.LAB_F9_CREATE_RECONCILED === '1') {
      assert.equal(actor, 'pilot-f9-ac03')
      const original = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
        ['f9-import', actor, 'create', 'new.json'].join('-'))
      assert(existsSync(original), 'Original marker must be retained for reconciliation')
      claim('create-after-reconciliation')
    } else claim('create')
    const created = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname === '/v2/courses/intents')
    await page.getByRole('button', { name: 'Начать обсуждение' }).click()
    assert.equal((await created).status(), 200, 'Creation was not confirmed; reconcile before any further attempt')
    await page.waitForFunction(() => new URL(location.href).searchParams.has('intent'))
    console.log('Замысел', new URL(page.url()).searchParams.get('intent'))
  } else if (stage === 'transfer') {
    const previous = process.env.LAB_F9_PREVIOUS
    const target = process.env.LAB_F9_TARGET_EDITION
    const source = progress.courses.find(c => c.enrollmentId === previous)
    assert(source, 'Original enrollment not found')
    const requiredFamily = actor === 'pilot-transfer-f6' && process.env.LAB_F9_TARGET_FAMILY === 'F4' ? 'F2' : 'F1'
    assert(source.goals.some(g => g.criteria.some(s => s.history.some(h =>
      h.family === requiredFamily && h.accepted && h.status === 'current' && h.enrollmentId === previous))),
    'Original ' + requiredFamily + ' proof is required')
    const choice = source.comparisons.find(c => c.editionId === target)
    assert(choice?.available, 'The requested edition is not an available comparison')
    assert.equal(choice.title, 'Физика для 9-го класса · продолжение ' + process.env.LAB_F9_TARGET_FAMILY)
    assert(choice.goals.some(g => g.criteria.some(s => s.criterionId === 'distance' && s.confirmed)),
      'Expected mapped distance evidence')
    assert(!choice.goals.some(g => g.criteria.some(s => s.criterionId === 'velocity' && s.confirmed)),
      'A graph slope must not be credited from F1')
    await page.getByRole('button', { name: 'Прогресс' }).click()
    const section = page.getByRole('region', { name: 'Прогресс обучения' })
    const article = section.locator('article').filter({ has: page.getByRole('heading', { name: source.title, exact: true }) })
    const summary = article.getByText('Сравнить с программой «' + choice.title + '»', { exact: true })
    await summary.click()
    const detail = article.locator('details').filter({
      has: page.getByText('Сравнить с программой «' + choice.title + '»', { exact: true }),
    })
    const confirm = detail.getByRole('button', { name: 'Подтвердить переход' })
    assert.equal(await confirm.count(), 1, 'The transition button must resolve before claiming')
    assert(await confirm.isVisible() && await confirm.isEnabled())
    const oldMarker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
      ['f9-import', actor, 'transfer', previous].join('-') + '.json')
    assert(!existsSync(oldMarker), 'Earlier transfer requires read-only reconciliation')
    claim('transfer-' + target)
    const [receipt] = await Promise.all([
      page.waitForResponse(r => r.request().method() === 'POST' &&
        new URL(r.url()).pathname === '/v2/courses/enrollments'),
      confirm.click(),
    ])
    assert.equal(receipt.status(), 200)
    const sent = receipt.request().postDataJSON()
    assert.equal(sent.previousEnrollmentId, previous)
    assert.equal(sent.editionId, target)
    const updated = await wait(async () => {
      const v = await get('/progress')
      assert.equal(v.independentWorks, progress.independentWorks, 'Transition cannot create a second credit')
      return v.courses.find(c => c.editionId === target && c.enrollmentId !== previous)
    }, 'Переход')
    const proof = updated.goals.flatMap(g => g.criteria).find(s => s.criterionId === 'distance')
    assert(proof?.history.some(h => h.accepted && h.enrollmentId === previous), 'Transferred proof missing')
    assert(!updated.goals.flatMap(g => g.criteria).some(s => s.criterionId === 'velocity' && s.confirmed))
    await page.reload()
    assert((await get('/progress')).courses.some(c => c.enrollmentId === updated.enrollmentId))
    console.log('Переход', previous, '→', updated.enrollmentId, 'Редакция', target)
  } else if (stage === 'verify') {
    if (returnVerify) {
      const course = progress.courses.find(c => c.enrollmentId === enrollment)
      assert.equal(course?.editionId, process.env.LAB_F9_TARGET_EDITION)
      const criteria = course.goals.flatMap(g => g.criteria)
      assert(criteria.some(s => s.criterionId === 'distance' && s.confirmed &&
        s.history.some(h => h.accepted && h.enrollmentId === process.env.LAB_F9_PREVIOUS)))
      const distance = criteria.find(s => s.criterionId === 'distance')
      const source = progress.courses.find(c => c.enrollmentId === process.env.LAB_F9_PREVIOUS)
      const original = new Set(source.goals.flatMap(g => g.criteria)
        .filter(s => s.criterionId === 'distance').flatMap(s => s.history)
        .filter(h => h.accepted).map(h => h.submissionId))
      assert.deepEqual(new Set(distance.history.filter(h => h.accepted).map(h => h.submissionId)),
        original, 'Transition must preserve existing work without adding a credit')
      assert(!criteria.some(s => s.criterionId === 'velocity' && s.confirmed))
    }
    await page.goto(origin + '/?learning=1&enrollment=' + enrollment)
    await page.locator('article.lc-mastery').waitFor()
    let m = await wait(async () => {
      const state = await get('/enrollments/' + enrollment + '/mastery')
      return state.presentations?.some(p => p.public.source.id.endsWith(
        ':' + process.env.LAB_F9_FAMILY + '-graph')) ? state : null
    }, 'Выдача отдельного графика')
    for (const p of m.presentations.filter(p => p.public.source.id.endsWith(
      ':' + process.env.LAB_F9_FAMILY + '-graph'))) {
      for (const part of p.requiredParts) {
        const panel = page.locator('[data-visible-part="' + part + '"]')
        await panel.waitFor()
        await panel.scrollIntoViewIfNeeded()
        await wait(async () => {
          const state = await get('/enrollments/' + enrollment + '/mastery')
          return state.presentations.find(x => x.id === p.id)?.shownParts.includes(part)
        }, 'Квитанция видимого графика')
      }
    }
    await page.reload()
    await page.locator('article.lc-mastery').waitFor()
    m = await get('/enrollments/' + enrollment + '/mastery')
    const shown = (m.presentations || []).filter(p => p.status === 'shown')
    assert(shown.length, 'No confirmed presentation. Graph verification is incomplete.')
    let checked = 0
    for (const p of shown) {
      const d = p.public.data
      assert.equal(d.kind, 'motion.linear')
      assert.deepEqual(d.units, ['s', 'm'])
      const family = p.public.source.id.split(':').at(-1)
      const known = {
        'F1-graph': [[0, 2, 4, 6], [0, 6, 6, 2]],
        'F2-graph': [[0, 1, 3, 5], [5, 2, 2, 6]],
        'F3-graph': [[0, 1, 3, 5], [1, 4, 4, 1]],
        'F4-graph': [[0, 2, 3, 5], [6, 2, 2, 9]],
        'F5-graph': [[0, 1, 4, 6], [2, 7, 7, 3]],
      }[family]
      if (known) {
        assert.equal(p.public.source.revision, 1)
        assert.deepEqual([d.t, d.x], known, family)
        if (family === process.env.LAB_F9_FAMILY + '-graph') checked++
      }
    }
    assert(checked, 'The requested family has no confirmed graph. Unknown sources do not count.')
    console.log('Зачисление', enrollment, 'Подтверждённых показов', shown.length,
      'Проверка формы графика требует показанной квитанции.')
  } else {
    await page.goto(link(intent, preview))
    await page.getByRole('heading', { name: 'Замысел обучения' }).waitFor()
    const view = await wait(async () => {
      const v = await get('/intents/' + intent)
      assert(!['unknown', 'rejected'].includes(v.status), v.status)
      return ['ready', 'waiting_input'].includes(v.status) ? v : null
    }, 'Обсуждение')
    if (stage === 'preview') {
      assert(!view.previews?.length, 'Recover the original preview instead of preparing another')
      if (view.status === 'waiting_input') {
        claim('confirm-intent')
        await page.getByRole('button', { name: 'Подтвердить без изменений' }).click()
        await wait(async () => {
          const v = await get('/intents/' + intent)
          return v.version > view.version && v.status === 'ready'
        }, 'Подтверждение')
      }
      await page.getByRole('button', { name: 'Подтвердить параметры' }).click()
      await page.getByRole('button', { name: 'Параметры подтверждены' }).waitFor()
      if (process.env.LAB_F9_PREVIEW_RECONCILED === '1') {
        assert.equal(actor, 'pilot-f9-ac03-recheck')
        const original = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
          ['f9-import', actor, 'preview', intent].join('-') + '.json')
        assert(existsSync(original), 'Retain the original attempt marker')
        claim('preview-after-reconciliation')
      } else claim('preview')
      const response = page.waitForResponse(r => r.request().method() === 'POST' &&
        new URL(r.url()).pathname === '/v2/courses/intents/' + intent + '/previews')
      await page.getByRole('button', { name: 'Подготовить предпросмотр' }).click()
      assert.equal((await response).status(), 200, 'Preview was not confirmed. Reconcile before any retry.')
      await page.waitForFunction(() => new URL(location.href).searchParams.has('intentPreview'))
      console.log('Предпросмотр', new URL(page.url()).searchParams.get('intentPreview'))
    } else {
      const p = await get('/intents/' + intent + '/previews/' + preview)
      checkPreview(p)
      if (stage === 'retry') {
        const block = process.env.LAB_F9_BLOCK
        assert(block && p.readiness?.blocks.some(b => b.id === block && b.retryable))
        const row = page.locator('li').filter({ hasText: p.readiness.blocks.find(b => b.id === block).title })
        claim('retry-' + block)
        await row.getByRole('button', { name: 'Повторить этот блок' }).click()
        await wait(async () => {
          const next = await get('/intents/' + intent + '/previews/' + preview)
          return next.readiness?.blocks.find(b => b.id === block)?.status === 'ready'
        }, 'Повтор блока')
        await page.reload()
      } else {
        assert.equal(p.status, 'ready')
        assert(!p.readiness?.blocks.some(b => b.required && b.status !== 'ready'))
        const report = await get('/previews/' + preview)
        assert(report.summary.some(s => s.includes('field-science') && s.includes('редакция 1')))
        assert(report.summary.some(s => s.includes('Наблюдение') && s.includes('разрешённая копия')))
        assert(report.summary.some(s => s.includes('График') && s.includes('совпадение')))
        assert(report.summary.some(s => s.includes('Проверка') && s.includes('замена')))
        await page.getByRole('button', { name: 'Подтвердить параметры' }).click()
        claim('select')
        await page.getByRole('button', { name: 'Согласиться и начать эту программу' }).click()
        const selection = await wait(async () => {
          const s = await get('/intents/' + intent + '/selection')
          assert.notEqual(s.status, 'rejected')
          return s.status === 'active' ? s : null
        }, 'Зачисление')
        await page.getByRole('button', { name: 'Открыть занятие' }).click()
        await page.locator('article.lc-mastery').waitFor()
        console.log('Зачисление', selection.enrollmentId)
      }
    }
  }
  const after = await get('/catalog')
  assert.equal(after.enrollments.length, before.enrollments.length + (['select', 'transfer'].includes(stage) ? 1 : 0))
  assert.deepEqual(errors, [])
  assert(writes.every(([, status]) => status === 200), JSON.stringify(writes))
  console.log('Этап', stage, 'Запросы', JSON.stringify(writes))
} finally {
  await context.close()
  await browser.close()
}
