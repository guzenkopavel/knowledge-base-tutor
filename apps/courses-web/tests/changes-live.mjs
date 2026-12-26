// Real HTTP comparison and stale-tab test. Requires a selected flexible course.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const appsec = process.env.LAB_CHANGE_COURSE === 'appsec'
const profile = appsec ? 'Проверка гибкого AppSec' : 'Проверка гибкой физики'
const courseTitle = appsec ? 'Mobile AppSec · гибкий маршрут' : 'Физика · гибкий маршрут'
const candidateTitle = appsec ? 'Mobile AppSec · гибкий маршрут · уведомления' : 'Физика · гибкий маршрут · чтение графика'
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
context.setDefaultTimeout(180000)
async function login(page) {
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
}
async function get(path) {
  const r = await context.request.get(origin + '/v2/courses' + path)
  assert.equal(r.status(), 200, path)
  return r.json()
}
try {
  const first = await context.newPage()
  await login(first)
  const catalog = await get('/catalog')
  const enrollment = catalog.enrollments.find(e => e.title === courseTitle)
  assert(enrollment, 'First select the flexible programme through intent-live')
  const id = enrollment.id
  const url = origin + '/?learning=1&enrollment=' + encodeURIComponent(id)
  await first.goto(url)
  await first.getByText('Изменить личную программу').click()
  await first.getByLabel('Редакция программы').selectOption({ label: candidateTitle })
  const candidate = (await get('/enrollments/' + id + '/changes')).candidates.find(c => c.title === candidateTitle)
  assert(candidate)
  for (const goal of candidate.removedGoals || [])
    await first.getByLabel('Замена цели «' + goal.title + '»').selectOption(
      candidate.addedGoals?.length === 1 ? candidate.addedGoals[0].id : 'none')
  await first.getByLabel('Причина').fill('Проверка согласия на изменение учебной цели')
  const [proposed] = await Promise.all([
    first.waitForResponse(r => r.url().endsWith('/changes') && r.request().method() === 'POST'),
    first.getByRole('button', { name: 'Подготовить сравнение' }).click(),
  ])
  assert.equal(proposed.status(), 200)
  const list = await get('/enrollments/' + id + '/changes')
  const change = list.changes.at(-1)
  assert.equal(change.status, 'proposed')
  // A new tab opened by the first tab inherits its session storage and uses
  // the same session cookie. A second login would invalidate its CSRF token.
  const [second] = await Promise.all([
    context.waitForEvent('page'),
    first.evaluate(address => { window.open(address, '_blank') }, url),
  ])
  await second.getByText('Изменить личную программу').click()
  await second.getByRole('button', { name: 'Согласиться с изменением' }).last().waitFor()
  const [kept] = await Promise.all([
    first.waitForResponse(r => r.url().endsWith('/decision') && r.request().method() === 'POST'),
    first.getByRole('button', { name: 'Оставить текущую программу' }).last().click(),
  ])
  assert.equal(kept.status(), 200)
  const [stale] = await Promise.all([
    second.waitForResponse(r => r.url().endsWith('/decision') && r.request().method() === 'POST'),
    second.getByRole('button', { name: 'Согласиться с изменением' }).last().click(),
  ])
  assert.equal(stale.status(), 409)
  assert.equal((await get('/enrollments/' + id + '/changes')).changes.find(c => c.id === change.id).status, 'kept')
  assert.equal((await get('/catalog')).enrollments.length, catalog.enrollments.length)
  console.log('Предложение сохранено, отказ подтверждён, устаревшая вкладка получила 409.', id)
  if (process.env.LAB_ACCEPT === '1') {
    await first.getByRole('button', { name: 'Подготовить сравнение' }).click()
    await first.getByRole('button', { name: 'Согласиться с изменением' }).last().waitFor()
    const [accepted] = await Promise.all([
      first.waitForResponse(r => r.url().endsWith('/decision') && r.request().method() === 'POST'),
      first.getByRole('button', { name: 'Согласиться с изменением' }).last().click(),
    ])
    assert.equal(accepted.status(), 200)
    console.log('Согласие принято. Применение проверяется отдельно после завершения открытого занятия.')
  }
} finally {
  await context.close()
  await browser.close()
}
