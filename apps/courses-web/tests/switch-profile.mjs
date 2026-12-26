// Switch profiles on the managed stand without starting a lesson or sending an answer.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext()
const page = await context.newPage()
const failures = []
page.on('response', r => {
  const path = new URL(r.url()).pathname
  // The anonymous capability probe deliberately expects 401 on each page load.
  if (path.startsWith('/v2/courses/') && r.status() >= 400 &&
      !(path === '/v2/courses/capabilities' && r.status() === 401)) {
    failures.push([r.status(), path.replace(/[0-9a-f-]{36}/g, ':id')])
  }
})
try {
  await page.goto(origin + '/?learning=1')
  await page.getByText('Профили пилота').click()
  await page.getByRole('button', { name: 'Алина · Ф6' }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  const catalog = await (await context.request.get(origin + '/v2/courses/catalog')).json()
  const enrollment = catalog.enrollments.find(e => e.requiredCapabilities.includes('mastery.v1'))
  assert(enrollment, 'The pilot profile must already have an enrollment')
  await page.goto(origin + '/?learning=1&enrollment=' + enrollment.id)
  await page.locator('.lc-mastery').waitFor()
  await page.getByRole('button', { name: 'Алина · сменить' }).click()
  await page.getByRole('heading', { name: 'Учебная мастерская' }).waitFor()
  assert(!new URL(page.url()).searchParams.has('enrollment'))
  await page.getByText('Профили пилота').click()
  await page.getByRole('button', { name: 'Даниил · Ф6' }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.reload()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  assert.equal(await page.getByRole('alert').count(), 0)
  assert.deepEqual(failures, [])
  console.log('Смена профиля и перезагрузка: ссылка очищена, ошибок API нет.')
} finally {
  await context.close()
  await browser.close()
}
