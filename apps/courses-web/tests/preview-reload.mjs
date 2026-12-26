// Verify existing preview and enrollment links. No preview or learner turn is created.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = 'http://127.0.0.1:19550'
const actor = process.env.LAB_QA_ACTOR || 'pilot-appsec'
const preview = process.env.LAB_PREVIEW_ID
const enrollment = process.env.LAB_ENROLLMENT_ID
const course = process.env.LAB_COURSE_ID || 'mobile-appsec'
assert(preview && enrollment, 'Set LAB_PREVIEW_ID and LAB_ENROLLMENT_ID to existing public IDs')
assert(['pilot-appsec', 'pilot-f9', 'pilot-f6-recheck'].includes(actor))
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext()
const page = await context.newPage()
try {
  const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  const report = async () => {
    const r = await context.request.get(origin + '/v2/courses/previews/' + preview)
    assert.equal(r.status(), 200)
    return r.json()
  }
  const mastery = async () => {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + enrollment + '/mastery')
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto(origin + '/?learning=1')
  await page.evaluate(who => sessionStorage.setItem('labWho', who), actor)
  const url = origin + '/?learning=1&course=' + encodeURIComponent(course) + '&preview=' + encodeURIComponent(preview)
  await page.goto(url)
  await page.getByRole('dialog').waitFor()
  const before = await report()
  await page.reload()
  await page.getByRole('dialog').waitFor()
  const after = await report()
  assert.equal(after.version, before.version)
  assert.equal(after.digest, before.digest)
  assert.equal(new URL(page.url()).searchParams.get('preview'), preview)
  await page.goto(origin + '/?learning=1&enrollment=' + encodeURIComponent(enrollment))
  await page.locator('.lc-mastery').waitFor()
  const first = await mastery()
  await page.reload()
  await page.locator('.lc-mastery').waitFor()
  const second = await mastery()
  assert.equal(second.generation, first.generation)
  assert.equal(second.version, first.version)
  assert.equal(new URL(page.url()).searchParams.get('enrollment'), enrollment)
  console.log('Reload сохранил версию предпросмотра, поколение и версию занятия.')
} finally {
  await context.close()
  await browser.close()
}
