// Real Courses, Library, DeepTutor and two Chrome contexts. One explicit
// learner request at most. No answer is submitted by this test.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

assert.equal(process.env.LAB_TOOLS_LIVE, '1', 'Use an agreed local model slot')
const origin = process.env.LAB_ORIGIN || 'http://127.0.0.1:19550'
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const profile = process.env.LAB_TOOLS_PROFILE || 'Проверка инструментов Ф6'
const title = process.env.LAB_TOOLS_COURSE || 'Вводная физика для 6-го класса'
const prompt = process.env.LAB_TOOLS_PROMPT ||
  'Хочу сам передвинуть указатель времени на линейке и посмотреть положение тела.'
const browser = await chromium.launch({ channel: 'chrome' })
const contexts = []
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))
async function client() {
  const context = await browser.newContext({ viewport: { width: 1100, height: 850 } })
  contexts.push(context)
  const page = await context.newPage()
  page.setDefaultTimeout(90000)
  const turns = []
  page.on('request', request => {
    if (request.method() === 'POST' && new URL(request.url()).pathname.endsWith('/mastery/turn'))
      turns.push(request.postDataJSON()?.purpose)
  })
  await page.goto(origin + '/?learning=1')
  await page.getByText('Проверка замысла').click()
  await page.getByRole('button', { name: profile, exact: true }).click()
  await page.getByRole('heading', { name: 'Мои курсы' }).waitFor()
  return { context, page, turns }
}
try {
  const a = await client()
  let enrollment = process.env.LAB_ENROLLMENT_ID
  const maySend = !enrollment || process.env.LAB_TOOLS_SEND === '1'
  if (!enrollment) {
    const catalog = await (await a.context.request.get(origin + '/v2/courses/catalog')).json()
    assert(!catalog.enrollments.some(e => e.title === title), 'Use an unused synthetic profile or provide an enrollment')
    await a.page.locator('.lc-grid article').filter({ hasText: title })
      .getByRole('button', { name: 'Начать курс' }).click()
    await a.page.locator('article.lc-mastery').waitFor()
    enrollment = new URL(a.page.url()).searchParams.get('enrollment')
  } else {
    assert(/^[0-9a-f-]{36}$/.test(enrollment))
    await a.page.goto(origin + '/?learning=1&enrollment=' + enrollment)
  }
  assert(enrollment)
  console.log('Публичный ID зачисления', enrollment)
  async function state(context) {
    for (const wait of [0, 1000, 3000, 6000]) {
      if (wait) await delay(wait)
      try {
        const r = await context.request.get(origin + '/v2/courses/enrollments/' + enrollment + '/mastery',
          { timeout: 120000 })
        if (r.status() === 200) return r.json()
        if (![409, 503].includes(r.status())) throw Error('Чтение занятия: HTTP ' + r.status())
      } catch (error) {
        if (!/Timeout|ECONNREFUSED|ECONNRESET/.test(String(error))) throw error
      }
    }
    throw Error('Чтение занятия не восстановилось после повторной проверки.')
  }
  let view, sentVersion, settledWithoutPresentation = 0
  for (let i = 0; i < 180; i++) {
    view = await state(a.context)
    if (view.presentations?.length) break
    if (!maySend && ['ready', 'waiting_input'].includes(view.status))
      throw Error('У зачисления нет представления. Новый ход без явного разрешения не отправлен.')
    if (['unknown', 'rejected', 'requires_review'].includes(view.status))
      throw Error('Ход требует сверки: ' + view.status)
    if (maySend && sentVersion === undefined && ['ready', 'waiting_input'].includes(view.status) && !view.questionId) {
      const field = a.page.getByLabel('Ваш ответ')
      await field.waitFor()
      await field.fill(prompt)
      if (process.env.LAB_TOOLS_ONCE === '1') {
        assert(process.env.LAB_ENROLLMENT_ID && process.env.LAB_EXPECT_VERSION === String(view.version))
        const marker = join(homedir(), '.local/share/persea-learning-lab/demo/transfer-checks',
          enrollment + '-study-example-request.json')
        assert(!existsSync(marker), 'Запрос уже отправлялся. Проверьте занятие без повтора.')
        writeFileSync(marker, JSON.stringify({ version: view.version, generation: view.generation }),
          { mode: 0o600, flag: 'wx' })
      }
      await a.page.getByRole('button', { name: 'Отправить', exact: true }).click()
      sentVersion = view.version
    }
    if (sentVersion !== undefined && view.version > sentVersion &&
        ['ready', 'waiting_input'].includes(view.status)) {
      if (++settledWithoutPresentation >= 3)
        throw Error('Единственная просьба завершена без представления. Повторный ход не отправлен.')
    } else settledWithoutPresentation = 0
    await delay(2000)
  }
  assert(view?.presentations?.length, 'Преподаватель не выбрал представление. Повторный ход не отправлен.')
  const p = (process.env.LAB_TOOLS_COMPOSITION === '1' &&
    view.presentations.find(x => x.requiredParts.includes('position') && x.requiredParts.includes('distance')))
    || view.presentations[0]
  if (process.env.LAB_TOOLS_REQUIRE_F1 === '1') {
    assert.equal(p.public.mode, 'training', 'Ожидалась учебная опора')
    assert(p.public.source.id.endsWith(':F1-ruler'), 'Ожидалась учебная опора F1-ruler')
  }
  const identity = [view.generation, view.actionId, view.questionId, p.id, p.version]
  const b = await client()
  await b.page.goto(origin + '/?learning=1&enrollment=' + enrollment)
  for (const c of [a, b]) {
    const take = c.page.getByRole('button', { name: 'Взять управление' })
    if (await take.count()) await take.click()
  }
  let current = await state(a.context)
  const shown = current.presentations.find(x => x.id === p.id)
  assert(shown)
  async function observePart(client, part) {
    const panel = client.page.locator('[data-visible-part="' + part + '"]')
    await panel.waitFor()
    await panel.evaluate(el => el.scrollIntoView({ block: 'center' }))
    for (let i = 0; i < 60; i++) {
      const view = await state(client.context)
      if (view.presentations.find(x => x.id === p.id)?.shownParts.includes(part)) return
      await delay(1000)
    }
    throw Error('Нет серверной квитанции показа части ' + part)
  }
  for (const part of shown.control.parts) {
    await observePart(a, part)
  }
  for (let i = 0; i < 60; i++) {
    current = await state(a.context)
    if (current.presentations.find(x => x.id === p.id)?.status === 'shown') break
    await delay(1000)
  }
  const delivered = current.presentations.find(x => x.id === p.id)
  assert.equal(delivered?.status, 'shown', 'Не все части получили квитанцию показа')
  if (process.env.LAB_TOOLS_AC59 === '1') {
    assert.equal(p.public.mode, 'training')
    assert(p.public.source.id.endsWith(':F1-ruler'))
    const data = p.public.data
    assert.equal(data.kind, 'motion.linear')
    assert(p.requiredParts.includes('ruler') && p.requiredParts.includes('position') &&
      p.requiredParts.includes('distance'))
    async function controlState(predicate) {
      for (let i = 0; i < 60; i++) {
        const control = (await state(a.context)).presentations.find(x => x.id === p.id)?.control
        if (control && predicate(control)) return control
        await delay(500)
      }
      throw Error('Управление не подтверждено')
    }
    async function seek(time) {
      const range = a.page.locator('input[type="range"]').first()
      await range.fill(String(time))
      await range.dispatchEvent('keyup', { key: 'ArrowRight' })
      await controlState(c => c.position === time && !c.playing)
    }
    function at(time) {
      const i = data.t.findIndex(t => t >= time)
      assert(i > 0)
      const fraction = (time - data.t[i - 1]) / (data.t[i] - data.t[i - 1])
      return {
        x: data.x[i - 1] + fraction * (data.x[i] - data.x[i - 1]),
        s: data.x.slice(1, i).reduce((sum, x, j) => sum + Math.abs(x - data.x[j]), 0) +
          fraction * Math.abs(data.x[i] - data.x[i - 1]),
      }
    }
    assert.deepEqual(at(3), { x: 6, s: 6 })
    assert.deepEqual(at(5), { x: 4, s: 8 })
    await seek(0)
    await a.page.getByRole('button', { name: 'Проверить возможности устройства' }).click()
    await controlState(c => c.motion)
    await a.page.getByLabel('Скорость').selectOption('0.5')
    await controlState(c => c.rate === 0.5)
    const start = Date.now()
    await a.page.getByRole('button', { name: 'Воспроизвести' }).click()
    await controlState(c => c.playing)
    await delay(Math.max(0, 6000 - (Date.now() - start)))
    await a.page.getByRole('button', { name: 'Пауза' }).click()
    const paused = await controlState(c => !c.playing)
    assert(paused.position >= 2.5 && paused.position <= 3.8,
      'Положение после шести секунд при 0,5×: ' + paused.position)
    await a.page.getByRole('button', { name: 'Предыдущий кадр' }).click()
    await controlState(c => !c.playing && c.position < paused.position)
    await seek(3)
    await a.page.getByLabel('Начало, с').fill('2')
    await a.page.getByLabel('Конец, с').fill('4')
    await a.page.getByRole('button', { name: 'Отметить интервал' }).click()
    await controlState(c => c.selection?.interval?.[0] === 2 && c.selection.interval[1] === 4)
    await seek(5)
    for (const part of ['position', 'distance']) {
      const panel = a.page.locator('section[data-visible-part="' + part + '"]')
      await panel.scrollIntoViewIfNeeded()
      const cursor = panel.locator('[data-time-cursor="true"]')
      await cursor.waitFor({ state: 'attached' })
      const expected = 48 + (5 - data.t[0]) * 412 / (data.t.at(-1) - data.t[0])
      await a.page.waitForFunction(({ part, expected }) => {
        const d = document.querySelector('section[data-visible-part="' + part + '"] [data-time-cursor]')
          ?.getAttribute('d')
        return Math.abs(Number(d?.match(/^M([0-9.]+) /)?.[1]) - expected) < 0.01
      }, { part, expected })
    }
    await a.page.getByRole('button', { name: 'Вернуть управление преподавателю' }).click()
    await controlState(c => c.controller === 'teacher' && c.rate === 0.5)
    await a.page.getByRole('button', { name: 'Взять управление' }).click()
    await controlState(c => c.controller === 'learner' && c.rate === 0.5)
    await seek(3)
    await seek(5)
    console.log('AC59', { paused: paused.position, at3: at(3), at5: at(5), interval: [2, 4] })
  }
  if (process.env.LAB_TOOLS_EXERCISE === '1' && p.public.data.kind === 'motion.linear') {
    const time = Number(process.env.LAB_TOOLS_TIME || '3')
    assert(time >= p.public.data.t[0] && time <= p.public.data.t.at(-1))
    if (process.env.LAB_TOOLS_PICK_PLOT === '1') {
      const svg = a.page.locator('section[data-visible-part="position"] svg').first()
      await svg.scrollIntoViewIfNeeded()
      const point = await svg.evaluate((el, { time, times }) => {
        const p = el.createSVGPoint()
        p.x = 48 + (time - times[0]) * 412 / (times.at(-1) - times[0]); p.y = 100
        const screen = p.matrixTransform(el.getScreenCTM())
        return { x: screen.x, y: screen.y }
      }, { time, times: p.public.data.t })
      await a.page.mouse.click(point.x, point.y)
    } else {
      const range = a.page.locator('input[type="range"]').first()
      await range.fill(String(time))
      await range.dispatchEvent('keyup', { key: 'ArrowRight' })
    }
    for (let i = 0; i < 30; i++) {
      current = await state(a.context)
      if (current.presentations.find(x => x.id === p.id)?.control.position === time) break
      await delay(1000)
    }
    assert.equal(current.presentations.find(x => x.id === p.id)?.control.position, time)
    if (process.env.LAB_TOOLS_COMPOSITION === '1') {
      const issued = current.presentations.find(x => x.id === p.id)
      const parts = issued.requiredParts
      assert(parts.includes('position') && parts.includes('distance'),
        'Обе панели должны быть реально выданы преподавателем')
      const links = issued.public.links
      for (const quantity of ['position', 'distance']) {
        const tool = issued.public.tools.find(t => t.tool === 'plot@1' && t.quantity === quantity)
        assert(tool, 'Нет выданного графика ' + quantity)
        assert(links.some(l => l.from === 'clock.time' && l.to === tool.id + '.time'))
        assert(links.some(l => l.from === 'span.bounds' && l.to === tool.id + '.highlight'))
      }
      const times = issued.public.data.t
      if (process.env.LAB_TOOLS_EXPECT_F1 === '1') {
        const xs = issued.public.data.x
        const i = times.findIndex(t => t >= time)
        assert(i > 0)
        const fraction = (time - times[i - 1]) / (times[i] - times[i - 1])
        const position = xs[i - 1] + fraction * (xs[i] - xs[i - 1])
        const distance = xs.slice(1, i).reduce((sum, x, j) => sum + Math.abs(x - xs[j]), 0)
          + fraction * Math.abs(xs[i] - xs[i - 1])
        assert.equal(position, 4, 'Координата F1 в выбранный момент')
        assert.equal(distance, 8, 'Пройденный путь F1 в выбранный момент')
      }
      const cursor = 48 + (time - times[0]) * 412 / (times.at(-1) - times[0])
      for (const quantity of ['position', 'distance']) {
        const panel = a.page.locator('section[data-visible-part="' + quantity + '"]')
        await panel.scrollIntoViewIfNeeded()
        await panel.locator('svg').waitFor({ state: 'visible' })
        const path = panel.locator('[data-time-cursor="true"]')
        await path.waitFor({ state: 'attached' })
        await a.page.waitForFunction(({ quantity, cursor }) => {
          const d = document.querySelector('section[data-visible-part="' + quantity + '"] [data-time-cursor]')
            ?.getAttribute('d')
          return Math.abs(Number(d?.match(/^M([0-9.]+) /)?.[1]) - cursor) < 0.01
        }, { quantity, cursor })
        const d = await path.getAttribute('d')
        assert(Math.abs(Number(d.match(/^M([0-9.]+) /)?.[1]) - cursor) < 0.01,
          'Графики должны использовать общий указатель времени')
      }
      if (parts.includes('ruler')) {
        const ruler = a.page.locator('section[data-visible-part="ruler"] svg circle')
        assert.equal(await ruler.count(), 1)
        const xs = issued.public.data.x
        const i = times.findIndex(t => t >= time)
        const position = i <= 0 ? xs[0] : xs[i - 1] +
          (xs[i] - xs[i - 1]) * (time - times[i - 1]) / (times[i] - times[i - 1])
        const min = Math.min(0, ...xs), max = Math.max(1, ...xs)
        assert(Math.abs(Number(await ruler.getAttribute('cx')) -
          (35 + (position - min) * 425 / (max - min))) < 0.01,
          'Тележка должна следовать тому же времени')
      }
    }
    await a.page.getByRole('button', { name: 'Отметить текущий момент' }).click()
    for (let i = 0; i < 30; i++) {
      current = await state(a.context)
      if (current.presentations.find(x => x.id === p.id)?.control.selection?.time === time) break
      await delay(1000)
    }
    assert.equal(current.presentations.find(x => x.id === p.id)?.control.selection?.time, time)
  }
  if (process.env.LAB_TOOLS_HANDOFF === '1') {
    async function controlState(predicate) {
      for (let i = 0; i < 60; i++) {
        const v = (await state(a.context)).presentations.find(x => x.id === p.id)
        if (v && predicate(v.control)) return v.control
        await delay(500)
      }
      throw Error('Управление не подтверждено')
    }
    const checkDevice = a.page.getByRole('button', { name: 'Проверить возможности устройства' })
    if (await checkDevice.count()) {
      await checkDevice.click()
      const device = await controlState(c => c.motion)
      if (process.env.LAB_TOOLS_HALF_SPEED === '1') {
        await a.page.getByLabel('Скорость').selectOption('0.5')
        await controlState(c => c.rate === 0.5)
      }
      const play = a.page.getByRole('button', { name: 'Воспроизвести' })
      await play.waitFor()
      await play.click()
      await controlState(c => c.playing)
      await a.page.getByRole('button', { name: 'Пауза' }).click()
      await controlState(c => !c.playing && c.deviceVersion === device.deviceVersion)
    }
    await a.page.getByRole('button', { name: 'Вернуть управление преподавателю' }).click()
    await controlState(c => c.controller === 'teacher')
    await a.page.getByRole('button', { name: 'Взять управление' }).click()
    await controlState(c => c.controller === 'learner')
  }
  await b.page.reload()
  for (const part of delivered.control.parts) {
    await observePart(b, part)
  }
  const second = await state(b.context)
  assert.deepEqual([second.generation, second.actionId, second.questionId,
    second.presentations[0].id, second.presentations[0].version], identity)
  assert.equal(a.turns.filter(x => x === 'answer').length, 0)
  assert.equal(b.turns.filter(x => x === 'answer').length, 0)
  console.log('Представление', p.public.template, 'показано в двух клиентах',
    'части', delivered.shownParts, 'вопрос', !!second.questionId, 'ответы не сданы')
} finally {
  for (const context of contexts) await context.close()
  await browser.close()
}
