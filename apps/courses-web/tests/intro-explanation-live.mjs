// Close the introductory meeting, then report the erroneous explanation.
// This does not submit a new answer or request a new lesson.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_INTRO_EXPLANATION_LIVE, '1')
const id = '78bfd23a-9c14-4417-9c7a-2dddef30a91b'
const origin = 'http://127.0.0.1:19550'
const prefix = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-intro')
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(90000)
  const writes = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  async function get(path) {
    for (let n = 0; n < 60; n++) {
      try {
        const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + path)
        if (r.status() === 200) return r.json()
        assert([409, 503].includes(r.status()))
      } catch (e) { if (!String(e).includes('ECONNREFUSED')) throw e }
      await page.waitForTimeout(1000)
    }
    throw Error('Чтение недоступно')
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: 'Проверка самостоятельной F1', exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  const view = await get('/mastery')
  assert.equal(view.lastAction?.status, 'confirmed')
  const erroneous = view.messages.find(m => m.role === 'teacher' &&
    m.text.includes('начинается в момент t = 0 с') && m.text.includes('заканчивается в момент t = 3 с'))
  assert(erroneous, 'Не найдено исходное ошибочное объяснение')
  const meeting = await get('/mastery/meeting')
  if (meeting.status === 'open') {
    assert(!existsSync(prefix + '-close.json'))
    writeFileSync(prefix + '-close.json', JSON.stringify({ meetingId: meeting.id, revision: meeting.revision }),
      { mode: 0o600, flag: 'wx' })
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/meeting/close'))
    await page.getByRole('button', { name: 'Закрыть встречу' }).click()
    assert.equal((await response).status(), 200)
  }
  for (let n = 0; n < 60; n++) {
    if ((await get('/mastery/meeting')).status === 'closed') break
    await page.waitForTimeout(1000)
  }
  assert.equal((await get('/mastery/meeting')).status, 'closed')
  await page.getByText('Сообщить об ошибке объяснения').click()
  const reports = await get('/explanation-reports')
  assert(reports.targets.some(t => t.id === erroneous.id), 'Объяснение пока недоступно для жалобы')
  assert(!reports.reports.some(r => r.messageId === erroneous.id))
  assert(!existsSync(prefix + '-report.json'))
  await page.getByLabel('Объяснение', { exact: true }).selectOption(erroneous.id)
  await page.getByLabel('Что произошло').fill(
    'В объяснении остановкой назван весь интервал 0–3 с. На линейке координата постоянна только с 1 до 2 с. ' +
    'За остановку путь равен 0 м, за всё наблюдение 3 м. Прошу исправить объяснение.')
  writeFileSync(prefix + '-report.json', JSON.stringify({ messageId: erroneous.id, version: reports.version }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/explanation-reports'))
  await page.getByRole('button', { name: 'Отправить жалобу' }).click()
  assert.equal((await response).status(), 200)
  let after
  for (let n = 0; n < 60; n++) {
    after = await get('/explanation-reports')
    if (after.reports.some(r => r.messageId === erroneous.id)) break
    await page.waitForTimeout(1000)
  }
  assert(after.reports.some(r => r.messageId === erroneous.id && r.status === 'pending'))
  assert(!writes.some(w => w.endsWith('/mastery/turn')))
  console.log('Жалоба сохранена', { messageId: erroneous.id, meeting: meeting.id, writes })
} finally { await browser.close() }
