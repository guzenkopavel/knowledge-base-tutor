// One explicitly selected interval and one draft save on the existing F9 card.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { mkdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_F9_AC03_WORK_LIVE, '1')
const id = process.env.LAB_F9_ENROLLMENT
assert(/^[0-9a-f-]{36}$/.test(id || ''))
assert(/^[0-9a-f-]{36}$/.test(process.env.LAB_QUESTION_ID || ''), 'Review the issued question first')
const origin = 'http://127.0.0.1:19550'
const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
mkdirSync(dir, { recursive: true, mode: 0o700 })
const mark = (stage, data) => writeFileSync(join(dir, id + '-f9-' + stage + '.json'),
  JSON.stringify(data), { flag: 'wx', mode: 0o600 })
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
context.setDefaultTimeout(240000)
const page = await context.newPage()
const writes = []
page.on('request', r => {
  assert.equal(new URL(r.url()).origin, origin)
  if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
    throw Error('Unexpected teacher turn')
})
page.on('response', r => {
  if (r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/draft'))
    writes.push(r.status())
})
async function read() {
  const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 240000 })
  assert.equal(r.status(), 200)
  return r.json()
}
try {
  const login = await context.request.post(origin + '/lab/login/pilot-f9-ac03', { headers: { Origin: origin } })
  assert.equal(login.status(), 200)
  const initial = await read()
  const p = initial.presentations.find(p => p.public.source.id === 'learning-demo:F1-graph')
  assert(initial.questionId && p?.status === 'shown' && p.public.mode === 'assessment')
  assert.deepEqual(p.public.data.t, [0, 2, 4, 6])
  assert.deepEqual(p.public.data.x, [0, 6, 6, 2])
  assert.equal(initial.questionId, process.env.LAB_QUESTION_ID)
  assert(!initial.draft?.revision, 'Existing draft requires reconciliation')
  assert(!initial.draft?.transfers?.length)
  const titles = Object.fromEntries(initial.assessmentCriteria.map(c => [c.id, c.title]))
  assert.deepEqual(Object.keys(titles).sort(), ['displacement', 'distance', 'justification', 'mean-speed', 'stop', 'velocity'])
  await page.goto(origin + '/?learning=1')
  await page.evaluate(() => sessionStorage.setItem('labWho', 'pilot-f9-ac03'))
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('[data-visible-part="position"]').waitFor()
  if (process.env.LAB_F9_SELECTION_EXISTS === '1') {
    assert.equal(p.control.controller, 'learner')
    assert.deepEqual(p.control.selection?.interval, [2, 4])
  } else {
    assert(!p.control.selection)
    if (p.control.controller === 'teacher')
      await page.getByRole('button', { name: 'Взять управление' }).click()
    await page.getByLabel('Начало, с').fill('2')
    await page.getByLabel('Конец, с').fill('4')
    await page.getByRole('button', { name: 'Отметить интервал' }).click()
  }
  const selected = page.locator('[data-selected-interval]')
  await selected.waitFor()
  await selected.scrollIntoViewIfNeeded()
  await page.getByLabel('Часть работы').selectOption('criterion:stop')
  const transferButton = page.getByRole('button', { name: 'Добавить выбранное в черновик' })
  await transferButton.waitFor()
  for (let n = 0; n < 240 && await transferButton.isDisabled(); n++) await page.waitForTimeout(1000)
  assert(await transferButton.isEnabled(), 'Selection is not visibly confirmed')
  mark('transfer', { questionId: initial.questionId, presentationId: p.id, revision: initial.draft?.revision || 0 })
  const transfer = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/draft'))
  await transferButton.click()
  assert.equal((await transfer).status(), 200)
  await page.getByRole('region', { name: 'Выбранные участки работы' }).waitFor()
  const transferred = await read()
  assert.equal(transferred.questionId, initial.questionId)
  assert.equal(transferred.draft.transfers.length, 1)
  assert.equal(transferred.draft.transfers[0].partId, 'criterion:stop')
  assert.equal(transferred.draft.transfers[0].label, 'Интервал 2–4 с')
  const values = {
    distance: '10 м',
    velocity: '0–2 с: +3 м/с; 2–4 с: 0 м/с; 4–6 с: −2 м/с.',
    'mean-speed': '1,67 м/с',
    displacement: '+2 м',
    justification: 'По горизонтальной оси отложено время, по вертикальной координата. Наклоны участков равны +3, 0 и −2 м/с. Путь равен 6 + 0 + 4 = 10 м, перемещение равно 2 − 0 = 2 м. Средняя путевая скорость равна 10/6 ≈ 1,67 м/с.',
  }
  for (const [key, value] of Object.entries(values))
    await page.getByRole('textbox', { name: titles[key], exact: true }).fill(value)
  mark('draft', { questionId: initial.questionId, revision: transferred.draft.revision })
  const saved = page.waitForResponse(r => r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/draft'))
  await page.getByRole('button', { name: 'Сохранить черновик' }).click()
  assert.equal((await saved).status(), 200)
  await page.reload()
  const result = await read()
  assert.equal(result.questionId, initial.questionId)
  assert.equal(result.draft.transfers.length, 1)
  assert(!Object.keys(result.draft.origins || {}).length)
  for (const [key, value] of Object.entries(values)) assert.equal(result.draft.criterionAnswers[key], value)
  assert.deepEqual(writes, [200, 200])
  console.log('Ф9 AC03: выбор и пять полей сохранены', result.draft.revision)
} finally {
  await context.close()
  await browser.close()
}
