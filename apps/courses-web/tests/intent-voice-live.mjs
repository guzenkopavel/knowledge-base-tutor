// Real local Russian speech → reviewed transcript → intent → preview. This
// creates durable work and uses the local model. Run only in an agreed slot.
import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import assert from 'node:assert/strict'

assert.equal(process.env.LAB_VOICE_LIVE, '1', 'Set LAB_VOICE_LIVE=1 in an agreed local model slot')
const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
const profile = process.env.LAB_VOICE_PROFILE || 'Проверка голосового замысла'
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const dir = mkdtempSync(join(tmpdir(), 'persea-intent-voice-'))
const phrases = [
  'Я хочу научиться защищать черновики на общем планшете при смене сотрудников. У меня есть два часа в неделю.',
  'Исправлю расписание. Два занятия по тридцать минут. Я читаю по русски и по английски, а аудио слушаю по русски.',
]
let browser, url, context
const writes = []
async function open(phrase) {
  await browser?.close()
  const aiff = join(dir, 'phrase.aiff'), wav = join(dir, 'phrase.wav')
  execFileSync('/usr/bin/say', ['-v', 'Milena', '-o', aiff, phrase])
  execFileSync('/usr/bin/afconvert', [aiff, wav, '-f', 'WAVE', '-d', 'LEI16@48000'])
  execFileSync('.venv/bin/python', ['-c',
    'import wave,sys; p=sys.argv[1]; w=wave.open(p); q=w.getparams(); d=w.readframes(w.getnframes()); w.close(); w=wave.open(p,"wb"); w.setparams(q); rate=q.framerate*q.nchannels*q.sampwidth; w.writeframes(bytes(int(rate*1.5))+d+bytes(rate*6)); w.close()', wav])
  browser = await chromium.launch({ channel: 'chrome', args: ['--use-fake-device-for-media-stream',
    '--use-file-for-fake-audio-capture=' + wav + '%noloop', '--autoplay-policy=no-user-gesture-required'] })
  context = await browser.newContext({ permissions: ['microphone'] })
  context.setDefaultTimeout(100000)
  const page = await context.newPage()
  page.on('response', r => {
    const path = new URL(r.url()).pathname
    if (path.startsWith('/v2/courses/') && r.request().method() === 'POST') {
      let body = {}; try { body = r.request().postDataJSON() || {} } catch { /* no body */ }
      writes.push({ path, status: r.status(), source: body.source, transcript: !!body.transcriptId })
    }
  })
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  if (url) await page.goto(url)
  return page
}
async function dictate(page) {
  await page.getByText('Голос и озвучивание').click()
  await page.getByRole('button', { name: 'Включить микрофон' }).waitFor({ timeout: 900000 })
  await page.getByRole('button', { name: 'Включить микрофон' }).click()
  try { await page.getByRole('button', { name: 'Добавить в форму' }).waitFor() }
  catch (error) {
    console.error('Голосовой статус', await page.getByRole('region', { name: 'Голос занятия' }).getByRole('status').innerText())
    throw error
  }
  const text = await page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue()
  assert(text.trim() && /[А-Яа-яЁё]/.test(text), 'Нужна русская расшифровка')
  await page.getByRole('button', { name: 'Добавить в форму' }).click()
  return text
}
async function waitReady(page) {
  let confirmed = false
  for (let n = 0; n < 450; n++) {
    const unchanged = page.getByRole('button', { name: 'Подтвердить без изменений' })
    if (!confirmed && await unchanged.isVisible() && await unchanged.isEnabled()) {
      await unchanged.click(); confirmed = true
    }
    const preview = page.getByRole('button', { name: 'Подготовить предпросмотр' })
    if (await preview.isVisible()) {
      const confirm = page.getByRole('button', { name: 'Подтвердить параметры' })
      if (await confirm.isEnabled()) { await confirm.click(); return }
    }
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  throw Error('Обсуждение не завершилось')
}
try {
  const resume = process.env.LAB_VOICE_INTENT_ID
  const savedPreview = process.env.LAB_VOICE_PREVIEW_ID
  if (resume) {
    assert(/^[0-9a-f-]{36}$/.test(resume))
    if (savedPreview) assert(/^personal-[0-9a-f-]{36}$/.test(savedPreview))
    url = origin + '/?learning=1&course=mobile-appsec&intent=' + resume +
      (savedPreview ? '&intentPreview=' + savedPreview : '')
  }
  let page = await open(phrases[0])
  if (!resume) {
  await page.locator('.lc-grid article').filter({ hasText: 'Mobile AppSec. Общий планшет' })
    .getByRole('button', { name: 'Подобрать программу' }).click()
  await page.getByLabel('Читаю по-английски').check()
  await page.getByLabel('Минут', { exact: true }).nth(0).fill('60')
  await page.getByLabel('Минут', { exact: true }).nth(1).fill('60')
  await page.getByRole('button', { name: 'Начать голосовой черновик' }).click()
  await page.getByRole('heading', { name: 'Продиктуйте цель' }).waitFor()
  url = page.url()
  assert(new URL(url).searchParams.has('intent'))
  const goal = await dictate(page)
  assert(/планшет|черновик|защищ/i.test(goal), 'Цель не распознана по смыслу')
  await page.getByRole('button', { name: 'Подтвердить цель и начать обсуждение' }).click()
  await page.getByRole('button', { name: 'Отправить уточнение' }).waitFor()
  const id = new URL(url).searchParams.get('intent')
  async function intent() {
    const r = await context.request.get(origin + '/v2/courses/intents/' + id)
    assert.equal(r.status(), 200)
    return r.json()
  }
  const initial = await intent()
  assert.equal(initial.request.windows.reduce((n, w) => n + w.minutes, 0), 120)
  page = await open(phrases[1])
  await page.getByRole('button', { name: 'Отправить уточнение' }).waitFor()
  const clarification = await dictate(page)
  assert(/тридцать|30/i.test(clarification) && /русск/i.test(clarification), 'Уточнение не распознано по смыслу')
  await page.getByRole('button', { name: 'Изменить замысел' }).click()
  await page.getByLabel('Минут', { exact: true }).nth(0).fill('30')
  await page.getByLabel('Минут', { exact: true }).nth(1).fill('30')
  await page.getByRole('button', { name: 'Сохранить новую версию' }).click()
  for (let n = 0; n < 450; n++) {
    const latest = await intent()
    if (latest.version > initial.version && latest.request.windows.reduce((sum, w) => sum + w.minutes, 0) === 60) break
    if (n === 449) throw Error('Исправленная нагрузка не сохранена')
    await new Promise(resolve => setTimeout(resolve, 2000))
  }
  await page.reload()
  const reopened = await intent()
  assert.equal(reopened.request.windows.reduce((n, w) => n + w.minutes, 0), 60)
  assert.deepEqual(reopened.request.languages.reading, ['ru', 'en'])
  assert.deepEqual(reopened.request.languages.audio, ['ru'])
  }
  if (!savedPreview) {
    await waitReady(page)
    await page.getByRole('button', { name: 'Подготовить предпросмотр' }).click()
  } else {
    const confirm = page.getByRole('button', { name: 'Подтвердить параметры' })
    await confirm.waitFor({ timeout: 120000 })
    await confirm.click()
  }
  await page.getByRole('region', { name: 'Предпросмотр программы' }).waitFor({ timeout: 900000 })
  const carryover = page.getByLabel('Начать сейчас с переносом остатка')
  if (process.env.LAB_VOICE_START === '1' && await carryover.isVisible()) await carryover.check()
  await page.getByRole('button', { name: 'Согласиться и начать эту программу' }).waitFor({ timeout: 900000 })
  const turns = writes.filter(w => w.path.endsWith('/turns'))
  if (!resume) {
    assert(turns.filter(w => w.transcript).length === 2)
    assert(turns.filter(w => w.transcript).every(w => w.status === 200 && ['voice_transcript', 'edited_transcript'].includes(w.source)))
  }
  assert(!writes.some(w => w.path.endsWith('/select')))
  console.log('Русский голосовой замысел и уточнение подтверждены, предпросмотр готов. Ссылка:', url)
  if (process.env.LAB_VOICE_START === '1') {
    const start = page.getByRole('button', { name: 'Согласиться и начать эту программу' })
    await page.waitForFunction(() => [...document.querySelectorAll('button')].some(button =>
      button.textContent?.includes('Согласиться и начать эту программу') && !button.disabled), null, { timeout: 120000 })
    assert(await start.isEnabled())
    await start.click()
    const id = new URL(url).searchParams.get('intent')
    let selection
    for (let n = 0; n < 450; n++) {
      const response = await context.request.get(origin + '/v2/courses/intents/' + id + '/selection')
      assert.equal(response.status(), 200)
      selection = await response.json()
      assert.notEqual(selection.status, 'rejected')
      if (selection.status === 'active') break
      await new Promise(resolve => setTimeout(resolve, 2000))
    }
    assert(selection?.status === 'active' && selection.enrollmentId, 'Зачисление требует сверки')
    await page.getByRole('button', { name: 'Открыть занятие' }).click()
    await page.locator('article.lc-mastery').waitFor()
    await page.reload()
    await page.locator('article.lc-mastery').waitFor()
    assert.equal(writes.filter(w => w.path.endsWith('/select')).length, 1)
    console.log('Единственное зачисление:', selection.enrollmentId)
  }
} finally { await browser?.close(); rmSync(dir, { recursive: true, force: true }) }
