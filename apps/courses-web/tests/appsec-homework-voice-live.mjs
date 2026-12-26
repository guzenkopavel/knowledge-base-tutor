// One voice draft for the already issued synthetic homework. Never submits.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir, homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_APPSEC_HOMEWORK_VOICE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
const question = process.env.LAB_QUESTION_ID
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && question)
const origin = 'http://127.0.0.1:19550'
const dir = mkdtempSync(join(tmpdir(), 'persea-homework-voice-'))
let browser
try {
  const aiff = join(dir, 'phrase.aiff'), wav = join(dir, 'phrase.wav')
  execFileSync('/usr/bin/say', ['-v', 'Milena', '-o', aiff,
    'Нина после повторного входа открывает свой документ и сравнивает его с сохранённой версией.'])
  execFileSync('/usr/bin/afconvert', [aiff, wav, '-f', 'WAVE', '-d', 'LEI16@48000'])
  execFileSync('.venv/bin/python', ['-B', '-c',
    'import wave,sys; p=sys.argv[1]; w=wave.open(p,"rb"); q=w.getparams(); d=w.readframes(w.getnframes()); w.close(); w=wave.open(p,"wb"); w.setparams(q); rate=q.framerate*q.nchannels*q.sampwidth; w.writeframes(bytes(int(rate*1.5))+d+bytes(rate*6)); w.close()', wav])
  browser = await chromium.launch({ channel: 'chrome', args: [
    '--autoplay-policy=no-user-gesture-required', '--use-fake-device-for-media-stream',
    '--use-file-for-fake-audio-capture=' + wav + '%noloop',
  ] })
  const context = await browser.newContext({ permissions: ['microphone'] })
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = [], frames = []
  page.on('request', r => {
    assert.equal(new URL(r.url()).origin, origin)
    if (r.method() === 'POST' && new URL(r.url()).pathname.startsWith('/v2/courses/'))
      writes.push(new URL(r.url()).pathname)
  })
  page.on('websocket', ws => {
    assert.equal(new URL(ws.url()).pathname, '/course.v2')
    ws.on('framereceived', frame => {
      if (typeof frame.payload !== 'string') return
      try {
        const m = JSON.parse(frame.payload)
        frames.push({ type: m.type, decision: m.decision?.status })
      } catch { /* PCM */ }
    })
  })
  async function state() {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  const before = await state()
  assert.equal(before.questionId, question)
  assert.equal(before.version, Number(process.env.LAB_VERSION))
  assert(!before.canAskHelp && !before.draft?.revision && before.assessmentCriteria?.length > 1)
  assert(before.presentations?.every(p => p.status === 'shown'))
  const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-homework-voice.json')
  writeFileSync(marker, JSON.stringify({ question, version: before.version }), { mode: 0o600, flag: 'wx' })
  await page.getByText('Голос и озвучивание').click()
  assert(await page.getByLabel('Диктовать').getByRole('option', { name: 'Вопрос преподавателю' }).isDisabled())
  assert(before.assessmentCriteria.find(c => c.id === 'retention'))
  await page.getByLabel('Часть для диктовки').selectOption('criterion:retention')
  await page.getByRole('button', { name: 'Включить микрофон' }).click()
  await page.getByRole('button', { name: 'Добавить в форму' }).waitFor({ timeout: 90000 })
  const transcript = await page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue()
  assert(/Нин/i.test(transcript) && /документ/i.test(transcript), 'Расшифровка требует проверки')
  await page.getByRole('button', { name: 'Добавить в форму' }).click()
  const response = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/draft'))
  await page.getByRole('button', { name: 'Сохранить черновик' }).click()
  assert.equal((await response).status(), 200)
  await page.getByText('Черновик сохранён.').waitFor()
  await page.reload()
  const after = await state()
  assert.equal(after.questionId, question)
  assert(after.draft?.revision > 0 && after.draft.origins['criterion:retention'])
  assert(!writes.some(p => p.endsWith('/mastery/turn')))
  console.log(JSON.stringify({ draftRevision: after.draft.revision,
    origin: after.draft.origins['criterion:retention'].source,
    voiceFinal: frames.filter(f => f.type === 'course.v2.final').map(f => f.decision),
    helpDisabled: true, restored: true, submitted: false }))
} finally {
  await browser?.close()
  rmSync(dir, { recursive: true, force: true })
}
