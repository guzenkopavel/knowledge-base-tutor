// Manually mark the issued ruler interval and add a real browser dictation.
// Saves work only. Submission is a separate explicit action.
import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync, readFileSync } from 'node:fs'
import { tmpdir, homedir } from 'node:os'
import { join } from 'node:path'
import assert from 'node:assert/strict'

assert.equal(process.env.LAB_JOURNEY_WORK_LIVE, '1')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const ac02 = process.env.LAB_JOURNEY_AC02 === '1'
const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
  id + (ac02 ? '-ac02-work.json' : '-journey-work.json'))
const resume = process.env.LAB_JOURNEY_RESUME === '1'
const dir = mkdtempSync(join(tmpdir(), 'persea-journey-'))
let browser
try {
  const aiff = join(dir, 'phrase.aiff'), wav = join(dir, 'phrase.wav')
  execFileSync('/usr/bin/say', ['-v', 'Milena', '-r', '120', '-o', aiff,
    ac02 ? 'Два метра или десять метров' : 'Весь путь составил десять метров'])
  execFileSync('/usr/bin/afconvert', [aiff, wav, '-f', 'WAVE', '-d', 'LEI16@48000'])
  execFileSync('.venv/bin/python', ['-c',
    'import wave,sys; p=sys.argv[1]; w=wave.open(p); q=w.getparams(); d=w.readframes(w.getnframes()); w.close(); w=wave.open(p,"wb"); w.setparams(q); rate=q.framerate*q.nchannels*q.sampwidth; w.writeframes(bytes(int(rate*1.5))+d+bytes(rate*6)); w.close()', wav])
  browser = await chromium.launch({ channel: 'chrome', args: [
    '--autoplay-policy=no-user-gesture-required', '--use-fake-device-for-media-stream',
    '--use-file-for-fake-audio-capture=' + wav + '%noloop',
  ] })
  const context = await browser.newContext({ permissions: ['microphone'], viewport: { width: 1100, height: 850 } })
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  const voiceFrames = []
  page.on('websocket', ws => {
    ws.on('framereceived', frame => {
      if (typeof frame.payload !== 'string') return
      try {
        const event = JSON.parse(frame.payload)
        if (event.type === 'course.v2.final') voiceFrames.push({ status: event.decision?.status,
          intent: event.decision?.intent, author: event.author })
      } catch { /* PCM */ }
    })
  })
  page.on('request', r => {
    if (r.method() === 'POST' && /\/mastery\/(draft|turn)$/.test(new URL(r.url()).pathname))
      writes.push(new URL(r.url()).pathname.split('/').at(-1))
  })
  async function read() {
    const r = await context.request.get('http://127.0.0.1:19550/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
    assert.equal(r.status(), 200)
    return r.json()
  }
  await page.goto('http://127.0.0.1:19550/?learning=1')
  if (ac02) {
    const login = await context.request.post('http://127.0.0.1:19550/lab/login/pilot-f6-f1-ac02',
      { headers: { Origin: 'http://127.0.0.1:19550' } })
    assert.equal(login.status(), 200)
    await page.evaluate(() => sessionStorage.setItem('labWho', 'pilot-f6-f1-ac02'))
    await page.reload()
  } else {
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: profile, exact: true }).click()
  }
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto('http://127.0.0.1:19550/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  let v = await read()
  const p = v.presentations.find(x => x.public.source.id === 'learning-demo:pilot-f1-assess')
  assert(v.questionId && p?.public.mode === 'assessment')
  assert(resume ? (!v.draft?.revision || v.draft?.transfers?.length === 1) : !v.draft?.revision)
  assert.deepEqual(p.public.data.t, [0, 2, 4, 6])
  assert.deepEqual(p.public.data.x, [0, 6, 6, 2])
  assert.deepEqual(v.assessmentCriteria.map(c => c.id).sort(), ['distance', 'stop'])
  if (resume) {
    const expected = JSON.parse(readFileSync(marker, 'utf8'))
    assert.equal(v.questionId, expected.questionId)
    assert.equal(p.id, expected.presentationId)
  } else writeFileSync(marker, JSON.stringify({ questionId: v.questionId, presentationId: p.id, version: v.version }),
    { mode: 0o600, flag: 'wx' })
  if (!resume) {
    const ruler = page.locator('[data-visible-part="ruler"]')
    await ruler.waitFor()
    await ruler.evaluate(el => el.scrollIntoView({ block: 'center' }))
    for (let n = 0; n < 90 && v.presentations[0].status !== 'shown'; n++) {
      await page.waitForTimeout(1000); v = await read()
    }
  }
  assert.equal(v.presentations.find(x => x.id === p.id).status, 'shown')
  if (!resume) {
    if (v.presentations[0].control.controller === 'teacher')
      await page.getByRole('button', { name: 'Взять управление' }).click()
    await page.getByLabel('Начало, с').fill('2')
    await page.getByLabel('Конец, с').fill('4')
    await page.getByRole('button', { name: 'Отметить интервал' }).click()
  }
  v = await read()
  assert.deepEqual(v.presentations.find(x => x.id === p.id).control.selection.interval, [2, 4])
  const needsTransfer = !v.draft?.transfers?.length
  if (needsTransfer) {
    // The selected interval must actually be visible and acknowledged before
    // the transfer button becomes available.
    const selected = page.locator('[data-visible-part="selection:ruler"]')
    await selected.waitFor()
    await selected.evaluate(el => el.scrollIntoView({ block: 'center' }))
    await page.getByLabel('Часть работы').selectOption('criterion:stop')
    const transferButton = page.getByRole('button', { name: 'Добавить выбранное в черновик' })
    await transferButton.waitFor()
    await page.waitForFunction(() => [...document.querySelectorAll('button')].some(
      b => b.textContent === 'Добавить выбранное в черновик' && !b.disabled))
    const transfer = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/draft'))
    await transferButton.click()
    assert.equal((await transfer).status(), 200)
    for (let n = 0; n < 60; n++) {
      v = await read()
      if (v.draft?.transfers?.length) break
      await page.waitForTimeout(1000)
    }
  }
  assert.deepEqual(v.presentations.find(x => x.id === p.id).control.selection.interval, [2, 4])
  assert.equal(v.draft.transfers[0].partId, 'criterion:stop')
  assert.equal(v.draft.transfers[0].presentationId, p.id)
  await page.getByText('Голос и озвучивание').click()
  await page.getByLabel('Часть для диктовки').selectOption('criterion:distance')
  if (process.env.LAB_JOURNEY_VOICE_RESTORE === '1')
    await page.getByRole('button', { name: 'Вернуть расшифровку' }).click()
  else await page.getByRole('button', { name: 'Включить микрофон' }).click()
  try { await page.getByRole('button', { name: 'Добавить в форму' }).waitFor({ timeout: 90000 }) }
  catch (e) {
    console.error('Голосовой статус', await page.getByRole('region', { name: 'Голос занятия' })
      .getByRole('status').innerText(), JSON.stringify(voiceFrames))
    throw e
  }
  const transcript = await page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue()
  if (ac02) console.log('Расшифровка получена', { length: transcript.length })
  else console.log('Расшифровка пути', JSON.stringify(transcript))
  if (process.env.LAB_JOURNEY_VOICE_CONFIRM === '1') {
  if (process.env.LAB_JOURNEY_VOICE_EDIT === '1') {
    if (ac02) {
      assert(/(?:\b2\b|два)/iu.test(transcript) && /(?:\b10\b|десять)/iu.test(transcript) &&
        /или/iu.test(transcript), 'Ожидалась неоднозначная расшифровка')
      await page.getByLabel('Проверьте расшифровку', { exact: false }).fill('2 м')
    } else {
      assert.equal(transcript.trim(), 'Весь путь составил 10 метров.')
      await page.getByLabel('Проверьте расшифровку', { exact: false }).fill('10 м')
    }
  } else assert(/^10\s*(м|метр(ов|а)?)[.!]?$/iu.test(transcript.trim()), 'Требуется числовая форма для разбора')
  await page.getByRole('button', { name: 'Добавить в форму' }).click()
  const saved = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/draft'))
  await page.getByRole('button', { name: 'Сохранить черновик' }).click()
  assert.equal((await saved).status(), 200)
  await page.getByText('Черновик сохранён.').waitFor()
  await page.reload()
  v = await read()
  assert.equal(v.questionId, JSON.parse((await import('node:fs')).readFileSync(marker, 'utf8')).questionId)
  assert.equal(v.draft.transfers[0].partId, 'criterion:stop')
  assert.equal(v.draft.transfers[0].presentationId, p.id)
  assert.equal(v.draft.origins['criterion:distance']?.source,
    process.env.LAB_JOURNEY_VOICE_EDIT === '1' ? 'edited_transcript' : 'voice_transcript')
  assert.deepEqual(writes, needsTransfer ? ['draft', 'draft'] : ['draft'])
  console.log('Черновик journey сохранён', { revision: v.draft.revision, interval: [2, 4],
    voice: v.draft.origins['criterion:distance'].source })
  }
} finally {
  await browser?.close()
  rmSync(dir, { recursive: true, force: true })
}
