// Explicitly retries exactly one block of an existing preview. Uses the local model.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = 'http://127.0.0.1:19550'
const preview = process.env.LAB_PREVIEW_ID
const block = process.env.LAB_BLOCK_ID
const actor = process.env.LAB_QA_ACTOR || 'pilot-f9'
const course = process.env.LAB_COURSE_ID || 'physics-9'
assert(preview && block, 'Set LAB_PREVIEW_ID and LAB_BLOCK_ID')
assert(['pilot-f9', 'pilot-appsec'].includes(actor))
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext()
const page = await context.newPage()
let retries = 0
page.on('response', r => {
  if (new URL(r.url()).pathname.endsWith('/retry') && r.request().method() === 'POST') retries++
})
try {
  const login = await context.request.post(origin + '/lab/login/' + actor, { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  const report = async () => {
    const r = await context.request.get(origin + '/v2/courses/previews/' + preview)
    assert.equal(r.status(), 200)
    return r.json()
  }
  const before = await report()
  const target = before.readiness.blocks.find(b => b.id === block)
  assert(target?.retryable, 'The selected block must be retryable')
  await page.goto(origin + '/?learning=1')
  await page.evaluate(who => sessionStorage.setItem('labWho', who), actor)
  await page.goto(origin + '/?learning=1&course=' + encodeURIComponent(course) + '&preview=' + encodeURIComponent(preview))
  const row = page.locator('[data-block-id="' + block + '"]')
  await row.waitFor()
  const [response] = await Promise.all([
    page.waitForResponse(r => r.url().endsWith('/retry') && r.request().method() === 'POST'),
    row.getByRole('button', { name: 'Повторить этот блок' }).click(),
  ])
  assert.equal(response.status(), 200)
  await page.reload()
  await row.waitFor()
  assert.equal(new URL(page.url()).searchParams.get('preview'), preview)
  let after
  for (let n = 0; n < 120; n++) {
    after = await report()
    if (after.readiness.blocks.find(b => b.id === block)?.status !== 'pending') break
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  const selected = after.readiness.blocks.find(b => b.id === block)
  assert.notEqual(selected.status, 'pending', 'The selected block is still processing')
  const others = r => r.readiness.blocks.filter(b => b.id !== block).map(b => [b.id, b.status, b.reason])
  assert.deepEqual(others(after), others(before), 'Other blocks must remain unchanged')
  assert.equal(retries, 1)
  console.log('Повторен один блок', block, 'Статус', selected.status, 'Причина', selected.reason || 'нет',
    'Остальные блоки сохранены. POST', retries)
  assert.equal(selected.status, 'ready', 'The selected block still needs review')
} finally {
  await context.close()
  await browser.close()
}
