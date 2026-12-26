// Read a closed meeting from the learner's history without changing the lesson.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
assert.equal(process.env.LAB_REVIEW_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  const writes = []
  page.on('request', r => {
    if (r.method() !== 'GET' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  await page.goto(origin + '/?learning=1')
  if (['pilot-f9-import-check', 'pilot-f6-f1-ac02', 'pilot-transfer-f6'].includes(process.env.LAB_ACTOR)) {
    const actor = process.env.LAB_ACTOR
    const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
    assert.equal(login.status(), 200)
    await page.evaluate(a => sessionStorage.setItem('labWho', a), actor)
    await page.reload()
  } else {
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: profile, exact: true }).click()
  }
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  if (process.env.LAB_REVIEW_HISTORY_INDEX) {
    const index = Number(process.env.LAB_REVIEW_HISTORY_INDEX)
    assert(Number.isSafeInteger(index) && index > 0)
    await page.getByText('История разборов встреч').click()
    await page.getByRole('button', { name: 'Встреча ' + index, exact: true }).click()
  } else if (!process.env.LAB_REVIEW_CURRENT) {
    await page.getByText('История разборов встреч').click()
    await page.getByRole('button', { name: 'Встреча 1', exact: true }).click()
  }
  const review = page.getByRole('region', { name: 'Разбор встречи' })
  await review.getByText(/Разбор завершён|Нужен разбор/).first().waitFor({ timeout: 60000 })
  const criteria = review.locator('li')
  assert(await criteria.count() > 0, 'Разбор должен содержать критерии')
  assert.deepEqual(writes, [])
  console.log('Разбор в истории:', await review.innerText())
  await context.close()
} finally { await browser.close() }
