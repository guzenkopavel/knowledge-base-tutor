// Real two-client channel handoff. Creates one synthetic enrollment and saves
// drafts only. Run in an agreed local-model slot, or resume with LAB_ENROLLMENT_ID.
import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import assert from 'node:assert/strict'

assert.equal(process.env.LAB_CHANNEL_LIVE, '1', 'Use an agreed local-model slot')
const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const dir = mkdtempSync(join(tmpdir(), 'persea-channel-'))
let browser, enrollment = process.env.LAB_ENROLLMENT_ID
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))
try {
  const aiff = join(dir, 'phrase.aiff'), wav = join(dir, 'phrase.wav')
  execFileSync('/usr/bin/say', ['-v', 'Milena', '-o', aiff, 'Тело остановилось на втором участке.'])
  execFileSync('/usr/bin/afconvert', [aiff, wav, '-f', 'WAVE', '-d', 'LEI16@48000'])
  execFileSync('.venv/bin/python', ['-c',
    'import wave,sys; p=sys.argv[1]; w=wave.open(p); q=w.getparams(); d=w.readframes(w.getnframes()); w.close(); w=wave.open(p,"wb"); w.setparams(q); w.writeframes(d+b"\\0"*(q.framerate*q.nchannels*q.sampwidth*3)); w.close()', wav])
  browser = await chromium.launch({ channel: 'chrome', args: ['--use-fake-device-for-media-stream',
    '--use-file-for-fake-audio-capture=' + wav, '--autoplay-policy=no-user-gesture-required'] })
  async function client() {
    const context = await browser.newContext({ permissions: ['microphone'] })
    context.setDefaultTimeout(90000)
    const page = await context.newPage()
    const turns = [], observations = [], speaks = []
    page.on('websocket', socket => socket.on('framesent', event => {
      if (typeof event.payload !== 'string') return
      const frame = JSON.parse(event.payload)
      if (frame.type === 'course.v2.speak') speaks.push({ requestId: frame.requestId, deliveryId: frame.deliveryId })
      if (frame.type === 'course.v2.played' && frame.playedSamples > 0) {
        const speech = speaks.find(s => s.requestId === frame.requestId)
        if (speech) speech.played = true
      }
    }))
    page.on('request', r => {
      const path = new URL(r.url()).pathname
      if (r.method() === 'POST' && path.endsWith('/mastery/turn')) turns.push(r.postDataJSON()?.purpose)
      if (r.method() === 'POST' && path.endsWith('/mastery/observe')) observations.push(path)
    })
    await page.goto(origin + '/?learning=1')
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: 'Проверка смены канала', exact: true }).click()
    await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
    return { context, page, turns, observations, speaks }
  }
  const a = await client()
  if (!enrollment) {
    const catalog = await a.context.request.get(origin + '/v2/courses/catalog')
    assert.equal(catalog.status(), 200)
    assert(!(await catalog.json()).enrollments.some(e => e.title === 'Вводная физика для 6-го класса'),
      'Зачисление уже существует. Укажите LAB_ENROLLMENT_ID для продолжения.')
    await a.page.locator('.lc-grid article').filter({ hasText: 'Вводная физика для 6-го класса' })
      .getByRole('button', { name: 'Начать курс' }).click()
    await a.page.locator('article.lc-mastery').waitFor()
    enrollment = new URL(a.page.url()).searchParams.get('enrollment')
    assert(enrollment)
    console.log('Публичный ID зачисления', enrollment)
  } else {
    assert(/^[0-9a-f-]{36}$/.test(enrollment))
    await a.page.goto(origin + '/?learning=1&enrollment=' + enrollment)
  }
  async function state(context) {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + enrollment + '/mastery')
    assert.equal(r.status(), 200)
    return r.json()
  }
  let current, requested = false
  for (let n = 0; n < 150; n++) {
    current = await state(a.context)
    if (current.questionId && ['ready', 'waiting_input'].includes(current.status)) break
    if (['unknown', 'rejected', 'requires_review'].includes(current.status))
      throw Error('Преподаватель требует сверки: ' + current.status)
    if (['ready', 'waiting_input'].includes(current.status) && !current.questionId &&
        !requested && n > 10) {
      const prompt = a.page.getByLabel('Ваш ответ')
      await prompt.waitFor()
      await prompt.fill('Покажи учебную карточку с полем короткого ответа по F1, чтобы я мог ответить самостоятельно.')
      await a.page.getByRole('button', { name: 'Отправить', exact: true }).click()
      requested = true
    }
    await delay(2000)
  }
  assert(current?.questionId, 'Преподаватель не выдал карточку с вопросом. Повторная отправка не выполнялась.')
  assert(!current.parts.length || current.parts.some(p => p.allowFreeText), 'Нужна карточка со свободным ответом')
  const identity = [current.generation, current.actionId, current.questionId]
  const initialTurns = a.turns.length
  const field = page => current.parts.length ? page.getByRole('textbox', { name: current.parts.find(p => p.allowFreeText).prompt })
    : page.getByLabel('Ваш ответ')
  const resumeDraft = process.env.LAB_CHANNEL_RESUME_DRAFT === '1'
  if (!resumeDraft) {
    await field(a.page).fill('На втором участке координата постоянна.')
    await a.page.getByRole('button', { name: 'Сохранить черновик' }).click()
    await a.page.getByText('Черновик сохранён.').waitFor()
  }
  const saved = await state(a.context)
  assert(saved.draft?.revision > 0)
  const b = await client()
  await b.page.goto(origin + '/?learning=1&enrollment=' + enrollment)
  await field(b.page).waitFor()
  assert.equal(await field(b.page).inputValue(), await field(a.page).inputValue())
  const reopened = await state(b.context)
  assert.deepEqual([reopened.generation, reopened.actionId, reopened.questionId], identity)
  assert.equal(reopened.draft.revision, saved.draft.revision)
  await b.page.getByText('Голос и озвучивание').click()
  let transcript
  if (!resumeDraft) {
    await b.page.getByRole('button', { name: 'Включить микрофон' }).click()
    try {
      await b.page.getByRole('button', { name: 'Добавить в форму' }).waitFor()
    } catch (error) {
      console.error('Статус распознавания', await b.page.getByRole('region', { name: 'Голос занятия' })
        .getByRole('status').innerText())
      throw error
    }
    transcript = await b.page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue()
    assert(/[А-Яа-яЁё]/.test(transcript), 'Нужна русская расшифровка')
    await b.page.getByRole('button', { name: 'Добавить в форму' }).click()
    assert.equal(await field(b.page).inputValue(), transcript)
    await b.page.getByRole('button', { name: 'Сохранить черновик' }).click()
    await b.page.getByText('Черновик сохранён.').waitFor()
  } else {
    transcript = await field(b.page).inputValue()
    assert(/[А-Яа-яЁё]/.test(transcript), 'Нужен ранее сохранённый русский черновик')
  }
  const changed = await state(b.context)
  if (!resumeDraft) assert(changed.draft.revision > saved.draft.revision)
  assert([changed.draft.text, ...Object.values(changed.draft.answers || {})].includes(transcript),
    'Сохранённый черновик должен содержать подтверждённую расшифровку')
  assert.deepEqual([changed.generation, changed.actionId, changed.questionId], identity)
  const speak = b.page.getByRole('button', { name: /^Озвучить фрагмент 1 ·/ })
  const stop = b.page.getByRole('button', { name: 'Остановить озвучивание' })
  for (let i = 0; i < 2; i++) {
    await speak.click()
    await stop.waitFor()
    await stop.waitFor({ state: 'hidden', timeout: 180000 })
  }
  assert.equal(b.speaks.length, 2)
  assert.equal(b.speaks[0].deliveryId, b.speaks[1].deliveryId)
  assert.notEqual(b.speaks[0].requestId, b.speaks[1].requestId)
  assert(b.speaks.every(s => s.played), 'Обе реплики должны иметь подтверждённое воспроизведение')
  function readSpeechAudit() { return JSON.parse(execFileSync('.venv/bin/python', ['-c', `
import json,sys,psycopg
from scripts.learning_lab.database import ROOT,docker
s=json.loads((ROOT/'demo/private.json').read_text()); p=docker('port','learning-pg-'+s['id'][:16],'5432/tcp').split(':')[-1]
with psycopg.connect(host='127.0.0.1',port=p,dbname='companion_courses',user='companion_courses',password=s['companion_courses']) as db:
 db.execute('SET TRANSACTION READ ONLY')
 print(json.dumps(db.execute('SELECT termination,span_end FROM learning_mastery_voice_outputs WHERE request_id=ANY(%s)',(json.loads(sys.argv[1]),)).fetchall()))
`, JSON.stringify(b.speaks.map(s => s.requestId))], { encoding: 'utf8' })) }
  let audit = []
  for (let n = 0; n < 20; n++) {
    audit = readSpeechAudit()
    if (audit.length === 2 && audit.every(([termination]) => termination === 'complete')) break
    await delay(1000)
  }
  assert.equal(audit.length, 2)
  assert(audit.every(([termination, end]) => termination === 'complete' && end > 0),
    'Обе реплики должны быть полностью подтверждены журналом')
  await a.page.reload()
  await field(a.page).waitFor()
  assert.equal(await field(a.page).inputValue(), transcript)
  assert.equal(a.turns.length + b.turns.length, initialTurns, 'Черновик не должен стать отправленным ответом')
  // Simulate the browser visibility notification when headless Chrome cannot
  // physically background a window. No shown receipt may be sent while hidden.
  await a.page.getByText('Голос и озвучивание').click()
  await a.page.getByRole('button', { name: /^Озвучить фрагмент 1 ·/ }).click()
  await a.page.getByRole('button', { name: 'Остановить озвучивание' }).waitFor()
  await a.page.waitForTimeout(1500)
  const count = a.observations.length
  await a.page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' })
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => true })
    document.dispatchEvent(new Event('visibilitychange'))
    window.scrollTo(0, document.body.scrollHeight)
  })
  await a.page.getByText(/Голосовое соединение остановлено/).waitFor()
  await a.page.getByRole('button', { name: 'Остановить озвучивание' }).waitFor({ state: 'hidden' })
  await a.page.waitForTimeout(1500)
  assert.equal(a.observations.length, count)
  await a.page.evaluate(() => {
    delete document.visibilityState
    delete document.hidden
    document.dispatchEvent(new Event('visibilitychange'))
  })
  console.log('Одна карточка и черновик восстановлены в двух клиентах, русская диктовка сохранена. Фоновая видимость проверена событием браузера.')
  await a.context.close(); await b.context.close()
} finally {
  await browser?.close()
  rmSync(dir, { recursive: true, force: true })
}
