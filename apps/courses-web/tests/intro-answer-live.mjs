// One explicit practice response after consent and clarification.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_INTRO_ANSWER_LIVE, '1')
const id = '78bfd23a-9c14-4417-9c7a-2dddef30a91b'
const origin = 'http://127.0.0.1:19550'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-intro-answer.json')
assert(!existsSync(marker), 'Ответ уже отправлялся. Повтор запрещён.')
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext({ viewport: { width: 1100, height: 850 } })
  const page = await context.newPage()
  page.setDefaultTimeout(90000)
  const turns = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
      turns.push(r.postDataJSON()?.purpose)
  })
  async function read() {
    for (let n = 0; n < 60; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(1000)
    }
    throw Error('Чтение занятия недоступно')
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: 'Проверка самостоятельной F1', exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  let v = await read()
  assert(v.questionId && v.trainingConsent?.status === 'accepted' && v.lastAction?.kind === 'help' &&
    v.lastAction.status === 'confirmed')
  const p = v.presentations.find(x => x.public.source.id === 'learning-demo:start-ruler')
  assert(p && JSON.stringify(p.public.data.t) === '[0,1,2,3]' &&
    JSON.stringify(p.public.data.x) === '[1,3,3,4]')
  const question = v.questionId
  const panel = page.locator('[data-visible-part="ruler"]')
  await panel.waitFor()
  await panel.evaluate(el => el.scrollIntoView({ block: 'center' }))
  for (let n = 0; n < 90; n++) {
    v = await read()
    if (v.presentations.find(x => x.id === p.id)?.status === 'shown') break
    await page.waitForTimeout(1000)
  }
  assert.equal(v.presentations.find(x => x.id === p.id)?.status, 'shown')
  assert.equal(v.questionId, question)
  await page.getByLabel('Ваш ответ').fill(
    'Остановка началась в 1 с и закончилась в 2 с. За время остановки путь равен 0 м. За всё наблюдение от 0 до 3 с тело прошло 3 м.')
  writeFileSync(marker, JSON.stringify({ generation: v.generation, questionId: question, version: v.version }),
    { mode: 0o600, flag: 'wx' })
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/turn'))
  await page.getByRole('button', { name: 'Отправить', exact: true }).click()
  const r = await response
  assert.equal(r.request().postDataJSON()?.purpose, 'answer')
  assert.equal(r.status(), 200, 'Ответ не принят. Повтор запрещён.')
  for (let n = 0; n < 180; n++) {
    v = await read()
    if (v.lastAction?.kind === 'turn' && ['confirmed', 'rejected', 'review'].includes(v.lastAction.status)) break
    await page.waitForTimeout(1000)
  }
  assert.deepEqual(turns, ['answer'])
  console.log('Тренировочный ответ', { status: v.lastAction, consent: v.trainingConsent?.status, turns })
} finally { await browser.close() }
