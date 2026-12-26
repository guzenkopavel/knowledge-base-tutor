// Read-only check for the dedicated manual F1 → F9 learner.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  for (const [profile, permitted] of [
    ['pilot-manual-f6-transfer', true],
    ['pilot-manual-f6', false],
  ]) {
    const context = await browser.newContext()
    context.setDefaultTimeout(240000)
    try {
      const login = await context.request.post(origin + '/lab/login/' + profile,
        { headers: { Origin: origin } })
      assert.equal(login.status(), 200)
      const response = await context.request.get(origin + '/v2/courses/catalog')
      assert.equal(response.status(), 200)
      const catalog = await response.json()
      assert.equal(catalog.enrollments.length, 0, 'Profile must remain empty')
      const pilot = catalog.courses.filter(c => c.title.includes('самостоятельная проба F1'))
      const targets = catalog.courses.filter(c => c.title.includes('продолжение F'))
      assert.equal(pilot.length, permitted ? 1 : 0)
      assert.equal(targets.length, permitted ? 2 : 0)
      const page = await context.newPage()
      const writes = []
      page.on('request', r => {
        if (r.method() !== 'GET' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
          writes.push(new URL(r.url()).pathname)
      })
      await page.goto(origin + '/?learning=1')
      await page.evaluate(profile => sessionStorage.setItem('labWho', profile), profile)
      await page.reload()
      await page.getByRole('heading', { name: 'Доступные программы' }).waitFor()
      const card = page.locator('.lc-grid article').filter({ hasText: 'самостоятельная проба F1' })
      assert.equal(await card.count(), permitted ? 1 : 0)
      if (permitted) {
        await card.getByRole('button', { name: 'Начать курс' }).waitFor()
        assert.equal(await card.getByRole('button', { name: 'Подобрать программу' }).count(), 0)
      }
      assert.deepEqual(writes, [])
      console.log(profile + ' — каталог проверен, зачислений и записей нет')
    } finally { await context.close() }
  }
} finally { await browser.close() }
