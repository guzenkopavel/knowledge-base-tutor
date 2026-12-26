// One explicit draft or submission on a bound assessment card. Local synthetic
// speech is captured through the real browser voice path. No automatic resubmission.
import { chromium } from 'playwright'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync, writeFileSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { homedir } from 'node:os'
import assert from 'node:assert/strict'

assert.equal(process.env.LAB_ASSESSMENT_WORK_LIVE, '1', 'Use an agreed local-model slot')
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_ASSESSMENT_PROFILE
const stage = process.env.LAB_WORK_STAGE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
assert(['draft', 'submit'].includes(stage))
const origin = 'http://127.0.0.1:19550'
const dir = mkdtempSync(join(tmpdir(), 'persea-assessment-'))
let browser
try {
  const options = ['--autoplay-policy=no-user-gesture-required']
  if (stage === 'draft' && process.env.LAB_VOICE_PHRASE) {
    const aiff = join(dir, 'phrase.aiff'), wav = join(dir, 'phrase.wav')
    const rate = process.env.LAB_VOICE_RATE
    if (rate) assert(/^\d{2,3}$/.test(rate) && Number(rate) >= 80 && Number(rate) <= 250)
    execFileSync('/usr/bin/say', ['-v', 'Milena', ...(rate ? ['-r', rate] : []), '-o', aiff, process.env.LAB_VOICE_PHRASE])
    execFileSync('/usr/bin/afconvert', [aiff, wav, '-f', 'WAVE', '-d', 'LEI16@48000'])
    execFileSync('.venv/bin/python', ['-c',
      'import wave,sys; p=sys.argv[1]; w=wave.open(p); q=w.getparams(); d=w.readframes(w.getnframes()); w.close(); w=wave.open(p,"wb"); w.setparams(q); rate=q.framerate*q.nchannels*q.sampwidth; w.writeframes(bytes(int(rate*1.5))+d+bytes(rate*6)); w.close()', wav])
    options.push('--use-fake-device-for-media-stream', '--use-file-for-fake-audio-capture=' + wav + '%noloop')
  }
  browser = await chromium.launch({ channel: 'chrome', args: options })
  const context = await browser.newContext({ permissions: ['microphone'] })
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const writes = []
  page.on('request', request => {
    assert.equal(new URL(request.url()).origin, origin)
    if (request.method() === 'POST' && /\/mastery\/(draft|turn)$/.test(new URL(request.url()).pathname))
      writes.push(new URL(request.url()).pathname.split('/').at(-1))
  })
  async function state() {
    for (let n = 0; n < 15; n++) {
      const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery')
      if (r.status() === 200) return r.json()
      assert([409, 503].includes(r.status()))
      await page.waitForTimeout(1000)
    }
    throw Error('Чтение занятия требует сверки')
  }
  await page.goto(origin + '/?learning=1')
  if (['pilot-f9-import-check', 'pilot-f9-ac03', 'pilot-f6-f1-ac02', 'pilot-f6-f1-ac03',
    'pilot-f6-f1-recheck', 'pilot-transfer-f6'].includes(process.env.LAB_ACTOR)) {
    const login = await context.request.post(origin + '/lab/login/' + process.env.LAB_ACTOR,
      { headers: { Origin: origin } })
    assert.equal(login.status(), 200)
    await page.evaluate(actor => sessionStorage.setItem('labWho', actor), process.env.LAB_ACTOR)
    await page.reload()
  } else {
    await page.getByText('Проверка замысла').click()
    await page.getByRole('button', { name: profile, exact: true }).click()
  }
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  let initial = await state()
  assert(initial.questionId && initial.assessmentCriteria?.length, 'Требуется оценочная карточка с критериями')
  assert(['ready', 'waiting_input'].includes(initial.status))
  const criteria = initial.assessmentCriteria
  if (process.env.LAB_F5_VERIFIED === '1') {
    assert.equal(process.env.LAB_ACTOR, 'pilot-transfer-f6')
    assert.equal(initial.questionId, '9da69158-ac59-5576-ae08-3717d9454ef7')
    const p = initial.presentations.find(p => p.id === '061dc59c-4c62-4937-8747-e1d381792bf4')
    assert(p?.status === 'shown' && p.public.source.id === 'learning-demo:F5-graph')
    assert.deepEqual(p.public.data.t, [0, 1, 4, 6])
    assert.deepEqual(p.public.data.x, [2, 7, 7, 3])
    assert.deepEqual(criteria.map(c => c.id), ['stop'])
    assert(!initial.messages.some(m => m.role === 'teacher' &&
      /горизонтальн\w*\s+участ\w*.*(?:поко[йя]|остановк)/iu.test(m.text)), 'Возможная подсказка в сообщении')
  }
  if (stage === 'draft') {
    assert(!initial.draft?.revision, 'Черновик уже существует. Проверьте его перед изменением.')
    const answers = JSON.parse(process.env.LAB_CRITERION_ANSWERS || '{}')
    const voiceTitle = process.env.LAB_VOICE_CRITERION
    const partial = process.env.LAB_PARTIAL_VOICE_DRAFT === '1'
    if (partial) assert((process.env.LAB_VOICE_PHRASE || process.env.LAB_VOICE_RESTORE === '1') && voiceTitle,
      'Partial draft requires voice')
    assert(partial || criteria.every(c => typeof answers[c.title] === 'string' && answers[c.title].trim()),
      'Укажите ответ для каждого показанного критерия')
    if (process.env.LAB_VOICE_PHRASE || process.env.LAB_VOICE_RESTORE === '1') {
      const criterion = criteria.find(c => c.title === voiceTitle)
      assert(criterion, 'Укажите точное название критерия для диктовки')
      await page.getByText('Голос и озвучивание').click()
      const selector = page.getByLabel('Часть для диктовки')
      if (await selector.count()) await selector.selectOption('criterion:' + criterion.id)
      if (process.env.LAB_VOICE_RESTORE === '1')
        await page.getByRole('button', { name: 'Вернуть расшифровку' }).click()
      else await page.getByRole('button', { name: 'Включить микрофон' }).click()
      await page.getByRole('button', { name: 'Добавить в форму' }).waitFor({ timeout: 60000 })
      const transcript = await page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue()
      assert(transcript.trim() && process.env.LAB_VOICE_EXPECT &&
        transcript.toLocaleLowerCase().includes(process.env.LAB_VOICE_EXPECT.toLocaleLowerCase()),
        'Расшифровка требует ручной проверки')
      if (process.env.LAB_VOICE_AMBIGUOUS === '1') {
        assert(/(?:\b2\b|два)/i.test(transcript) && /(?:\b10\b|десять)/i.test(transcript) && /или/i.test(transcript),
          'Ожидалась неоднозначная расшифровка двух расстояний')
      }
      if (process.env.LAB_VOICE_SUGGEST === '1') {
        const suggestion = page.getByRole('button', { name: 'Использовать предложенное оформление' })
        await suggestion.waitFor({ timeout: 30000 })
        await suggestion.click()
        assert.notEqual(await page.getByLabel('Проверьте расшифровку', { exact: false }).inputValue(), transcript)
      }
      if (process.env.LAB_VOICE_CORRECTION) {
        // Explicit learner correction of an ambiguous transcript. The original
        // transcript remains attached to the edited draft by the voice flow.
        const field = page.getByLabel('Проверьте расшифровку', { exact: false })
        assert.notEqual(transcript, process.env.LAB_VOICE_CORRECTION)
        await field.fill(process.env.LAB_VOICE_CORRECTION)
      }
      await page.getByRole('button', { name: 'Добавить в форму' }).click()
    }
    for (const c of criteria) {
      if (c.title === voiceTitle && (process.env.LAB_VOICE_PHRASE || process.env.LAB_VOICE_RESTORE === '1')) continue
      if (partial && !answers[c.title]) continue
      const field = criteria.length > 1 ? page.getByRole('textbox', { name: c.title }).last()
        : page.getByLabel('Ваш ответ', { exact: false })
      await field.fill(answers[c.title])
    }
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/draft'))
    await page.getByRole('button', { name: 'Сохранить черновик' }).click()
    assert.equal((await response).status(), 200)
    await page.getByText('Черновик сохранён.').waitFor()
    await page.reload()
    const saved = await state()
    assert.equal(saved.questionId, initial.questionId)
    assert(saved.draft?.revision > 0)
    if (process.env.LAB_VOICE_PHRASE || process.env.LAB_VOICE_RESTORE === '1')
      assert(Object.keys(saved.draft.origins || {}).length)
    if (process.env.LAB_VOICE_SUGGEST === '1')
      assert(Object.values(saved.draft.origins || {}).some(o => o.source === 'edited_transcript'))
    if (process.env.LAB_VOICE_CORRECTION) {
      const part = 'criterion:' + criteria.find(c => c.title === voiceTitle).id
      assert.equal(saved.draft.origins[part]?.source, 'edited_transcript')
      assert(saved.draft.origins[part]?.transcriptId)
    }
    assert.deepEqual(writes, ['draft'])
    console.log('Черновик восстановлен', saved.draft.revision, 'критериев', criteria.length)
  } else {
    assert(initial.draft?.revision > 0, 'Сначала сохраните и проверьте черновик')
    assert.equal(process.env.LAB_DRAFT_REVISION, String(initial.draft.revision), 'Сверьте версию черновика')
    if (process.env.LAB_F9_AC03_VERIFIED === '1') {
      assert.equal(process.env.LAB_ACTOR, 'pilot-f9-ac03')
      assert.equal(initial.questionId, process.env.LAB_QUESTION_ID)
      const p = initial.presentations.find(p => p.public.source.id === 'learning-demo:F1-graph')
      assert(p?.status === 'shown' && p.public.mode === 'assessment')
      assert.deepEqual(p.public.data.t, [0, 2, 4, 6])
      assert.deepEqual(p.public.data.x, [0, 6, 6, 2])
      assert.equal(initial.draft.transfers.length, 1)
      assert.equal(initial.draft.transfers[0].presentationId, p.id)
      assert.equal(initial.draft.transfers[0].partId, 'criterion:stop')
      assert.equal(initial.draft.transfers[0].label, 'Интервал 2–4 с')
      const a = initial.draft.criterionAnswers
      assert.equal(a.distance, '10 м')
      assert.equal(a.velocity, '0–2 с: +3 м/с; 2–4 с: 0 м/с; 4–6 с: −2 м/с.')
      assert.equal(a['mean-speed'], '1,67 м/с')
      assert.equal(a.displacement, '+2 м')
      assert(a.justification?.includes('10/6'))
    }
    if (process.env.LAB_F9_VERIFIED === '1') {
      assert.equal(process.env.LAB_ACTOR, 'pilot-f9-import-check')
      const p = initial.presentations.find(p => p.public.source.id === 'learning-demo:F1-graph')
      assert(p?.status === 'shown' && p.public.mode === 'assessment')
      assert.deepEqual(p.public.data.t, [0, 2, 4, 6])
      assert.deepEqual(p.public.data.x, [0, 6, 6, 2])
      assert.equal(initial.draft.transfers.length, 1)
      assert.equal(initial.draft.transfers[0].presentationId, p.id)
      assert.equal(initial.draft.transfers[0].partId, 'criterion:stop')
      assert.equal(initial.draft.transfers[0].label, 'Интервал 2–4 с')
      const a = initial.draft.criterionAnswers
      assert.equal(a.distance, '10 м')
      assert.equal(a.velocity, '0–2 с: +3 м/с; 2–4 с: 0 м/с; 4–6 с: −2 м/с.')
      assert.equal(a['mean-speed'], '1,67 м/с')
      assert.equal(a.displacement, '+2 м')
      assert(a.justification?.includes('10/6'))
      assert.equal(initial.draft.origins['criterion:justification']?.source, 'edited_transcript')
    }
    if (process.env.LAB_START_RULER_VERIFIED === '1') {
      let p = initial.presentations?.find(x => x.public.source.id === 'learning-demo:start-ruler')
      assert(p && p.public.mode === 'assessment')
      const panel = page.locator('[data-visible-part="ruler"]')
      await panel.waitFor()
      await panel.evaluate(el => el.scrollIntoView({ block: 'center' }))
      for (let n = 0; n < 90 && p.status !== 'shown'; n++) {
        await page.waitForTimeout(1000)
        initial = await state()
        p = initial.presentations?.find(x => x.public.source.id === 'learning-demo:start-ruler')
        assert(p)
      }
      assert(p && p.status === 'shown' && p.public.mode === 'assessment')
      assert.deepEqual(p.public.data.t, [0, 1, 2, 3])
      assert.deepEqual(p.public.data.x, [1, 3, 3, 4])
      assert.equal(initial.draft.criterionAnswers.stop, 'С 1 до 2 с')
      assert.equal(initial.draft.criterionAnswers.distance, '3 м')
    }
    if (process.env.LAB_JOURNEY_VERIFIED === '1') {
      const p = initial.presentations?.find(x => x.public.source.id === 'learning-demo:pilot-f1-assess')
      assert(p && p.status === 'shown' && p.public.mode === 'assessment')
      assert.deepEqual(p.public.data.t, [0, 2, 4, 6])
      assert.deepEqual(p.public.data.x, [0, 6, 6, 2])
      assert.equal(initial.draft.transfers.length, 1)
      assert.equal(initial.draft.transfers[0].presentationId, p.id)
      assert.equal(initial.draft.transfers[0].partId, 'criterion:stop')
      assert.equal(initial.draft.transfers[0].label, 'Интервал 2–4 с')
      assert.equal(initial.draft.criterionAnswers.distance, '10 м')
      assert.equal(initial.draft.origins['criterion:distance']?.source, 'edited_transcript')
    }
    const markerRoot = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
    const marker = join(markerRoot, id + (process.env.LAB_F4_VERIFIED === '1' ? '-f4-submission'
      : process.env.LAB_F5_VERIFIED === '1' ? '-f5-submission'
      : process.env.LAB_AC02_VERIFIED === '1' ? '-ac02-submission'
      : process.env.LAB_F2_VERIFIED === '1' ? '-f2-submission'
      : process.env.LAB_JOURNEY_VERIFIED === '1' ? '-journey-submission' : '-submission') + '.json')
    if (process.env.LAB_AC02_VERIFIED === '1') {
      assert.equal(process.env.LAB_ACTOR, 'pilot-f6-f1-ac02')
      assert.equal(initial.questionId, 'fad93ac0-b3ef-571b-8ffb-0c9b6f236e8c')
      const p = initial.presentations.find(p => p.id === '426a960b-43dc-4494-82a1-65e1fd531575')
      assert(p?.status === 'shown' && p.public.mode === 'assessment')
      assert.deepEqual(p.public.data.t, [0, 2, 4, 6])
      assert.deepEqual(p.public.data.x, [0, 6, 6, 2])
      assert.equal(initial.draft.transfers.length, 1)
      assert.equal(initial.draft.transfers[0].presentationId, p.id)
      assert.equal(initial.draft.transfers[0].partId, 'criterion:stop')
      assert.equal(initial.draft.transfers[0].label, 'Интервал 2–4 с')
      assert.equal(initial.draft.criterionAnswers.distance, '2 м')
      assert.equal(initial.draft.origins['criterion:distance']?.source, 'edited_transcript')
      assert(initial.draft.origins['criterion:distance']?.transcriptId)
    }
    if (process.env.LAB_F5_VERIFIED === '1') assert.equal(initial.draft.text, '1–4 с')
    if (process.env.LAB_F4_VERIFIED === '1') {
      assert.equal(process.env.LAB_ACTOR, 'pilot-transfer-f6')
      assert.equal(initial.questionId, 'f7346a78-1e70-5910-9931-23ecca9e289f')
      const p = initial.presentations.find(p => p.public.source.id === 'learning-demo:F4-graph')
      assert(p?.status === 'shown' && p.public.mode === 'assessment')
      assert.deepEqual(p.public.data.t, [0, 2, 3, 5])
      assert.deepEqual(p.public.data.x, [6, 2, 2, 9])
      assert.equal(initial.draft.transfers.length, 1)
      assert.equal(initial.draft.transfers[0].presentationId, p.id)
      assert.equal(initial.draft.transfers[0].partId, 'criterion:stop')
      assert.equal(initial.draft.transfers[0].label, 'Интервал 2–3 с')
      assert.equal(initial.draft.criterionAnswers.distance, '11 м')
      assert.equal(initial.draft.criterionAnswers['mean-speed'], '2,2 м/с')
      assert.equal(initial.draft.criterionAnswers.displacement, '+3 м')
    }
    if (process.env.LAB_F2_VERIFIED === '1') {
      const work = JSON.parse(readFileSync(join(markerRoot, id + '-f2-work.json'), 'utf8'))
      const p = initial.presentations.find(p => p.id === work.presentationId)
      assert.equal(initial.questionId, work.questionId)
      assert(p && p.status === 'shown' && p.public.source.id === 'learning-demo:F2-ruler' && p.public.mode === 'assessment')
      assert.deepEqual(p.public.data.t, [0, 1, 3, 5]); assert.deepEqual(p.public.data.x, [5, 2, 2, 6])
      assert.equal(initial.draft.transfers.length, 1)
      assert.equal(initial.draft.transfers[0].presentationId, p.id)
      assert.equal(initial.draft.transfers[0].partId, 'criterion:stop')
      assert.equal(initial.draft.transfers[0].label, 'Интервал 1–3 с')
      assert.equal(initial.draft.criterionAnswers.distance, '7 м')
    }
    if (process.env.LAB_JOURNEY_VERIFIED === '1') {
      const previous = JSON.parse(readFileSync(join(markerRoot, id + '-submission.json'), 'utf8'))
      assert.notEqual(previous.questionId, initial.questionId, 'Это уже отправленная карточка')
    }
    assert(!existsSync(marker), 'Сдача уже запрошена. Проверьте её результат без повторной отправки.')
    if (process.env.LAB_MOTION_VERIFIED === '1') {
      assert.equal(initial.generation, 2)
      assert.equal(initial.draft.criterionAnswers.stop, '1–2 с')
      assert.equal(initial.draft.criterionAnswers.distance, '3 м')
      assert.equal(initial.draft.origins['criterion:stop']?.source, 'edited_transcript')
    }
    writeFileSync(marker, JSON.stringify({ questionId: initial.questionId,
      generation: initial.generation, draftRevision: initial.draft.revision }), { mode: 0o600, flag: 'wx' })
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/turn'))
    await page.getByRole('button', { name: 'Отправить', exact: true }).click()
    const result = await response
    assert.equal(result.status(), 200)
    assert.equal(result.request().postDataJSON().purpose, 'answer')
    assert.deepEqual(writes, ['turn'])
    console.log('Одна сдача принята', (await result.json()).state, 'версия черновика', initial.draft.revision)
  }
} finally {
  await browser?.close()
  rmSync(dir, { recursive: true, force: true })
}
