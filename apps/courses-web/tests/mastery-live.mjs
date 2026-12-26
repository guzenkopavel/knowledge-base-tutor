// Real synthetic F6 acceptance. Run only in an agreed local-model window.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = 'http://127.0.0.1:19550'
const actor = process.env.LAB_QA_ACTOR || 'learner'
assert(['learner', 'qa-new', 'qa-motion', 'pilot-f6', 'pilot-f6-recheck', 'pilot-f9', 'pilot-appsec'].includes(actor))
const course = process.env.LAB_COURSE || 'f6'
const preview = process.env.LAB_PREVIEW
const previewOnly = process.env.LAB_PREVIEW_ONLY === '1'
const existingPreview = process.env.LAB_PREVIEW_ID
const cases = {
  f6: { title: '6-го класса', answer: 'На участке от 1 до 2 с координата не меняется. Полный путь равен 3 м.' },
  f9: { title: '9-го класса', answer: 'На горизонтальном участке координата постоянна. Путь складывается из длин всех участков.' },
  appsec: { title: 'Mobile AppSec', answer: 'Владелец после повторного входа открывает сохранённый документ. Другой сотрудник не видит его содержимое.' },
}
assert(course in cases)
assert(!preview || ['import', 'request'].includes(preview))
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
context.setDefaultTimeout(240000)
const page = await context.newPage()
const traffic = []
const errors = []
page.on('request', request => {
  assert.equal(new URL(request.url()).origin, origin)
})
page.on('response', response => {
  const path = new URL(response.url()).pathname
  if (path.startsWith('/v2/courses/')) {
    const operation = path.match(/\/(mastery(?:\/(?:turn|observe|draft))?|operations|catalog|capabilities)(?:\/[^/]+)?$/)?.[1]
    if (operation) traffic.push([response.request().method(), operation, response.status()])
  }
})
page.on('pageerror', error => errors.push(error.name))
const button = name => page.getByRole('button', { name, exact: true })
const catalog = async () => {
  const r = await context.request.get(origin + '/v2/courses/catalog')
  assert.equal(r.status(), 200)
  return r.json()
}
async function mastery(id) {
  const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
  assert.equal(r.status(), 200)
  return r.json()
}
async function ready(id) {
  for (let n = 0; n < 120; n++) {
    const state = await mastery(id)
    if (['ready', 'waiting_input'].includes(state.status) && state.actionId) return state
    assert(!['unknown', 'rejected', 'requires_review'].includes(state.status), 'Tutor needs review: ' + state.status)
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  throw Error('Tutor did not finish within the test window')
}
async function waitForPreview() {
  await page.waitForFunction(() => new URL(location.href).searchParams.has('preview'))
  const id = new URL(page.url()).searchParams.get('preview')
  console.log('Публичный ID предпросмотра', id)
  for (let n = 0; n < 120; n++) {
    const r = await context.request.get(origin + '/v2/courses/previews/' + id)
    assert.equal(r.status(), 200)
    const draft = await r.json()
    if (draft.publishable) return
    const blocks = draft.readiness?.blocks
    if (blocks && !blocks.some(b => b.status === 'pending')) {
      throw Error('Предпросмотр требует проверки: ' + JSON.stringify(
        blocks.filter(b => b.required && b.status !== 'ready').map(b => [b.id, b.status])))
    }
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  throw Error('Подготовка программы продолжается. Откройте предпросмотр по указанному ID.')
}
async function run() {
  const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  await page.goto(origin + '/?learning=1')
  await page.evaluate(who => sessionStorage.setItem('labWho', who), actor)
  await page.reload()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  let data = await catalog()
  let enrollment = data.enrollments.find(e => e.title.includes(cases[course].title) && e.requiredCapabilities.includes('mastery.v1'))
  if (previewOnly) assert(preview && !enrollment, 'Preview-only needs a profile without this enrollment')
  if (existingPreview) assert(!enrollment, 'The profile already has this course. Open its enrollment instead.')
  if (enrollment) {
    await page.goto(origin + '/?learning=1&enrollment=' + enrollment.id)
  } else {
    const card = page.locator('.lc-grid article').filter({ hasText: cases[course].title })
    if (existingPreview) {
      const courseId = { f6: 'physics-intro', f9: 'physics-9', appsec: 'mobile-appsec' }[course]
      await page.goto(origin + '/?learning=1&course=' + courseId + '&preview=' + encodeURIComponent(existingPreview))
      await page.getByRole('dialog').waitFor()
      const before = await context.request.get(origin + '/v2/courses/previews/' + existingPreview)
      assert.equal(before.status(), 200)
      const report = await before.json()
      assert(report.publishable, 'The existing preview is not ready')
      await page.reload()
      await page.getByRole('dialog').waitFor()
      assert.equal(new URL(page.url()).searchParams.get('preview'), existingPreview)
      assert(await button('Начать обучение').isEnabled())
      await button('Начать обучение').click()
    } else if (preview) {
      await card.getByRole('button', { name: 'Подобрать программу' }).click()
      if (preview === 'import') {
        await page.getByLabel('Основа программы').selectOption('import')
        await page.getByLabel('Добавить разрешённую итоговую проверку').check()
      }
      await page.getByRole('button', { name: 'Показать программу' }).click()
      await waitForPreview()
      if (previewOnly) {
        await page.reload()
        await page.getByRole('dialog').waitFor()
        console.log('Предпросмотр готов и восстановлен. Зачисление не создано.')
        return
      }
      await page.getByRole('button', { name: 'Начать обучение' }).click()
    } else await card.getByRole('button', { name: 'Начать курс' }).click()
    await page.locator('.lc-mastery').waitFor()
    data = await catalog()
    enrollment = data.enrollments.find(e => e.title.includes(cases[course].title) && e.requiredCapabilities.includes('mastery.v1'))
  }
  assert(enrollment)
  await page.locator('.lc-mastery').waitFor()
  const id = enrollment.id
  console.log('Публичный ID зачисления', id)
  let state = await ready(id)
  const previousVersion = state.version
  const previousLearners = state.messages.filter(m => m.role === 'learner').length
  let draftChecked = false
  await page.waitForFunction(() => !!document.querySelector('.lc-mastery form'), undefined, { timeout: 240000 })
  const answer = cases[course].answer
  let typed = false
  if (state.parts.length) {
    const first = page.locator('.lc-mastery fieldset').first()
    const text = first.locator('textarea')
    if (await text.count()) { await text.fill(answer); typed = true }
    else await first.getByRole('radio').first().check().catch(() => first.getByRole('checkbox').first().check())
  } else { await page.getByLabel('Ваш ответ').fill(answer); typed = true }
  if (state.questionId) {
    await button('Сохранить черновик').click()
    await page.getByText('Черновик сохранён.').waitFor()
    await page.reload()
    await page.locator('.lc-mastery form').waitFor()
    const restored = await mastery(id)
    assert(restored.draft?.revision > 0)
    if (state.parts.length) {
      const part = state.parts[0]
      assert(restored.draft.answers[part.id])
      const field = page.locator('.lc-mastery fieldset').first().locator('textarea')
      if (await field.count()) assert.equal(await field.inputValue(), restored.draft.answers[part.id])
    } else {
      assert.equal(restored.draft.text, answer)
      assert.equal(await page.getByLabel('Ваш ответ').inputValue(), answer)
    }
    draftChecked = true
  }
  const [sent] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith('/mastery/turn') && r.request().method() === 'POST'),
    button('Отправить').click(),
  ])
  assert.equal(sent.status(), 200)
  const after = await ready(id)
  assert(after.version > previousVersion, 'Action version must advance after the response')
  assert.equal(after.messages.filter(m => m.role === 'learner').length, previousLearners + 1)
  await page.reload()
  await page.locator('.lc-mastery').waitFor()
  assert.equal(new URL(page.url()).searchParams.get('enrollment'), id)
  data = await catalog()
  assert.equal(data.enrollments.filter(e => e.title.includes(cases[course].title) &&
    e.requiredCapabilities.includes('mastery.v1')).length, 1, 'No duplicate enrollment')
  const restored = await mastery(id)
  assert.equal(restored.generation, after.generation)
  assert.equal(restored.version, after.version)
  if (typed) assert(after.messages.some(m => m.role === 'learner' && m.text.includes(answer)), 'Learner text must remain visible')
  assert.deepEqual(errors, [])
  assert(traffic.some(([method, op, status]) => method === 'POST' && op === 'mastery/turn' && status === 200))
  console.log(course + ' Web: ответ принят, версия обновлена. Черновик:', draftChecked ? 'восстановлен' : 'не применим к реплике', 'Сеть без содержимого запросов', traffic)
}
try {
  await run()
} finally {
  await context.close()
  await browser.close()
}
