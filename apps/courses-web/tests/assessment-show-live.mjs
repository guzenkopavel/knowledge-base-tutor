// Observe a real assessment in the browser. Scrolling is the only interaction
// with the lesson. The application emits its normal visibility receipts.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

assert.equal(process.env.LAB_ASSESSMENT_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext({ viewport: { width: 1400, height: 1000 } })
  const page = await context.newPage()
  page.setDefaultTimeout(60000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.includes('/mastery/'))
      writes.push(new URL(r.url()).pathname.split('/').at(-1))
  })
  const state = async () => {
    const response = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
    assert.equal(response.status(), 200)
    return response.json()
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const initial = await state()
  assert(initial.questionId && initial.assessmentCriteria?.length)
  for (const p of initial.presentations || []) {
    for (const part of p.requiredParts) {
      const element = page.locator('[data-visible-part="' + part + '"]').first()
      await element.scrollIntoViewIfNeeded()
      let shown = false
      for (let n = 0; n < 40; n++) {
        const current = (await state()).presentations.find(x => x.id === p.id)
        if (current?.shownParts.includes(part)) { shown = true; break }
        await page.waitForTimeout(500)
      }
      assert(shown, 'Показ части не подтверждён: ' + part)
      console.log('Подтверждён показ части', part)
    }
  }
  const final = await state()
  assert.equal(final.questionId, initial.questionId)
  assert(writes.every(w => w === 'observe' || w === 'presentation-observe'),
    'Ожидались только квитанции показа: ' + writes.join(','))
  console.log('Вопрос:', final.prompt)
  console.log('Критерии:', JSON.stringify(final.assessmentCriteria))
  console.log('Поля формы:', await page.locator('article.lc-mastery textarea').count())
  console.log('Показ:', JSON.stringify(final.presentations.map(p => ({ id: p.id, status: p.status, parts: p.shownParts }))))
  await context.close()
} finally { await browser.close() }
