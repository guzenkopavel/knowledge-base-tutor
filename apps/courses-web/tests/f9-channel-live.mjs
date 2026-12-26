// AC-68: one explicit diagnostic, disconnect before delivery, then reopen.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, mkdirSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_F9_CHANNEL_LIVE, '1')
const stage = process.env.LAB_F9_CHANNEL_STAGE
assert(['request', 'reopen', 'tts'].includes(stage))
const id = process.env.LAB_F9_ENROLLMENT
assert(/^[0-9a-f-]{36}$/.test(id || ''))
const origin = 'http://127.0.0.1:19550'
const dir = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks')
mkdirSync(dir, { recursive: true, mode: 0o700 })
const marker = join(dir, 'f9-channel-' + id + '.json')
const browser = await chromium.launch({ channel: 'chrome' })
const context = await browser.newContext({ viewport: { width: 1280, height: 900 } })
context.setDefaultTimeout(240000)
const page = await context.newPage()
const turns = []
const observed = new Set()
const voiceEvents = []
page.on('websocket', socket => {
  for (const [event, direction] of [['framereceived', 'in'], ['framesent', 'out']])
    socket.on(event, frame => {
      try {
        const value = JSON.parse(String(frame.payload))
        if (value.type?.startsWith('course.v2.')) {
          voiceEvents.push(direction + ':' + value.type)
          if (value.type === 'course.v2.error' && ['tts', 'unavailable', 'stale'].includes(value.code))
            voiceEvents.push('error:' + value.code)
        }
      } catch { /* PCM frames are not logged */ }
    })
})
page.on('request', r => {
  assert.equal(new URL(r.url()).origin, origin)
  if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn'))
    turns.push(r.postDataJSON()?.purpose)
})
page.on('response', response => {
  const r = response.request()
  if (response.status() === 200 && r.method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/presentations/observe'))
    for (const part of r.postDataJSON()?.receipt?.parts || []) observed.add(part)
})
try {
  const login = await context.request.post(origin + '/lab/login/pilot-f9-import-check',
    { headers: { Origin: origin }, timeout: 240000 })
  assert.equal(login.status(), 200)
  const read = async () => {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery',
      { timeout: 240000 })
    assert.equal(r.status(), 200)
    return r.json()
  }
  const before = await read()
  if (stage === 'request') {
    assert(!existsSync(marker), 'Diagnostic already attempted. Reopen only.')
    assert(before.canStartDiagnostic && !before.questionId && !before.presentations?.length)
  } else {
    assert(existsSync(marker), 'No original diagnostic marker')
    assert.equal(before.lastAction?.purpose, 'diagnostic')
    assert.equal(before.lastAction?.status, 'confirmed', 'Wait for the original action')
    assert(before.questionId || before.presentations?.length, 'No bound object to reopen')
    console.log('До открытия', JSON.stringify({ version: before.version,
      questionId: before.questionId, presentations: before.presentations?.map(p => ({
        id: p.id, status: p.status, shownParts: p.shownParts })) }))
  }
  await page.goto(origin + '/?learning=1')
  await page.evaluate(() => sessionStorage.setItem('labWho', 'pilot-f9-import-check'))
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  await page.locator('article.lc-mastery').waitFor()
  if (stage === 'request') {
    const button = page.getByRole('button', { name: 'Начать диагностику' })
    await button.waitFor()
    writeFileSync(marker, JSON.stringify({ id, version: before.version }),
      { flag: 'wx', mode: 0o600 })
    const accepted = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/turn'), { timeout: 240000 })
    await button.click()
    const response = await accepted
    assert.equal(response.status(), 200)
    const receipt = await response.json()
    assert(['queued', 'confirmed'].includes(receipt.state))
    assert.deepEqual(turns, ['diagnostic'])
    await context.close()
    console.log('Диагностика принята; канал закрыт', receipt.state)
  } else {
    await page.getByRole('region', { name: 'Представление преподавателя' }).waitFor()
    const required = before.presentations.flatMap(p => p.requiredParts)
    for (const part of required) {
      const panel = page.locator('[data-visible-part="' + part + '"]')
      await panel.waitFor()
      await panel.scrollIntoViewIfNeeded()
      const already = before.presentations.some(p => p.shownParts.includes(part))
      for (let n = 0; n < 240 && !already && !observed.has(part); n++)
        await page.waitForTimeout(1000)
      assert(already || observed.has(part), 'No confirmed visible receipt for ' + part)
    }
    await page.getByRole('button', { name: 'Сохранить черновик' }).waitFor()
    const after = await read()
    if (before.questionId) assert.equal(after.questionId, before.questionId, 'Question changed during recovery')
    assert(after.questionId, 'Question is still withheld')
    assert.deepEqual(after.presentations?.map(p => p.id), before.presentations?.map(p => p.id))
    console.log('После открытия', JSON.stringify({ questionId: after.questionId,
      criteria: after.assessmentCriteria?.map(c => ({ title: c.title, unit: c.unit })),
      form: await page.locator('form').first().innerText(),
      presentations: after.presentations?.map(p => ({ id: p.id, status: p.status,
        source: p.public.source, shownParts: p.shownParts })),
      delivery: after.delivery?.filter(d => d.kind === 'shown').length }))
    assert.deepEqual(turns, [])
    if (stage === 'tts') {
      assert(after.speeches?.length, 'No authorized speech fragment')
      if (process.env.LAB_F9_TTS_RETRY === '1') assert(existsSync(marker + '.tts'), 'No prior attempt')
      if (process.env.LAB_F9_TTS_DEADLINE_CHECK === '1')
        assert(existsSync(marker + '.tts-retry'), 'No prior failed attempt')
      const ttsMarker = marker + (process.env.LAB_F9_TTS_DEADLINE_CHECK === '1' ? '.tts-deadline'
        : process.env.LAB_F9_TTS_RETRY === '1' ? '.tts-retry' : '.tts')
      writeFileSync(ttsMarker, JSON.stringify({ id, deliveryId: after.speeches[0].deliveryId }),
        { flag: 'wx', mode: 0o600 })
      await page.getByText('Голос и озвучивание').click()
      await page.getByRole('button', { name: /Озвучить фрагмент 1/ }).click()
      for (let n = 0; n < 600; n++) {
        if (voiceEvents.includes('in:course.v2.error'))
          throw Error('Voice output failed: ' + voiceEvents.filter(e => e.startsWith('error:')).join(','))
        if (voiceEvents.includes('in:course.v2.audioEnd') &&
            voiceEvents.includes('out:course.v2.played') &&
            await page.getByRole('button', { name: 'Остановить озвучивание' }).count() === 0) break
        await page.waitForTimeout(1000)
      }
      assert(voiceEvents.includes('in:course.v2.audioEnd') && voiceEvents.includes('out:course.v2.played'),
        'No actual playback receipt')
      console.log('Озвучивание', JSON.stringify({ audioEnd: true, played: true }))
    }
    console.log('Открыт исходный объект без нового запроса')
  }
} finally {
  await context.close()
  await browser.close()
}
