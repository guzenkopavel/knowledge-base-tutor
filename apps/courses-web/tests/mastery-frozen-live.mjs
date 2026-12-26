// Read-only real-browser check of a frozen enrollment. Never sends a lesson
// command or a transfer action.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
assert.equal(process.env.LAB_TRANSFER_READ, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', r => {
    if (r.method() !== 'GET' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  for (let n = 0; n < 2; n++) {
    await page.getByText(/Запись занятия приостановлена/).waitFor()
    const response = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
    assert.equal(response.status(), 200)
    const view = await response.json()
    assert.equal(view.status, 'frozen')
    assert.equal(view.questionId, null)
    assert.equal(view.draft, null)
    assert.equal(await page.getByRole('button', { name: 'Закрыть встречу' }).count(), 0)
    assert.equal(await page.locator('article.lc-mastery textarea').count(), 0)
    await page.getByText('Перенос исполнителя занятия').click()
    await page.getByRole('button', { name: 'Повторить сверку и переключить' }).waitFor()
    if (!n) await page.reload()
  }
  assert.deepEqual(writes, [])
  console.log('Замороженная работа и панель переноса восстановлены после reload. Записей нет.')
  await context.close()
} finally { await browser.close() }
