// Exercise only the already issued F1 training presentation. No tutor turns.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
assert.equal(process.env.LAB_AC59_LIVE, '1')
const origin = 'http://127.0.0.1:19550'
const id = process.env.LAB_ENROLLMENT_ID, profile = process.env.LAB_PROFILE
assert(id && /^[0-9a-f-]{36}$/.test(id) && profile)
const browser = await chromium.launch({ channel: 'chrome' })
try {
  const context = await browser.newContext({ viewport: { width: 1100, height: 850 } })
  const page = await context.newPage()
  page.setDefaultTimeout(120000)
  const turns = []
  page.on('request', r => {
    if (r.method() === 'POST' && new URL(r.url()).pathname.endsWith('/mastery/turn')) turns.push(r.url())
  })
  async function read() {
    const r = await context.request.get(origin + '/v2/courses/enrollments/' + id + '/mastery', { timeout: 120000 })
    assert.equal(r.status(), 200)
    return r.json()
  }
  async function control(action) {
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      new URL(r.url()).pathname.endsWith('/mastery/presentations/control'), { timeout: 120000 })
    await action()
    const r = await response
    assert.equal(r.status(), 200, 'Управление отклонено')
    assert.equal((await r.json()).state, 'confirmed')
  }
  async function seek(t) {
    const range = page.locator('input[type="range"]').first()
    await control(async () => {
      await range.fill(String(t))
      await range.dispatchEvent('keyup', { key: 'ArrowRight' })
    })
  }
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  await page.goto(origin + '/?learning=1&enrollment=' + id)
  const initial = await read()
  const p = initial.presentations.find(x => x.public.source.id === 'learning-demo:F1-ruler')
  assert(p && p.public.mode === 'training' && p.status === 'shown')
  assert.deepEqual(p.public.data.t, [0, 2, 4, 6])
  assert.deepEqual(p.public.data.x, [0, 6, 6, 2])
  assert(['ruler', 'position', 'distance'].every(x => p.requiredParts.includes(x)))
  const take = page.getByRole('button', { name: 'Взять управление' })
  if (p.control.controller === 'teacher') await control(() => take.click())
  await seek(0)
  await control(() => page.getByRole('button', { name: 'Проверить возможности устройства' }).click())
  await control(() => page.getByLabel('Скорость').selectOption('0.5'))
  // Measure within the rendered page. Network and driver latency must not
  // become part of the learner's six-second playback interval.
  await page.evaluate(() => {
    const button = () => [...document.querySelectorAll('button')].find(b => b.textContent === 'Пауза')
    const sample = () => ({ now: performance.now(),
      time: Number(document.querySelector('input[type="range"]').value) })
    const observer = new MutationObserver(() => {
      const pause = button()
      if (!pause) return
      observer.disconnect()
      window.ac59Sample = { start: sample() }
      setTimeout(() => {
        window.ac59Sample.end = sample()
        pause.click()
      }, 6000)
    })
    observer.observe(document.body, { subtree: true, childList: true, characterData: true })
  })
  const pauseResponse = page.waitForResponse(r => r.request().method() === 'POST' &&
    new URL(r.url()).pathname.endsWith('/mastery/presentations/control') &&
    r.request().postDataJSON()?.control?.type === 'pause', { timeout: 120000 })
  await control(() => page.getByRole('button', { name: 'Воспроизвести' }).click())
  const pauseResult = await pauseResponse
  assert.equal(pauseResult.status(), 200, 'Пауза отклонена')
  const { start: visibleStart, end: visibleEnd } = await page.evaluate(() => window.ac59Sample)
  const paused = (await read()).presentations.find(x => x.id === p.id).control
  assert.equal(paused.rate, 0.5)
  assert(!paused.playing)
  const elapsed = (visibleEnd.now - visibleStart.now) / 1000
  assert(elapsed >= 5.9 && elapsed <= 7, 'Фактическое время показа ' + elapsed)
  assert(Math.abs(visibleEnd.time - visibleStart.time - elapsed * 0.5) < 0.25,
    'Показанные кадры не соответствуют времени воспроизведения ' + JSON.stringify({ visibleStart, visibleEnd, elapsed }))
  assert(Math.abs(paused.position - visibleEnd.time) < 0.25,
    'На сервере сохранён другой кадр')
  await control(() => page.getByRole('button', { name: 'Предыдущий кадр' }).click())
  await seek(3)
  await page.getByLabel('Начало, с').fill('2')
  await page.getByLabel('Конец, с').fill('4')
  await control(() => page.getByRole('button', { name: 'Отметить интервал' }).click())
  async function readPlots(time) {
    await seek(time)
    const result = {}
    for (const part of ['position', 'distance']) {
      const panel = page.locator('section[data-visible-part="' + part + '"]')
      await panel.scrollIntoViewIfNeeded()
      await page.waitForFunction(t => {
        const d = document.querySelector('section[data-visible-part="position"] [data-time-cursor]')?.getAttribute('d')
        return Math.abs(Number(d?.match(/^M([0-9.]+) /)?.[1]) - (48 + t * 412 / 6)) < 0.01
      }, time)
      result[part] = await panel.locator('svg').evaluate(svg => {
        const cursor = Number(svg.querySelector('[data-time-cursor]').getAttribute('d').match(/^M([0-9.]+) /)[1])
        const points = svg.querySelector('polyline').points
        const ticks = [...svg.querySelectorAll('[data-value-tick]')].map(g => ({
          value: Number(g.getAttribute('data-value-tick')),
          y: Number(g.querySelector('path').getAttribute('d').match(/^M48 ([0-9.]+)H/)[1]),
        }))
        const a = ticks[0], b = ticks.at(-1)
        let y
        for (let i = 1; i < points.numberOfItems; i++) {
          const left = points.getItem(i - 1), right = points.getItem(i)
          if (cursor >= left.x - 0.01 && cursor <= right.x + 0.01) {
            y = left.y + (right.y - left.y) * (cursor - left.x) / (right.x - left.x)
            break
          }
        }
        return a.value + (y - a.y) * (b.value - a.value) / (b.y - a.y)
      })
    }
    return result
  }
  const at3 = await readPlots(3), at5 = await readPlots(5)
  assert(Math.abs(at3.position - 6) < 0.01 && Math.abs(at3.distance - 6) < 0.01)
  assert(Math.abs(at5.position - 4) < 0.01 && Math.abs(at5.distance - 8) < 0.01)
  for (const part of ['position', 'distance']) {
    const panel = page.locator('section[data-visible-part="' + part + '"]')
    await panel.scrollIntoViewIfNeeded()
    const cursor = panel.locator('[data-time-cursor]')
    await cursor.waitFor({ state: 'attached' })
    await page.waitForFunction(part => {
      const d = document.querySelector('section[data-visible-part="' + part + '"] [data-time-cursor]')?.getAttribute('d')
      return Math.abs(Number(d?.match(/^M([0-9.]+) /)?.[1]) - (48 + 5 * 412 / 6)) < 0.01
    }, part)
  }
  await control(() => page.getByRole('button', { name: 'Вернуть управление преподавателю' }).click())
  await control(() => page.getByRole('button', { name: 'Взять управление' }).click())
  await seek(3)
  await seek(5)
  const final = (await read()).presentations.find(x => x.id === p.id).control
  assert.equal(final.position, 5)
  assert.equal(final.rate, 0.5)
  assert.deepEqual(final.selection?.interval, [2, 4])
  assert.equal(turns.length, 0)
  console.log('AC59', { elapsed, visibleTime: visibleEnd.time, pausedAt: paused.position, at3, at5,
    interval: final.selection.interval, rate: final.rate, noTutorTurns: true })
} finally { await browser.close() }
