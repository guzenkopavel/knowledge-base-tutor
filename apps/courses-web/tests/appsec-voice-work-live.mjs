// One real browser speech capture and one explicit submission for the AppSec
// assessment. A durable local marker fences submission after an uncertain ACK.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync, existsSync } from 'node:fs'
import { tmpdir, homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_APPSEC_VOICE_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
const stage = process.env.LAB_WORK_STAGE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile && ['draft', 'submit'].includes(stage))
const origin = 'http://127.0.0.1:19550'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks', id + '-submission.json')
const dir = mkdtempSync(join(tmpdir(), 'persea-appsec-voice-'))
let browser
try {
  const args = ['--autoplay-policy=no-user-gesture-required']
  if (stage === 'draft') {
    const aiff = join(dir, 'phrase.aiff'), wav = join(dir, 'phrase.wav')
    execFileSync('/usr/bin/say', ['-v', 'Milena', '-o', aiff,
      'Владелец документа Ирина. После повторного входа Ирина открывает свою учетную запись и проверяет, что документ и ее правки сохранились. Павел не видит ее черновик.'])
    execFileSync('/usr/bin/afconvert', [aiff, wav, '-f', 'WAVE', '-d', 'LEI16@48000'])
    execFileSync('.venv/bin/python', ['-c',
      'import wave,sys; p=sys.argv[1]; w=wave.open(p,"rb"); q=w.getparams(); d=w.readframes(w.getnframes()); w.close(); w=wave.open(p,"wb"); w.setparams(q); rate=q.framerate*q.nchannels*q.sampwidth; w.writeframes(bytes(int(rate*1.5))+d+bytes(rate*6)); w.close()', wav])
    args.push('--use-fake-device-for-media-stream', '--use-file-for-fake-audio-capture=' + wav + '%noloop')
  }
  browser = await chromium.launch({ channel: 'chrome', args })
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
    for (const event of ['framesent', 'framereceived']) ws.on(event, frame => {
      if (typeof frame.payload !== 'string') return
      try {
        const m = JSON.parse(frame.payload)
        frames.push({ event, type: m.type, samples: m.playedSamples, segment: m.segment,
          decision: m.decision?.status, intent: m.decision?.intent })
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
  assert(before.questionId && before.assessmentCriteria?.length === 1 &&
    before.assessmentCriteria[0].id === 'retention')
  assert(['ready', 'waiting_input'].includes(before.status))
  if (stage === 'draft') {
    assert(!before.draft?.revision && !existsSync(marker))
    await page.getByText('Голос и озвучивание').click()
    const speak = page.getByRole('button', { name: /^Озвучить фрагмент 1 ·/ })
    await speak.click()
    await page.waitForFunction(() => true)
    for (let n = 0; n < 180; n++) {
      if (frames.some(f => f.type === 'course.v2.audioEnd') &&
          frames.some(f => f.event === 'framesent' && f.type === 'course.v2.played' && f.samples > 0) &&
          !await page.getByRole('button', { name: 'Остановить озвучивание' }).isVisible()) break
      await page.waitForTimeout(1000)
    }
    assert(frames.some(f => f.type === 'course.v2.audioEnd'), 'Озвучивание не завершено')
    assert(frames.some(f => f.event === 'framesent' && f.type === 'course.v2.played' && f.samples > 0),
      'Нет подтверждения фактического воспроизведения')
    assert(!frames.some(f => f.type === 'course.v2.error'), 'Ошибка озвучивания')
    await page.getByRole('button', { name: 'Включить микрофон' }).click()
    try { await page.getByRole('button', { name: 'Добавить в форму' }).waitFor({ timeout: 90000 }) }
    catch (e) {
      console.error('Голосовой статус', await page.getByRole('region', { name: 'Голос занятия' }).getByRole('status').innerText(),
        frames.filter(f => f.type === 'course.v2.final').map(f => [f.decision, f.intent]))
      throw e
    }
    const transcript = await page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue()
    assert(/Ирин/i.test(transcript) && /документ/i.test(transcript), 'Расшифровка требует проверки')
    await page.getByRole('button', { name: 'Добавить в форму' }).click()
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/draft'))
    await page.getByRole('button', { name: 'Сохранить черновик' }).click()
    assert.equal((await response).status(), 200)
    await page.getByText('Черновик сохранён.').waitFor()
    await page.reload()
    const after = await state()
    assert.equal(after.questionId, before.questionId)
    assert(after.draft?.revision > 0 && Object.keys(after.draft.origins || {}).length)
    assert(!writes.some(p => p.endsWith('/mastery/turn')))
    console.log('Голосовой черновик восстановлен', { revision: after.draft.revision,
      playbackReports: frames.filter(f => f.type === 'course.v2.played').length,
      final: frames.filter(f => f.type === 'course.v2.final').map(f => [f.decision, f.intent]),
      origins: Object.values(after.draft.origins).map(o => o.source) })
  } else {
    assert.equal(String(before.draft?.revision), process.env.LAB_DRAFT_REVISION)
    assert(Object.keys(before.draft?.origins || {}).length)
    assert(!existsSync(marker), 'Сдача уже запрошена')
    writeFileSync(marker, JSON.stringify({ questionId: before.questionId, generation: before.generation,
      draftRevision: before.draft.revision }), { mode: 0o600, flag: 'wx' })
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/turn'))
    await page.getByRole('button', { name: 'Отправить', exact: true }).click()
    const r = await response
    assert.equal(r.status(), 200)
    assert.equal(r.request().postDataJSON().purpose, 'answer')
    assert.equal(writes.filter(p => p.endsWith('/mastery/turn')).length, 1)
    console.log('Одна голосовая работа отправлена', (await r.json()).state)
  }
} finally {
  await browser?.close()
  rmSync(dir, { recursive: true, force: true })
}
