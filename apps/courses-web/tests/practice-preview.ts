/** S1–S8 against consumer fixtures. Browser input, worklet, rendering and playback run in Chrome. */
import { chromium } from 'playwright'
import { preview } from 'vite'
import assert from 'node:assert/strict'
import view from '../../../packages/courses-contracts/examples/enrollment.json'
import result from '../../../packages/courses-contracts/examples/confirmed.json'
import { courseControl } from '@voice/voice-protocol/course-v1'
import type { Lesson } from '../src/lesson-api'
const server = await preview({ preview: { host: '127.0.0.1', port: 18572, strictPort: true } })
const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL,
  args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'],
})
try {
  const page = await browser.newPage({ viewport: { width: 1200, height: 900 } })
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.name))
  page.setDefaultTimeout(40000)
  const state: Lesson = {
    lessonId: 'ls1',
    mode: 'review',
    modeRev: 2,
    generation: 1,
    role: 'Бариста',
    scopeRev: 'r1',
    scope: 'role',
    conversation: false,
    sceneId: 's1',
    scenes: [
      { sceneId: 's1', role: 'Кафе' },
      { sceneId: 's2', role: 'Гостиница' },
    ],
    agentId: 'tutor',
    agents: ['tutor', 'mentor'],
    capabilities: { voice: true, memory: true },
    memoryEnabled: true,
    memoryState: 'ready',
    pendingOp: null,
    acceptedText: null,
  }
  let live = true
  let active = true,
    accepted = 0,
    sequence = 0,
    review = 0,
    shown = 0,
    played = 0
  let deliver: (data: object) => void
  let early = () => {}
  let final = (text: string, intent = 'answer') => {}
  let current: string
  await page.routeWebSocket('ws://127.0.0.1:18562/course.v1', (ws) => {
    deliver = (data) => ws.send(JSON.stringify(data))
    let start = false
    ws.onMessage((data) => {
      if (typeof data !== 'string') {
        assert.equal(data.length, 960)
        if (start) {
          start = false
          current = 't' + ++sequence
          deliver({ type: 'course.v1.start', turnId: current })
          early = () =>
            deliver({ type: 'course.v1.partial', turnId: current, inputRev: 1, text: 'Can I have one…' })
          final = (text, intent = 'answer') =>
            deliver({
              type: 'course.v1.final',
              turnId: current,
              inputRev: 2,
              text,
              decision: { status: 'review', intent },
            })
        }
        return
      }
      const control = courseControl.parse(JSON.parse(data))
      switch (control.type) {
        case 'course.v1.open':
          deliver({ type: 'course.v1.ready', callId: control.callId })
          break
        case 'course.v1.mute':
          start = !control.muted
          break
        case 'course.v1.speak':
          deliver({
            type: 'course.v1.audio',
            deliveryId: control.deliveryId,
            playbackId: 'p1',
            segment: 0,
            pcm: Buffer.alloc(4800).toString('base64'),
            sampleRate: 24000,
          })
          deliver({ type: 'course.v1.audioEnd', playbackId: 'p1' })
          break
        case 'course.v1.played':
          played += control.playedSamples
          break
      }
    })
  })
  await page.route('**/v1/courses/**', async (route) => {
    const req = route.request()
    const path = new URL(req.url()).pathname.split('/').pop()
    const json = (json: unknown, status = 200) => route.fulfill({ json, status })
    const data = req.postDataJSON()
    if (path === 'session') return json({ sessionId: 'sample', csrf: 'test' })
    if (path === 'catalog')
      return json({
        version: 1,
        courses: [
          {
            course: view.course,
            title: 'Английский A1',
            edition: '1',
            editionId: 'ed-1',
            enrollmentId: 'e-1',
          },
        ],
      })
    if (path === 'progress')
      return json({
        goals: [],
        attempts: active
          ? []
          : [
              {
                attemptId: 'a-1',
                revision: 1,
                answer: 'Tea',
                state: 'confirmed',
                activity: 'cafe.order',
                result: result.result,
              },
            ],
      })
    if (path === 'e-1')
      return json(
        active ? view : { ...view, current: null, feedback: result.result, allowedActions: ['next'] },
      )
    if (path === 'live-capabilities') return live
      ? json({ protocols: ['course.v1','course.v2'], feedback:true, wait:true, autoSpeak:true })
      : json({code:'unavailable'},404)
    if (path === 'lesson') return json(state)
    if (path === 'mode') {
      assert.equal(req.method(), 'PUT')
      assert.equal(req.headers()['if-match'], '"' + state.modeRev + '"')
      state.mode = data.mode
      return json({ mode: state.mode, modeRev: ++state.modeRev })
    }
    if (path === 'calls')
      return json({
        url: 'ws://127.0.0.1:18562/course.v1',
        ticket: 'fixture',
        callId: 'c1',
        expiresAt: '2099-01-01T00:00:00Z',
      })
    if (path === 'settings') {
      Object.assign(state, data)
      if (data.scene === 'new') {
        state.sceneId = 's3'
        state.scenes?.push({ sceneId: 's3', role: 'Гостиница' })
      }
      if (data.scene === 'resume') state.sceneId = 's2'
      if (data.sceneId) assert(data.scope === 'role' && data.conversation)
      state.scopeRev += 'x'
      return json(state)
    }
    if (path === 'messages') {
      assert.equal(data.scopeRev, state.scopeRev)
      return json({
        messageId: 'm1',
        text: 'Договорились',
        contentRev: 1,
        digest: 'dg',
        memoryState: 'pending',
      })
    }
    if (path === 'shown') {
      shown++
      return json({ status: 'shown' })
    }
    if (path === 'resolve') {
      if (data.decision === 'discard') return json({ status: 'discarded' })
      assert.equal(data.edited, true)
      assert.equal(data.text, 'Can I have two towels, please?')
      accepted++
      return json(result)
    }
    if (path === 'reviews') {
      review++
      return json(result)
    }
    throw new Error('Unexpected endpoint ' + path)
  })
  const click = (name: string) => page.getByRole('button', { name, exact: true }).click()
  const begin = async () => {
    await click('Говорить')
    await page.getByText('Слушаю…', { exact: true }).waitFor()
  }
  const field = page.getByLabel('Ваш ответ')
  const waitDraft = async (text: string) =>
    page.waitForFunction((t) => document.querySelector('textarea')?.value === t, text)
  await page.goto('http://127.0.0.1:18572')
  await page.getByText('Английский A1').click()
  await page.getByText('Микрофон выключен').waitFor()
  const snap = async (name: string) => {
    if (process.env.COURSES_PREVIEW_DIR)
      await page.screenshot({ path: process.env.COURSES_PREVIEW_DIR + '/' + name + '.png', fullPage: true })
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  }
  await snap('practice')
  await page.setViewportSize({ width: 360, height: 740 })
  await snap('practice-mobile')
  const toggle = page.getByTestId('auto-speak')
  const pressed = async (name: string) =>
    page.getByRole('button', {name, pressed:true, exact:true}).waitFor()
  await toggle.waitFor()
  assert.equal(await toggle.getAttribute('aria-pressed'), 'false')
  await toggle.click()
  await pressed('Ответы вслух')
  await click('Автоматически')
  await pressed('Автоматически')
  await pressed('Ответы вслух')
  await toggle.click()
  assert.equal(await toggle.getAttribute('aria-pressed'), 'false')
  await pressed('Автоматически')
  await click('С проверкой')
  await pressed('С проверкой')
  await field.fill('draft')
  await toggle.click()
  await page.getByText('Микрофон выключен').waitFor()
  assert.equal(accepted, 0)
  live = false
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await toggle.waitFor({state:'detached'})
  assert.equal(await field.inputValue(), 'draft')
  await click('Отменить')
  await click('Озвучить')
  await page.getByText('Остановить', { exact: true }).waitFor()
  await page.getByText('Озвучить', { exact: true }).waitFor()
  assert.equal(played, 2400)
  await begin()
  final('Can I have one towel?')
  await waitDraft('Can I have one towel?')
  await click('Автоматически')
  await field.fill('Can I have two towels, please?')
  final('late')
  await click('Отправить')
  await page.waitForFunction(() => document.querySelector('textarea')?.value === '')
  assert.equal(accepted, 1)
  await begin()
  early()
  await page.getByText('Can I have one…').waitFor()
  await click('С проверкой')
  final('one sorry two', 'clarify')
  await waitDraft('one sorry two')
  await click('Отменить')
  assert.equal(accepted, 1)
  await begin()
  final('Как сказать полотенце?', 'explain')
  await waitDraft('Как сказать полотенце?')
  await click('Отменить')
  await begin()
  final('What would you like?', 'ignore')
  await page.getByText('Повторите фразу').waitFor()
  assert.equal(await field.inputValue(), '')
  assert.equal(accepted, 1)
  await begin()
  final('background', 'ignore')
  await page.getByText('Повторите фразу').waitFor()
  assert.equal(await field.inputValue(), '')
  await click('Лично')
  await page.getByLabel('Личное сообщение').fill('Я играю на альте')
  const shownResponse = page.waitForResponse((r) => r.url().endsWith('/shown'))
  await click('Отправить')
  await page.getByText('Договорились').scrollIntoViewIfNeeded()
  await shownResponse
  assert.equal(shown, 1)
  const original = await page.locator('#prompt').innerText()
  await page.getByText('Настройки', { exact: true }).click()
  await click('Новая сцена')
  await page.getByText('Сейчас в разговоре · Гостиница · 3').waitFor()
  assert.equal(await page.locator('.dialogue').count(), 0)
  await page.getByLabel('Сохранённая сцена').selectOption('s1')
  await page.getByText('Сейчас в разговоре · Кафе · 1').waitFor()
  await click('Задание')
  await page.getByRole('button', { name: 'Задание', pressed: true }).waitFor()
  assert.equal(state.sceneId, 's2')
  assert.equal(await page.locator('#prompt').innerText(), original)
  await click('Автоматически')
  await page.getByRole('button', { name: 'Автоматически', pressed: true }).waitFor()
  state.memoryState = 'unavailable'
  await page.reload()
  await page.getByText('Память недоступна').waitFor()
  await page.getByText('Микрофон выключен').waitFor()
  await page.getByRole('button', { name: 'Автоматически', pressed: true }).waitFor()
  await begin()
  final('can I have one towel sorry two towels please', 'clarify')
  await waitDraft('can I have one towel sorry two towels please')
  assert.equal(accepted, 1)
  await click('Отменить')
  await begin()
  deliver!({
    type: 'course.v1.final',
    turnId: current!,
    inputRev: 2,
    text: 'Tea',
    decision: { status: 'stale' },
  })
  await page.getByText('Занятие изменилось.', { exact: false }).waitFor()
  assert.equal(accepted, 1)
  await begin()
  state.acceptedText = 'Tea'
  active = false
  deliver!({
    type: 'course.v1.final',
    turnId: current!,
    inputRev: 2,
    text: 'Tea',
    decision: { status: 'accepted', operationId: 'op1' },
  })
  await page.getByText('Принятый ответ', { exact: false }).waitFor()
  await click('С проверкой')
  await page.getByRole('button', { name: 'С проверкой', pressed: true }).waitFor()
  await page.reload()
  await page.getByText('Микрофон выключен').waitFor()
  assert.equal(state.mode, 'review')
  await page.locator('aside summary').click()
  await page.getByLabel('Что распознано неверно?').fill('Ошибка распознавания')
  await click('Запросить пересмотр')
  await page.waitForLoadState('networkidle')
  assert.equal(review, 1)
  assert.equal(accepted, 1)
  assert.deepEqual(errors, [])
  console.log('Practice browser fixture checks passed')
} finally {
  await browser.close()
  await server.close()
}
