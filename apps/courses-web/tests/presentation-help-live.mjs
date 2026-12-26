// Ask once about an explicitly selected training presentation.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_PRESENTATION_HELP_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_PROFILE
const expected = process.env.LAB_EXPECT_VERSION, prompt = process.env.LAB_HELP_PROMPT
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && expected && prompt)
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-presentation-help.json')
const verify = process.env.LAB_HELP_VERIFY_ONLY === '1'
assert(verify ? existsSync(marker) : !existsSync(marker), 'Сверьте предыдущий вопрос без повторной отправки.')
const origin = 'http://127.0.0.1:19550'
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const turns = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
      turns.push(r.postDataJSON()?.purpose)
  })
  async function read() {
    for (let n = 0; n < 60; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(2000)
    }
    throw Error('Состояние требует сверки')
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  if (verify) {
    const expected = JSON.parse(readFileSync(marker, 'utf8'))
    let after
    for (let n = 0; n < 180; n++) {
      after = await read()
      if (after.lastAction?.kind === 'help' && ['confirmed', 'rejected', 'review'].includes(after.lastAction.status)) break
      await page.waitForTimeout(2000)
    }
    assert.equal(after.generation, expected.generation)
    assert.deepEqual(turns, [])
    console.log('Сверка уточнения', JSON.stringify({ lastAction: after.lastAction,
      presentation: after.presentations.find(x => x.id === expected.presentationId)?.control.teacherMarks }))
  } else {
  const before = await read()
  assert.equal(String(before.version), expected)
  assert(before.canAskHelp && !before.questionId && ['ready', 'waiting_input'].includes(before.status))
  const p = before.presentations.find(x => x.public.source.id === 'learning-demo:F1-ruler' && x.public.mode === 'training')
  assert(p?.status === 'shown' && p.control.selection?.interval)
  const ruler = page.locator('[data-visible-part="ruler"]')
  await ruler.waitFor()
  await ruler.evaluate(el => el.scrollIntoView({ block: 'center' }))
  await ruler.getByText('Выбор ученика · 2–4 с').waitFor()
  assert.deepEqual(p.control.selection.interval, [2, 4])
  await page.getByRole('button', { name: 'Поделиться выбранным и задать вопрос' }).click()
  await page.getByLabel('Ваш вопрос', { exact: true }).fill(prompt)
  writeFileSync(marker, JSON.stringify({ version: before.version, generation: before.generation,
    presentationId: p.id, revision: p.revision }), { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Спросить преподавателя' }).click()
  const r = await response
  assert.equal(r.status(), 200)
  assert.equal(r.request().postDataJSON().purpose, 'help')
  let after
  for (let n = 0; n < 180; n++) {
    after = await read()
    if (after.lastAction?.kind === 'help' && ['confirmed', 'rejected', 'review'].includes(after.lastAction.status)) break
    await page.waitForTimeout(2000)
  }
  assert.deepEqual(turns, ['help'])
  assert.equal(after.generation, before.generation)
  console.log('Уточнение по выбранной отметке', JSON.stringify({ lastAction: after.lastAction,
    presentation: after.presentations.find(x => x.id === p.id)?.control.teacherMarks }))
  }
} finally { await browser.close() }
