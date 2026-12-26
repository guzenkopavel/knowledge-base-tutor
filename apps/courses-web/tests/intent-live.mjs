// Real HTTP and browser check. Run one mode at a time in an agreed model window.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const mode = process.env.LAB_INTENT_MODE || 'request'
assert(['request', 'template', 'import', 'school', 'flex-request', 'flex-template'].includes(mode))
const actor = 'pilot-intent-' + ({ school: 'change', request: 'request', template: 'template', import: 'import',
  'flex-request': 'flex-request', 'flex-template': 'flex-template' })[mode]
const name = ({ school: 'Проверка школьной программы', request: 'Проверка цели', template: 'Проверка программы',
  import: 'Проверка источника', 'flex-request': 'Проверка гибкой физики', 'flex-template': 'Проверка гибкого AppSec' })[mode]
const course = ({ request: 'mobile-appsec', template: 'physics-intro', import: 'physics-9', school: 'science-ks3',
  'flex-request': 'physics-9-flex', 'flex-template': 'mobile-appsec-flex' })[mode]
const title = ({ request: 'Mobile AppSec. Общий планшет', template: 'Вводная физика для 6-го класса',
  import: 'Физика для 9-го класса. Демонстрационный модуль', school: 'Science · KS3 · Motion',
  'flex-request': 'Физика · гибкий маршрут', 'flex-template': 'Mobile AppSec · гибкий маршрут' })[mode]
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
    writes.push([path.replace(/[0-9a-f-]{36}/g, ':id'), r.status()])
})
async function get(path) {
  const response = await context.request.get(origin + '/v2/courses' + path)
  assert.equal(response.status(), 200, path)
  return response.json()
}
async function wait(fn, description) {
  for (let n = 0; n < 450; n++) {
    const value = await fn()
    if (value) return value
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  throw Error(description + ' still pending')
}
try {
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  const before = await get('/catalog')
  const existing = process.env.LAB_INTENT_ID
  if (existing) {
    const savedPreview = process.env.LAB_INTENT_PREVIEW_ID
    await page.goto(origin + '/?learning=1&course=' + course + '&intent=' + encodeURIComponent(existing) +
      (savedPreview ? '&intentPreview=' + encodeURIComponent(savedPreview) : ''))
  } else {
    assert(!before.enrollments.some(e => e.title.includes(title)), 'Use a fresh profile or LAB_INTENT_ID')
    const card = page.locator('.lc-grid article').filter({ hasText: title })
    await card.getByRole('button', { name: 'Подобрать программу' }).click()
    if (['template', 'flex-template'].includes(mode))
      await page.getByLabel('Основа программы').selectOption('template')
    if (mode === 'import') await page.getByLabel('Основа программы').selectOption('import')
    if (mode === 'import') await page.getByLabel('Добавить разрешённую итоговую проверку').check()
    if (mode === 'school' || mode === 'import') {
      await page.getByLabel('Территория').fill(mode === 'school' ? 'England' : 'RU')
      await page.getByLabel('Год обучения').fill(mode === 'school' ? 'Year 9' : '9')
      await page.getByLabel('Предмет', { exact: true }).fill(mode === 'school' ? 'Science' : 'Физика')
      await page.getByRole('button', { name: 'Найти варианты' }).click()
      await page.getByLabel('Выберите программу').selectOption(process.env.LAB_CURRICULUM || (mode === 'school' ? 'eng-school' : 'ru-basic'))
    }
    await page.getByRole('button', { name: 'Начать обсуждение' }).click()
    await page.waitForFunction(() => new URL(location.href).searchParams.has('intent'))
  }
  const id = new URL(page.url()).searchParams.get('intent')
  assert(id)
  console.log('Публичный ID замысла', id)
  if (process.env.LAB_CREATE_ONLY === '1') {
    assert.equal((await get('/catalog')).enrollments.length, before.enrollments.length)
    assert.deepEqual(errors, [])
    console.log('Замысел отправлен, зачисление не создано.', JSON.stringify(writes))
    process.exitCode = 0
  } else {
  let view = await wait(async () => {
    const v = await get('/intents/' + id)
    assert(!['unknown', 'rejected'].includes(v.status), v.status)
    return ['ready', 'waiting_input'].includes(v.status) ? v : null
  }, 'Обсуждение')
  await page.reload()
  await page.getByRole('heading', { name: 'Замысел обучения' }).waitFor()
  if (view.status === 'waiting_input') {
    await page.getByRole('button', { name: 'Подтвердить без изменений' }).click()
    view = await wait(async () => {
      const v = await get('/intents/' + id)
      return v.version > view.version && v.status === 'ready' ? v : null
    }, 'Подтверждение')
  }
  await page.getByRole('button', { name: 'Подтвердить параметры' }).click()
  if (!process.env.LAB_INTENT_PREVIEW_ID)
    await page.getByRole('button', { name: 'Подготовить предпросмотр' }).click()
  await page.waitForFunction(() => new URL(location.href).searchParams.has('intentPreview'))
  const preview = new URL(page.url()).searchParams.get('intentPreview')
  console.log('Публичный ID предпросмотра', preview)
  if (process.env.LAB_PREVIEW_CREATE_ONLY === '1') {
    assert.equal((await get('/catalog')).enrollments.length, before.enrollments.length)
    console.log('Предпросмотр поставлен в очередь, зачисление не создано.')
  } else {
  await wait(async () => {
    const p = await get('/intents/' + id + '/previews/' + preview)
    if (p.status === 'incomplete') throw Error('Предпросмотр требует проверки')
    return p.status === 'ready' ? p : null
  }, 'Предпросмотр')
  await page.reload()
  await page.getByRole('heading', { name: 'Замысел обучения' }).waitFor()
  await page.getByRole('button', { name: 'Подтвердить параметры' }).click()
  const afterPreview = await get('/catalog')
  assert.equal(afterPreview.enrollments.length, before.enrollments.length, 'Preview must not enroll')
  if (process.env.LAB_SELECT === '1') {
    const resume = process.env.LAB_RESUME_SELECTION === '1'
    if (!resume) await page.getByRole('button', { name: 'Согласиться и начать эту программу' }).click()
    const selection = await wait(async () => {
      const s = await get('/intents/' + id + '/selection')
      assert.notEqual(s.status, 'rejected')
      return s.status === 'active' ? s : null
    }, 'Зачисление')
    await page.getByRole('button', { name: 'Открыть занятие' }).click()
    await page.locator('article.lc-mastery').waitFor()
    await page.reload()
    await page.locator('article.lc-mastery').waitFor()
    const final = await get('/catalog')
    assert.equal(final.enrollments.length, before.enrollments.length + (resume ? 0 : 1))
    assert(final.enrollments.some(e => e.id === selection.enrollmentId))
    console.log('Единственное зачисление', selection.enrollmentId)
  }
  assert.deepEqual(errors, [])
  assert(writes.every(([, status]) => status === 200), JSON.stringify(writes))
  console.log('Проверено', mode, 'Запросы', JSON.stringify(writes))
  }
  }
} finally {
  await context.close()
  await browser.close()
}
