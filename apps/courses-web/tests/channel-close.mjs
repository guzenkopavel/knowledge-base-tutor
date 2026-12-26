// Close and resume the dedicated synthetic enrollment without submitting work.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'

const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
const id = process.env.LAB_ENROLLMENT_ID
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert(/^[0-9a-f-]{36}$/.test(id || ''))
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext()
const page = await context.newPage()
let turns = 0
page.on('request', r => {
  if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn')) turns++
})
try {
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: 'Проверка смены канала', exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  const read = async suffix => {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery' + suffix)
    assert.equal(r.status(), 200)
    return r.json()
  }
  const before = await read(''), meeting = await read('/meeting')
  assert(before.questionId && before.draft?.revision > 0)
  await page.getByRole('button', { name: 'Закрыть встречу' }).click()
  await page.getByRole('button', { name: 'Возобновить встречу' }).waitFor()
  assert.equal((await read('/meeting')).status, 'closed')
  assert.equal(await page.getByRole('button', { name: 'Сохранить черновик' }).count(), 0)
  await page.reload()
  await page.getByRole('button', { name: 'Возобновить встречу' }).waitFor()
  await page.getByRole('button', { name: 'Возобновить встречу' }).click()
  await page.getByRole('button', { name: 'Закрыть встречу' }).waitFor()
  const after = await read(''), resumed = await read('/meeting')
  assert.equal(resumed.status, 'open')
  assert.notEqual(resumed.id, meeting.id)
  assert.equal(after.questionId, before.questionId)
  assert.equal(after.draft.revision, before.draft.revision)
  assert.deepEqual(after.draft, before.draft)
  await page.reload()
  assert.equal((await read('')).draft.revision, before.draft.revision)
  assert.equal(turns, 0)
  console.log('Встреча закрыта и возобновлена с той же карточкой и черновиком. Ответ не отправлялся.')
} finally { await context.close(); await browser.close() }
